"""Language selection (EN/RU/UK checkboxes in the tray) and how it reaches each
engine. Stdlib only: the tray imports the same module.

Rules (engine-registry spec 2 + user requirement 2026-12-10):
  - the selection is a list of ISO codes in the user's order;
  - it is passed to a model only where the model accepts a language hint:
      * one language selected and the cloud model takes `language` -> pass it;
      * several selected -> no hint, the cloud reply is checked against the set;
  - Parakeet (local) reports no language and takes no hint: the selection is
    logged for diagnostics and NOT enforced.

File: state/languages.json = {"v": 1, "langs": ["uk", "ru", "en"]}.
"""
import json
import os

KNOWN = {"uk", "ru", "en", "de"}
DEFAULT = ["uk", "ru", "en"]


def parse_list(value, default=None):
    """'uk,ru,en' -> ['uk','ru','en']; unknown codes dropped; empty -> default."""
    out = []
    for part in str(value or "").split(","):
        code = part.strip().lower()
        if code in KNOWN and code not in out:
            out.append(code)
    return out or list(default if default is not None else DEFAULT)


def read(path, default):
    """Return (langs, source). source is 'file', 'default' or 'invalid'."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        langs = parse_list(",".join(data.get("langs", [])), default=[])
        if langs and data.get("v") == 1:
            return langs, "file"
        return list(default), "invalid"
    except FileNotFoundError:
        return list(default), "default"
    except Exception:
        return list(default), "invalid"


def write(path, langs):
    """Atomic write (tmp + os.replace). Refuses an empty selection."""
    clean = parse_list(",".join(langs), default=[])
    if not clean:
        raise ValueError("at least one language must stay selected")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"v": 1, "langs": clean}, fh)
    os.replace(tmp, path)
    return clean


def cloud_hint(langs):
    """(language_param, post_filter). One language: send it. Several: send none
    and check the reply against the set."""
    if len(langs) == 1:
        return langs[0], True
    return None, True


def local_note(langs):
    """Local engine: no hint, no enforcement. Text for the log."""
    return ("languages %s: local model takes no language hint, not enforced"
            % ",".join(langs))


class Selection(object):
    """Re-reads the file when its mtime changes (cheap, once per phrase)."""

    def __init__(self, path, default):
        self.path = path
        self.default = list(default)
        self._mtime = None
        self._langs = list(default)
        self.source = "default"

    def current(self):
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            m = None
        if m != self._mtime:
            self._mtime = m
            self._langs, self.source = read(self.path, self.default)
        return list(self._langs)


TRAY_ORDER = ["uk", "ru", "en"]


def toggle(current, code, order=None):
    """Tray checkbox rule: flip one language, keep the order, never empty.
    Returns (new_list, error). error is None on success."""
    order = list(order or TRAY_ORDER)
    if code not in order:
        return list(current), "unknown language %s" % code
    if code in current:
        new = [c for c in order if c in current and c != code]
    else:
        new = [c for c in order if c in current or c == code]
    if not new:
        return list(current), "at least one language must stay selected"
    return new, None
