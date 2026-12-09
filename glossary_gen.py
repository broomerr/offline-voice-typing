"""Cyrillic variant generator for glossary v2 (Rev 2, R2.1-R2.2).

Port of artifacts/brand-variants/eval_variants.py (gen-1). Tables are fixed and
versioned: GEN_VERSION goes into the dump and the cache key. Pure functions;
CMUdict is loaded from a file the caller names (hash-checked by the caller).

Generated keys are FOLDED (see fold): they are used for matching only, never
written to the text.
"""
import itertools
import re
from collections import defaultdict

GEN_VERSION = "gen-1 (port of eval_variants.py, 2026-12-10)"
CAP_WORD = 48      # candidates per word before the entry-level cap
CAP_ENTRY = 400    # keys per entry
CMU_HASH = "81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22"

CYR = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґ]")


def fold(s):
    """R2.2 fold: orthographic only (same sound in uk and ru)."""
    s = s.lower().replace("ё", "е")
    for a, b in (("ї", "йи"), ("і", "и"), ("ы", "и"), ("є", "е"),
                 ("э", "е"), ("ґ", "г"), ("я", "йа"), ("ю", "йу")):
        s = s.replace(a, b)
    s = re.sub(r"[ьъ'’ʼ\s\-]", "", s)
    s = re.sub(r"(.)\1+", r"\1", s)
    s = s.replace("тс", "ц")
    return s


LETTERS_UK = dict(a="ей", b="бі", c="сі", d="ді", e="і", f="еф", g="джі",
                  h="ейч", i="ай", j="джей", k="кей", l="ел", m="ем", n="ен",
                  o="оу", p="пі", q="к'ю", r="ар", s="ес", t="ті", u="ю",
                  v="ві", w="дабл ю", x="екс", y="уай", z="зед")
LETTERS_RU = dict(a="эй", b="би", c="си", d="ди", e="и", f="эф", g="джи",
                  h="эйч", i="ай", j="джей", k="кей", l="эл", m="эм", n="эн",
                  o="оу", p="пи", q="кью", r="ар", s="эс", t="ти", u="ю",
                  v="ви", w="дабл ю", x="экс", y="уай", z="зи")

# (a) rules: English spelling -> Cyrillic, weighted alternatives, longest first.
G = [
    ("tch", [("ч", 1.0), ("тч", .6)]),
    ("dge", [("дж", 1.0)]),
    ("igh", [("ай", 1.0)]),
    ("sch", [("ш", .8), ("ск", .6)]),
    ("ch", [("ч", 1.0), ("х", .4), ("к", .4)]),
    ("sh", [("ш", 1.0)]),
    ("th", [("т", .8), ("с", .5), ("з", .4)]),
    ("ph", [("ф", 1.0)]),
    ("wh", [("в", .9), ("у", .5)]),
    ("ck", [("к", 1.0)]),
    ("qu", [("кв", 1.0)]),
    ("ng", [("нг", 1.0)]),
    ("ee", [("и", 1.0)]),
    ("ea", [("и", .8), ("е", .6)]),
    ("oo", [("у", 1.0)]),
    ("ou", [("ау", .8), ("у", .6)]),
    ("ow", [("оу", .8), ("ау", .7), ("о", .4)]),
    ("oa", [("оу", .7), ("о", .7)]),
    ("ai", [("ей", 1.0), ("ай", .4)]),
    ("ay", [("ей", 1.0), ("ай", .3)]),
    ("ei", [("ей", .9), ("ай", .5)]),
    ("ey", [("ей", .9), ("и", .4)]),
    ("ew", [("ью", .8), ("у", .5)]),
    ("au", [("о", .8), ("ау", .6)]),
    ("aw", [("о", .8), ("ау", .5)]),
    ("ua", [("уа", .8), ("ва", .6)]),
    ("ie", [("и", .8), ("ай", .4)]),
    ("x", [("кс", 1.0)]),
    ("j", [("дж", 1.0), ("й", .3)]),
    ("w", [("в", .9), ("у", .5)]),
    ("q", [("к", 1.0)]),
    ("k", [("к", 1.0)]),
    ("v", [("в", 1.0)]),
    ("f", [("ф", 1.0)]),
    ("b", [("б", 1.0)]),
    ("d", [("д", 1.0)]),
    ("l", [("л", 1.0)]),
    ("m", [("м", 1.0)]),
    ("n", [("н", 1.0)]),
    ("p", [("п", 1.0)]),
    ("r", [("р", 1.0)]),
    ("s", [("с", 1.0), ("з", .4)]),
    ("t", [("т", 1.0)]),
    ("z", [("з", 1.0)]),
    ("h", [("х", .8), ("г", .6), ("", .3)]),
    ("a", [("а", 1.0), ("е", .6), ("ей", .4)]),
    ("o", [("о", 1.0), ("а", .6), ("оу", .4)]),
    ("u", [("у", .8), ("а", .7), ("ю", .4)]),
]
VOW = set("aeiouy")

