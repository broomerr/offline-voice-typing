"""Glossary v2: brand/term rows in one TSV file (Rev 2, handoffs/
2026-12-08_system-architect_brand-and-term-handling.md, R2.3-R2.4).

Two layers:
  1. hand forms (`heard`): active immediately for approved rows; `never` blocks.
  2. generated Cyrillic forms (R2.1, gates R2.4): LOG-ONLY until the row's
     `promoted` cell has a date. A log-only hit writes a line and does not
     change the text; a promoted hit replaces the text.

Pure functions: no audio, no dictate.py import. Tested by tests/test_glossary.py.
"""
import csv
import os
import re
import sys

COLUMNS = ["id", "canonical", "kind", "heard", "never", "generate", "inflect",
           "scope", "hint", "state", "promoted", "note"]
ACTIVE_STATES = {"approved"}
ACTIVE_SCOPES = {"dictation", "both"}
MIN_GEN_LEN = 5          # R2.4 gate 1: folded length of a generated key
WORD_RX = re.compile(r"[^\W\d_]+", re.UNICODE)


class Entry(object):
    def __init__(self, row_id, canonical, heard, never, generate, promoted):
        self.id = row_id
        self.canonical = canonical
        self.heard = heard              # hand forms, as written
        self.never = set(f.lower() for f in never)
        self.generate = generate        # column `generate` == yes
        self.promoted = promoted        # column `promoted` non-empty
        self.rx = []                    # compiled (regex, form) per heard form


def _split_cell(cell):
    return [x.strip() for x in (cell or "").split("|") if x.strip()]


def _word_rx(form):
    return re.compile(r"(?<!\w)" + re.escape(form) + r"(?!\w)",
                      re.IGNORECASE | re.UNICODE)


def parse(text):
    """Parse TSV text. Returns (entries, warnings). Header row required."""
    entries = []
    warnings = []
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return entries, warnings
    reader = csv.reader(lines, delimiter="\t")
    header = [h.strip() for h in next(reader)]
    if header != COLUMNS:
        warnings.append("header mismatch: expected %s" % "\t".join(COLUMNS))
        return entries, warnings
    for n, cols in enumerate(reader, start=2):
        if len(cols) != len(COLUMNS):
            warnings.append("line %d: %d columns, expected %d"
                            % (n, len(cols), len(COLUMNS)))
            continue
        row = dict(zip(COLUMNS, [c.strip() for c in cols]))
        if not row["id"] or not row["canonical"]:
            warnings.append("line %d: id and canonical are required" % n)
            continue
        if row["state"] not in ACTIVE_STATES:
            continue
        if row["scope"] not in ACTIVE_SCOPES:
            continue
        heard = _split_cell(row["heard"])
        never = _split_cell(row["never"])
        for form in heard + never:
            if len(form) < 3:
                warnings.append("line %d: form %r shorter than 3 letters"
                                % (n, form))
        entry = Entry(row["id"], row["canonical"],
                      [f for f in heard if len(f) >= 3], never,
                      generate=row["generate"].lower() == "yes",
                      promoted=bool(row["promoted"]))
        entry.rx = [(_word_rx(f), f) for f in entry.heard]
        entries.append(entry)
    return entries, warnings


