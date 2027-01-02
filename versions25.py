"""Build-time inventory of Books & Audio program assets, checked only on request."""

import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILE = "versions25.json"
gate = threading.Lock()


def inventory(base):
    records = {}

    def add(f):
        name = f.relative_to(base).as_posix()
        if f.is_symlink() or not f.is_file():
            raise ValueError("Kein regulärer Programmeintrag.")
        with f.open("rb") as raw:
            records[name] = hashlib.file_digest(raw, "sha256").hexdigest()

    for name in ("VERSION", "requirements.txt"):
        add(base / name)
    for f in base.glob("*.py"):
        if not f.name.startswith("test_"):
            add(f)
    for name in ("admin_static", "third_party", "cardcal26_engine", "dav26_engine", "lidarr29_engine", "delivery75"):
        for f in (base / name).rglob("*"):
            if set(f.parts) & {"__pycache__", "node_modules"} or f.suffix == ".pyc":
                continue
            if f.is_symlink() or not f.is_dir():
                add(f)
    return records


def build(base=ROOT):
    records = inventory(base)
    (base / FILE).write_text(json.dumps(records, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def check(base=ROOT):
    if not gate.acquire(False):
        raise ValueError("Prüfung läuft bereits.")
    try:
        index = base / FILE
        if not index.is_file() or index.is_symlink():
            raise ValueError("Prüfliste fehlt. Bitte das vollständige Paket verwenden.")
        expected = json.loads(index.read_text("utf-8"))
        actual = inventory(base)
        changed = sorted(k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k))
        return dict(ok=not changed, files=len(expected), count=len(changed), changes=changed[:100])
    finally:
        gate.release()


if __name__ == "__main__":
    if sys.argv[1:] == ["--build"]:
        build()
    elif sys.argv[1:] not in ([], ["--check"]):
        raise SystemExit("versions25.py [--check | --build]")
    report = check()
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["ok"] else 1)