ARPA = {
    "AA": [("а", 1.0), ("о", .6)], "AE": [("е", .9), ("а", .7)],
    "AH": [("а", 1.0), ("о", .5), ("е", .4)], "AO": [("о", 1.0), ("а", .5)],
    "AW": [("ау", 1.0)], "AY": [("ай", 1.0)], "EH": [("е", 1.0)],
    "ER": [("ер", 1.0), ("ор", .4), ("а", .3)], "EY": [("ей", 1.0)],
    "IH": [("и", 1.0), ("е", .4)], "IY": [("и", 1.0)], "OW": [("оу", .8), ("о", .8)],
    "OY": [("ой", 1.0)], "UH": [("у", 1.0)], "UW": [("у", 1.0), ("ю", .4)],
    "B": [("б", 1)], "CH": [("ч", 1)], "D": [("д", 1)], "DH": [("з", .8), ("д", .6)],
    "F": [("ф", 1)], "G": [("г", 1)], "HH": [("х", .8), ("г", .6)],
    "JH": [("дж", 1)], "K": [("к", 1)], "L": [("л", 1)], "M": [("м", 1)],
    "N": [("н", 1)], "NG": [("нг", 1)], "P": [("п", 1)], "R": [("р", 1)],
    "S": [("с", 1)], "SH": [("ш", 1)], "T": [("т", 1)], "TH": [("т", .8), ("с", .6)],
    "V": [("в", 1)], "W": [("в", .9), ("у", .6)], "Y": [("й", 1)],
    "Z": [("з", 1)], "ZH": [("ж", 1)],
}


def rule_alts(word):
    """Slots [(cyr, weight)] for a Latin word (rules generator)."""
    w = word.lower()
    slots = []
    i = 0
    while i < len(w):
        ch = w[i]
        nxt = w[i + 1] if i + 1 < len(w) else ""
        prev = w[i - 1] if i else ""
        last = i == len(w) - 1
        if not ch.isalpha():
            i += 1
            continue
        if w.startswith("gu", i) and i + 2 < len(w) and w[i + 2] in "ei":
            slots.append([("г", 1.0)])
            i += 2
            continue
        if w.startswith("ng", i) and i + 2 < len(w) and w[i + 2] in VOW:
            slots.append([("н", 1.0)])
            i += 1
            continue
        if ch == "y" and prev in VOW and nxt and nxt in VOW:
            slots.append([("й", 1.0)])
            i += 1
            continue
        multi = next(((g, a) for g, a in G if len(g) > 1 and w.startswith(g, i)),
                     None)
        if multi:
            slots.append(multi[1])
            i += len(multi[0])
            continue
        if ch == "c":
            slots.append([("с", 1.0)] if nxt in "eiy" and nxt else [("к", 1.0)])
            i += 1
            continue
        if ch == "g":
            slots.append([("дж", .8), ("г", .7)] if nxt and nxt in "eiy"
                         else [("г", 1.0)])
            i += 1
            continue
        if ch == "y":
            if i == 0 and nxt in VOW:
                slots.append([("й", 1.0)])
            elif last:
                slots.append([("и", .9), ("ай", .4)])
            else:
                slots.append([("ай", .9), ("и", .7)])
            i += 1
            continue
        if ch == "i":
            magic = (i + 2 < len(w) and w[i + 1] not in VOW
                     and w[i + 2] == "e" and i + 3 == len(w))
            slots.append([("ай", 1.0), ("и", .5)] if magic
                         else [("и", 1.0), ("ай", .4)])
            i += 1
            continue
        if ch == "e":
            if last and prev not in VOW and i > 1:
                slots.append([("", 1.0), ("е", .6), ("и", .3)])
            else:
                slots.append([("е", 1.0), ("и", .4)])
            i += 1
            continue
        for g, alts in G:
            if w.startswith(g, i):
                slots.append(alts)
                i += len(g)
                break
        else:
            slots.append([(ch, .1)])
            i += 1
    return slots


