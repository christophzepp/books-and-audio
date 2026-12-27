"""Replay both audio history filters inside a disposable, offline image.

Run with a writable tmpfs mounted at /state and no media or state volumes:
    python -B - original /guard < lidarr29_replay.py
    python -B - integrated /app < lidarr29_replay.py

The third argument may specify another scratch directory for local tests.
The sole stdout line is produced only after every expected outcome passed.
"""
import contextlib
import hashlib
import http.client
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def offline(event, args):
    if event in {"socket.__new__", "socket.connect", "socket.bind", "socket.getaddrinfo"}:
        raise RuntimeError("The audio replay must run without networking")


def samples(root):
    # The FLAC encoder needs a seekable output for the final PCM checksum.
    flac = root / "silence.flac"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "pipe",
         "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", "pipe:0",
         "-c:a", "flac", "-threads", "1", str(flac)],
        input=bytes(44100), cwd=root, check=True, timeout=20,
    )
    # Eight complete MPEG-1 Layer III frames of silence, no MP3 encoder needed.
    mp3 = (bytes.fromhex("fffb9000") + bytes(413)) * 8
    tag = b"TAG" + bytes(125)
    field = struct.pack("<II", 4, 0) + b"Title\x00Demo"
    ape = field + struct.pack("<8s4I8x", b"APETAGEX", 2000, len(field) + 32, 1, 0)
    return {
        "01.flac": flac.read_bytes() + tag,
        "02.mp3": mp3 + ape + tag,
        "03.mp3": mp3 + b"LYRICSBEGIN000011LYRICS200",
        "04.mp3": mp3,
    }


def request(module, gate, port, mode, rows):
    """Run the actual handler with in-memory HTTP responses and no listener."""
    path = "/api" if port == 8080 else "/api/sabnzbd/api"
    target = path + "?mode=" + mode + "&output=json"
    payload = json.dumps({mode: {"slots": rows}}).encode()
    calls, responses = [], []

    class LocalResponse:
        status = 200
        length = 0

        def request(self, method, uri, body, headers):
            calls.append((method, uri, body))

        def getresponse(self):
            return self

        def getheader(self, name, default):
            return default

        def read(self, size):
            return payload[:size]

        def close(self):
            pass

    client = module.Handler.__new__(module.Handler)
    client.server = SimpleNamespace(
        source=port, server_port=port, gate=gate, shadow=False, lidarr="lidarr",
        backend=urlsplit("http://fixture.invalid:8080"),
    )
    client.command, client.path = "GET", target
    client.headers = http.client.HTTPMessage()
    client.client_address = ("127.0.0.1", 1)
    client.respond = lambda status, body, *rest: responses.append((status, body))
    with patch.object(module.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 0))]), \
            patch.object(http.client, "HTTPConnection", return_value=LocalResponse()):
        client.handle_api()
    require(calls == [("GET", target, None)], "Unexpected upstream operation")
    require(len(responses) == 1 and responses[0][0] == 200, "Unexpected filter response")
    return json.loads(responses[0][1])[mode]["slots"]


def drain(gate):
    deadline = time.monotonic() + 40
    while gate.todo.unfinished_tasks:
        require(time.monotonic() < deadline, "Audio worker timed out")
        time.sleep(0.01)


