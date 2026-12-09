"""Glossary v2 (hand forms only): brand/term rows in one TSV file.

Rev 2 of handoffs/2026-12-08_system-architect_brand-and-term-handling.md, section R2.3.
This slice does two things only:
  - hand forms (`heard`) of approved rows are replaced immediately;
  - `never` cells block a replacement by that entry.
Generated Cyrillic forms (R2.1, R2.4 log-only period) are NOT in this slice.

Pure module: no audio, no dictate.py import. Tested by tests/test_glossary.py.
"""
import csv
import re

COLUMNS = ["id", "canonical", "kind", "heard", "never", "generate", "inflect",
           "scope", "hint", "state", "promoted", "note"]
ACTIVE_STATES = {"approved"}
ACTIVE_SCOPES = {"dictation", "both"}


class Entry(object):
    def __init__(self, row_id, canonical, heard, never):
        self.id = row_id
        self.canonical = canonical
        self.heard = heard          # list of hand forms, as written
        self.never = set(f.lower() for f in never)
        self.rx = []                # compiled (regex, form) per heard form


def _split_cell(cell):
    return [x.strip() for x in (cell or "").split("|") if x.strip()]


def _word_rx(form):
    return re.compile(r"(?<!\w)" + re.escape(form) + r"(?!\w)",
                      re.IGNORECASE | re.UNICODE)


def parse(text):
    """Parse TSV text. Returns (entries, warnings). Header row required.
    Rows that are not approved or not for dictation are skipped and counted."""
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
                      [f for f in heard if len(f) >= 3], never)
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
    """Replace hand forms. Longer forms first so 'victoron energy' wins over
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
