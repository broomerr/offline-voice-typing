"""Engine registry v1 (read-only). Spec: handoffs/2026-12-08_system-architect_
engine-registry-language-slb.md, sections 1.2-1.3.

Declarative: reads engines.json; never downloads, never hashes, never switches
the engine. Selection stays a code change (the registry `enabled` flag).
Pure functions; tests in tests/test_engines.py.
"""
import json
import os

REQUIRED = ["id", "display", "enabled", "runtime", "load", "languages",
            "lang_report", "lang_force", "streaming", "license"]
LANG_REPORT = {"none", "token-argmax", "label+prob", "forced-only", "TBD"}


def load(path):
    """Return (registry, warnings). registry = {'default': id, 'engines': [..]}
    or None when the file is missing or unreadable. Invalid entries are dropped
    with a warning; a single broken entry never hides the others."""
    warnings = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None, ["engines.json not found"]
    except Exception as exc:
        return None, ["engines.json unreadable: %s" % exc]
    if not isinstance(data, dict) or data.get("v") != 1:
        return None, ["engines.json: unsupported version"]
    good = []
    for e in data.get("engines", []):
        missing = [k for k in REQUIRED if k not in e]
        if missing:
            warnings.append("engine %r: missing %s" % (e.get("id"), missing))
            continue
        if e["lang_report"] not in LANG_REPORT:
            warnings.append("engine %r: unknown lang_report %r"
                            % (e["id"], e["lang_report"]))
            continue
        good.append(e)
    ids = [e["id"] for e in good]
    default = data.get("default")
    if default not in ids:
        warnings.append("default %r is not a valid engine" % default)
        default = None
    return {"default": default, "engines": good}, warnings


def installed(entry, hub_dir):
    """stat-only check: every file exists under
    hub_dir/models--<repo>/snapshots/<revision>/ with the expected size.
    Engines without files (not downloadable from a repo) are not installed."""
    load_ = entry.get("load") or {}
    files = load_.get("files") or []
    repo, rev = load_.get("hf_repo"), load_.get("revision")
    if not files or not repo or not rev:
        return False
    base = os.path.join(hub_dir, "models--" + repo.replace("/", "--"),
                        "snapshots", rev)
    for f in files:
        p = os.path.join(base, f["name"])
        try:
            size = os.path.getsize(p)
        except OSError:
            return False
        if f.get("size") is not None and size != f["size"]:
            return False
    return True


def selectable(entry, hub_dir):
    """(ok, reason). Only enabled, installed, core-runtime engines are selectable
    (spec 1.3). The first failing reason is returned, in spec order."""
    if entry["runtime"].get("env") != "core":
        return False, "needs a separate runtime"
    if not installed(entry, hub_dir):
        return False, "not installed"
    if not entry.get("enabled"):
        return False, "not tested yet"
    return True, ""


def language_summary(entry, user_langs):
    """Spec 1.3: the user's languages first in their order, then +N; the user's
    languages the engine lacks are named explicitly ("no uk de")."""
    have = set(entry.get("languages") or [])
    shown = [l for l in user_langs if l in have]
    missing = [l for l in user_langs if l not in have]
    extra = len(have - set(user_langs))
    text = " ".join(shown)
    if extra:
        text += " +%d" % extra
    if missing:
        sep = " · " if text else ""
        text += sep + "no " + " ".join(missing)
    return text.strip()