def run_source(module, gate, port, tracks):
    results = {}
    base = module.BASE
    tidarr = port == 8081
    parent = base / "tidarr" if tidarr else base
    parent.mkdir(exist_ok=True)

    def verify(case, actual, expected):
        require(case not in results and actual == expected, f"Source {port} failed {case}")
        results[case] = actual

    def item(ident, files=None):
        folder = parent / str(ident)
        if files is not None:
            folder.mkdir()
            for title, content in files.items():
                (folder / title).write_bytes(content)
        return dict(
            name=str(ident), category="music", status="Completed",
            storage=f"/downloads/{ident}" if tidarr else str(folder),
            nzo_id=("tidarr_nzo_" if tidarr else "sab_nzo_") + str(ident),
        )

    def history(row):
        return request(module, gate, port, "history", [row])

    def held(row, reason):
        return [dict(row, status="Verifying", storage="", fail_message="Audiopruefung: " + reason)]

    def last():
        row = gate.db.execute(
            "SELECT key,verdict,n,counts FROM checks WHERE source=? ORDER BY rowid DESC LIMIT 1", (port,)
        ).fetchone()
        require(row is not None, "Missing worker verdict")
        return row[0], [row[1], row[2], json.loads(row[3])]

    good = item(8101, tracks)
    verify("initial-hold", history(good), held(good, "checking"))
    drain(gate)
    verify("tagged-audio", last()[1], ["ok", 4, {"ok_id3v1": 2, "ok_lyrics": 1, "ok": 1}])
    with patch.object(module, "decode", side_effect=RuntimeError("unexpected second decode")):
        verify("cached-complete", history(good), [good])
        drain(gate)

    bad = item(8102, {"bad.mp3": tracks["04.mp3"][:-21]})
    verify("broken-hold", history(bad), held(bad, "checking"))
    drain(gate)
    bad_key, bad_result = last()
    verify("truncated-frame", bad_result, ["defekt", 1, {"defekt": 1}])
    verify("defective-history", history(bad), held(bad, "defekt"))
    gate.existing.add(bad_key)
    verify("previous-hidden", history(bad), [])

    # Create an additional file while the first one is being decoded.
    initial = item(8103, {"a.mp3": tracks["04.mp3"]})
    decode = module.decode

    def change_during_decode(path):
        result = decode(path)
        (parent / "8103" / "b.mp3").write_bytes(tracks["04.mp3"])
        return result

    with patch.object(module, "decode", change_during_decode):
        verify("unstable-hold", history(initial), held(initial, "checking"))
        drain(gate)
    verify("changed-inventory", last()[1], ["changed", 1, {"ok": 1}])
    verify("changed-recheck", history(initial), held(initial, "checking"))
    drain(gate)
    verify("changed-confirm", last()[1], ["ok", 2, {"ok": 2}])
    verify("changed-complete", history(initial), [initial])

    empty = item(8104, {"cover.jpg": b""})
    verify("empty-hold", history(empty), held(empty, "checking"))
    drain(gate)
    verify("empty-unknown", history(empty), held(empty, "unklar"))
    verify("missing-hidden", history(item(8105)), [])
    invalid = dict(good, nzo_id="tidarr_nzo_91") if tidarr else dict(good, storage=str(base / ".." / "8101"))
    verify("invalid-source", history(invalid), held(invalid, "unklar"))
    (parent / "8106").symlink_to(parent / "8101")
    linked = item(8106)
    verify("symlink-blocked", history(linked), held(linked, "unklar"))
    foreign = dict(bad, category="other")
    verify("foreign-preserved", history(foreign), [foreign])
    active = dict(good, status="Downloading")
    verify("queue", request(module, gate, port, "queue", [good, active]),
           [dict(good, status="Verifying", storage=""), active])

    # Exclude only the ephemeral directory name. No file mtimes, inodes,
    # worker scheduling, encoder version or SQLite keys enter the digest.
    normalized = json.dumps(results, sort_keys=True, separators=(",", ":")).replace(str(base), "{base}")
    return {"digest": hashlib.sha256(normalized.encode()).hexdigest(), "cases": len(results)}


def main():
    require(len(sys.argv) in (3, 4) and sys.argv[1] in ("original", "integrated"),
            "Expected original /guard or integrated /app, optionally followed by scratch root")
    integrated = sys.argv[1] == "integrated"
    code = Path(sys.argv[2]).resolve(strict=True)
    scratch = Path(sys.argv[3] if len(sys.argv) == 4 else "/state").resolve(strict=True)
    sys.dont_write_bytecode = True
    sys.addaudithook(offline)
    sys.path.insert(0, str(code))
    module = importlib.import_module("lidarr29_engine.gate167" if integrated else "gate167")
    for loaded in (module, sys.modules[module.decode.__module__]):
        require(code in Path(loaded.__file__).resolve().parents, "Wrong module origin")
    require(shutil.which("ffmpeg"), "A local ffmpeg executable is required")
    os.environ.pop("FFREPORT", None)
    with tempfile.TemporaryDirectory(prefix="audio-replay-", dir=scratch) as work:
        root = Path(work)
        os.environ["SQLITE_TMPDIR"] = os.environ["TMPDIR"] = work
        module.BASE, module.STATE = root / "complete", root / "state"
        module.BASE.mkdir()
        module.STATE.mkdir()
        tracks = samples(root)
        with contextlib.redirect_stdout(io.StringIO()):
            gate = module.Gate(module.STATE, workers=2) if integrated else module.Gate()
            try:
                result = {name: run_source(module, gate, port, tracks)
                          for name, port in (("tidarr", 8081), ("sab", 8080))}
            finally:
                drain(gate)
                if integrated:
                    gate.close()
                else:
                    # Original threads are daemon workers without a stop API.
                    gate.db.close()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
