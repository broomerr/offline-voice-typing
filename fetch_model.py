# -*- coding: utf-8 -*-
"""РУЧНЕ завантаження локальної моделі розпізнавання. Запускає ЛЮДИНА;
dictate.py цей файл НІКОЛИ не викликає і сам нічого не качає.

  venv\\Scripts\\python.exe fetch_model.py --check   # що є на диску (без мережі)
  venv\\Scripts\\python.exe fetch_model.py           # показати план, спитати y/N

Качає прив'язану (pinned) ревізію в models\\hub (HF_HOME=models). Розмір для
Parakeet v3 int8 ~ 670 МБ. Для моделі без запису в PINNED відмовляється.
"""
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(BASE / "models"))
PINNED = {  # repo -> commit (ревізія, з якою модель перевірена)
    "istupakov/parakeet-tdt-0.6b-v3-onnx":
        "8f23f0c03c8761650bdb5b40aaf3e40d2c15f1ce",
}


def settings():
    out = {}
    f = BASE / "settings.txt"
    if f.exists():
        for raw in f.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().upper()] = v.strip()
    return out


def main():
    cfg = settings()
    model = cfg.get("LOCAL_MODEL", "nemo-parakeet-tdt-0.6b-v3")
    quant = cfg.get("LOCAL_QUANT", "int8")
    from onnx_asr.resolver import model_repos
    repo = model if "/" in model else model_repos.get(model)
    rev = PINNED.get(repo)
    hub = Path(os.environ["HF_HOME"]) / "hub"
    snap = hub / ("models--" + str(repo).replace("/", "--")) / "snapshots" / str(rev)
    print("model=%s quant=%s repo=%s\nrevision=%s\ndestination=%s"
          % (model, quant, repo, rev, snap))
    present = snap.is_dir() and any(snap.glob("*.%s.onnx" % quant))
    print("installed: %s" % ("yes" if present else "NO"))
    if "--check" in sys.argv:
        return 0 if present else 1
    if rev is None:
        print("refusing: no pinned revision for %r (edit PINNED)" % repo)
        return 2
    if present:
        print("nothing to do")
        return 0
    if input("Download about 670 MB from huggingface.co now? [y/N] ").strip().lower() != "y":
        print("cancelled")
        return 1
    os.environ.pop("HF_HUB_OFFLINE", None)      # this script is the only place that may go online
    from huggingface_hub import snapshot_download
    path = snapshot_download(repo, revision=rev, cache_dir=str(hub),
                             allow_patterns=["config.json", "vocab.txt",
                                             "*.%s.onnx" % quant])
    print("done:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