def expand(slots, cap):
    beams = [("", 1.0)]
    for alts in slots:
        beams = [(s + a, p * q) for s, p in beams for a, q in alts]
        beams.sort(key=lambda x: -x[1])
        beams = beams[:cap * 4]
    out, seen = [], set()
    for s, p in beams:
        k = fold(s)
        if k and k not in seen:
            seen.add(k)
            out.append((s, p))
        if len(out) >= cap:
            break
    return out


def gen_rules(word, cap=CAP_WORD):
    return expand(rule_alts(word), cap)


class Cmudict(object):
    """Pronunciations by whole word. Load once; the caller checks the hash."""

    def __init__(self):
        self.prons = defaultdict(list)

    def load_text(self, text):
        for line in text.splitlines():
            parts = line.split("#")[0].split()
            if not parts:
                continue
            w = re.sub(r"\(\d+\)$", "", parts[0])
            self.prons[w.lower()].append([re.sub(r"\d", "", p) for p in parts[1:]])
        return self

    def __contains__(self, w):
        return w in self.prons

    def decompose(self, word):
        """Whole word, else 2-3 dictionary parts (each >= 2 letters), else None."""
        w = word.lower()
        if w in self.prons:
            return [w]
        n = len(w)
        for i in range(2, n - 1):
            a, b = w[:i], w[i:]
            if a in self.prons and b in self.prons and len(b) >= 2:
                return [a, b]
        for i in range(1, n - 3):
            for j in range(i + 2, n - 1):
                a, b, c = w[:i], w[i:j], w[j:]
                if all(x in self.prons for x in (a, b, c)) and min(len(b), len(c)) >= 2:
                    return [a, b, c]
        return None

    def gen(self, word, cap=CAP_WORD):
        parts = self.decompose(word)
        if not parts:
            return None
        outs = []
        for combo in itertools.product(*[self.prons[p][:2] for p in parts]):
            slots = [ARPA[ph] for pron in combo for ph in pron if ph in ARPA]
            outs.extend(expand(slots, cap))
        outs.sort(key=lambda x: -x[1])
        seen, res = set(), []
        for s, p in outs:
            k = fold(s)
            if k not in seen:
                seen.add(k)
                res.append((s, p))
        return res[:cap]


def gen_abbr(canon):
    """kind=abbr: letter names (uk, ru) and letter-by-letter reading as a word."""
    if not re.fullmatch(r"[A-Z]{2,6}", canon):
        return []
    keys = set()
    for table in (LETTERS_UK, LETTERS_RU):
        keys.add(fold(" ".join(table[c] for c in canon.lower())))
    keys.add(fold("".join(r[0][0] for r in rule_alts(canon))))
    return sorted(keys)


def gen_phrase(phrase, cmu=None, method="both"):
    """Folded keys for a Latin canonical or heard form. method: rules|cmu|both.
    Returns None if method=cmu and a word is not in CMUdict."""
    phrase = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", phrase)   # camelCase split
    words = [w for w in re.split(r"[\s\-]+", phrase) if w]
    per = []
    for w in words:
        if method == "rules":
            c = gen_rules(w)
        elif method == "cmu":
            c = cmu.gen(w) if cmu else None
            if c is None:
                return None
        else:
            c = ((cmu.gen(w) if cmu else None) or []) + gen_rules(w)
        per.append(c)
    keys, seen = [], set()
    for combo in itertools.islice(itertools.product(*per), CAP_ENTRY * 4):
        k = fold("".join(x[0] for x in combo))
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
        if len(keys) >= CAP_ENTRY:
            break
    return keys


def gen_keys(canonical, heard_latin, cmu=None):
    """All generated folded keys for one entry: canonical + Latin heard forms
    (R2.1). Returns dict key -> source form (first source wins)."""
    out = {}
    for src in [canonical] + list(heard_latin):
        for k in (gen_phrase(src, cmu, "both") or []) + gen_abbr(src):
            out.setdefault(k, src)
    return out