def load(path):
    """Read the glossary file. Missing file = no entries, no warning."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return parse(fh.read())
    except FileNotFoundError:
        return [], []


def apply(text, entries):
    """Hand forms only. Longer forms first so 'victoron energy' wins over
    'victoron'. A `never` form of the same entry is left unchanged."""
    if not entries:
        return text
    pairs = []
    for e in entries:
        for rx, form in e.rx:
            pairs.append((len(form), rx, e))
    pairs.sort(key=lambda p: -p[0])
    for _, rx, e in pairs:
        def _sub(m, e=e):
            if m.group(0).lower() in e.never:
                return m.group(0)
            return e.canonical
        text = rx.sub(_sub, text)
    return text


# ----------------------------------------------------------- generated layer

class GenIndex(object):
    """folded key -> (entry, source form, active). active=True means promoted."""

    def __init__(self):
        self.keys = {}
        self.dump_rows = []      # for dump(): one dict per key decision
        self.version = ""

    def __len__(self):
        return len(self.keys)


def _lexicon_keys(paths):
    """Folded surface forms of ru/uk frequency lists (R2.4 gate 4)."""
    import glossary_gen as gg
    out = set()
    for p in paths:
        try:
            with open(p, "r", encoding="utf-8") as fh:
                for line in fh:
                    w = line.split(" ", 1)[0].strip()
                    if w:
                        out.add(gg.fold(w))
        except FileNotFoundError:
            pass
    return out


def build_index(entries, cmu=None, lexicon_paths=(), hand_forms=()):
    """Generate keys for every generate=yes entry and gate them (R2.4).
    cmu: glossary_gen.Cmudict or None (rules only). Returns GenIndex."""
    import glossary_gen as gg
    idx = GenIndex()
    idx.version = gg.GEN_VERSION + (" + cmudict" if cmu else " (rules only)")
    lex = _lexicon_keys(lexicon_paths)
    hand = set(gg.fold(h) for h in hand_forms)
    per_entry = []
    for e in entries:
        if not e.generate:
            continue
        # R2.3: generation takes Latin sources only (canonical if Latin, Latin heard forms)
        latin = r"[A-Za-z][A-Za-z '\-]*"
        heard_latin = [f for f in e.heard if re.fullmatch(latin, f)]
        canon_src = e.canonical if re.fullmatch(latin, e.canonical) else None
        keys = gg.gen_keys(canon_src, heard_latin, cmu) if canon_src else {}
        for src in heard_latin:
            for k in (gg.gen_phrase(src, cmu, "both") or []):
                keys.setdefault(k, src)
        if not canon_src and not heard_latin:
            continue
        never = set(gg.fold(x) for x in e.never)
        per_entry.append((e, keys, never))
    owners = {}
    for e, keys, _ in per_entry:
        for k in keys:
            owners.setdefault(k, set()).add(e.id)
    for e, keys, never in per_entry:
        is_abbr = bool(re.fullmatch(r"[A-Z]{2,6}", e.canonical))
        for k, src in keys.items():
            gate = "ok"
            if not is_abbr and len(k) < MIN_GEN_LEN:
                gate = "length"
            elif k in never:
                gate = "never"
            elif len(owners.get(k, ())) > 1:
                gate = "conflict"
            elif k in lex and k not in hand:
                gate = "lexicon"
            elif k in hand:
                gate = "hand"
            if gate != "ok":
                idx.dump_rows.append((e.id, e.canonical, src, k, gate, ""))
                continue
            idx.keys[k] = (e, src, e.promoted)
            idx.dump_rows.append((e.id, e.canonical, src, k, "ok",
                                  "active" if e.promoted else "log-only"))
    return idx


def apply_generated(text, idx, seq=0):
    """Match generated keys against 1-3 word spans of the text. Returns
    (new_text, events). A log-only hit writes an event and keeps the text;
    a promoted hit replaces the span with the canonical form."""
    if not idx or not idx.keys:
        return text, []
    words = [(m.start(), m.end(), m.group(0)) for m in WORD_RX.finditer(text)]
    events = []
    out = []
    pos = 0
    i = 0
    while i < len(words):
        hit = None
        for n in (3, 2, 1):
            if i + n > len(words):
                continue
            span = text[words[i][0]:words[i + n - 1][1]]
            key = _fold(span)
            if key in idx.keys:
                hit = (n, key, span)
                break
        if hit is None:
            i += 1
            continue
        n, key, span = hit
        entry, src, active = idx.keys[key]
        start = words[i][0]
        end = words[i + n - 1][1]
        if active:
            out.append(text[pos:start])
            out.append(entry.canonical)
            pos = end
            events.append("term: seq=%d id=%s kind=gen src=%s %r -> %r"
                          % (seq, entry.id, src, span, entry.canonical))
        else:
            events.append("term-gen: seq=%d id=%s gen=rules src=%s %r -> %r (log-only)"
                          % (seq, entry.id, src, span, entry.canonical))
        i += n
    out.append(text[pos:])
    return "".join(out), events


def _fold(s):
    import glossary_gen as gg
    return gg.fold(s)


def dump(entries, idx, path):
    """glossary --dump: one TSV line per generated key decision (R2.4 columns,
    reduced: no display or log counts). Read-only apart from the output file."""
    rows = ["entry_id\tcanonical\tsource\tfolded_key\tgate\tstatus"]
    for r in sorted(idx.dump_rows, key=lambda r: (r[4] == "ok", r[0], r[3])):
        rows.append("\t".join(str(x) for x in r))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# generator: %s\n" % idx.version)
        fh.write("\n".join(rows) + "\n")


if __name__ == "__main__":
    # python glossary.py --dump [glossary.tsv] [out.tsv]
    here = os.path.dirname(os.path.abspath(__file__))
    if len(sys.argv) >= 2 and sys.argv[1] == "--dump":
        sys.path.insert(0, here)
        import glossary_gen as gg
        src = sys.argv[2] if len(sys.argv) >= 3 else os.path.join(here, "glossary.tsv")
        dst = sys.argv[3] if len(sys.argv) >= 4 else os.path.join(
            here, "glossary_data", "dump.tsv")
        ents, warns = load(src)
        data = os.path.join(here, "glossary_data")
        cmu = gg.Cmudict().load_text(open(os.path.join(data, "cmudict.dict"),
                                          encoding="utf-8").read())
        idx = build_index(ents, cmu, [os.path.join(data, "ru_50k.txt"),
                                      os.path.join(data, "uk_50k.txt")],
                          hand_forms=[h for e in ents for h in e.heard])
        dump(ents, idx, dst)
        print("entries %d, active keys %d, warnings %d -> %s"
              % (len(ents), len(idx), len(warns), dst))
    else:
        print("usage: python glossary.py --dump [glossary.tsv] [out.tsv]")
