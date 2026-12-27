"""Read-only evidence for Powarr rejection in Books & Audio.

Based on powarr/backend/app/services/import_matcher.py, remove_from_download_clients
and _check_orphans. Match the exact client instead of trying every client. An
unavailable presence check is always inconclusive. Only Arr can issue the
already authorized removal. These functions never request a deletion.
"""

import contextlib
import json
import os
from pathlib import PurePosixPath

import music22
import music_clients
from music_audio import Review, digest, inventory, mounted, opened, relative

STORE = "triage25-evidence:"


def _profile(db, name):
    profile = db.get("clients", {}).get(name, {})
    if (
        profile.get("kind") not in ("sabnzbd", "nzbget")
        or not profile.get("category")
        or not profile.get("secret")
    ):
        raise Review("Gleichnamiges SABnzbd- oder NZBGet-Profil mit Kategorie unter Musik einrichten.")
    return profile


def _sab(session, ctx):
    for mode in ("queue", "history"):
        start = 0
        total = None
        while True:
            music22.require_window(ctx)
            reply = session.fetch(
                "/api", params=dict(apikey=session.key, mode=mode, output="json", start=start, limit=500)
            )
            if reply.get("error") or reply.get("status") is False:
                raise Review("Fehler beim Abrufen der SABnzbd-Nachweise.")
            page = reply[mode]
            items = page["slots"]
            if not isinstance(items, list) or len(items) > 500 or start + len(items) > 2000:
                raise Review("SABnzbd-Liste unvollständig oder zu umfangreich.")
            expected = page.get("noofslots", page.get("total"))
            if expected is not None:
                if (
                    not str(expected).isdecimal()
                    or int(expected) < start + len(items)
                    or int(expected) > 2000
                    or (total is not None and total != int(expected))
                ):
                    raise Review("SABnzbd-Liste unvollständig oder während der Prüfung geändert.")
                total = int(expected)
            for item in items:
                yield (
                    item["nzo_id"],
                    item.get("storage"),
                    item.get("category"),
                    mode == "history" and item["status"] == "Completed" and not item.get("fail_message"),
                )
            start += len(items)
            if total == start or (total is None and len(items) < 500):
                break
            if not items:
                raise Review("Keine vollständige SABnzbd-Antwort.")


def _nzbget(session, ctx):
    for method, params in (("listgroups", []), ("history", [False])):
        music22.require_window(ctx)
        reply = session.fetch(
            "/jsonrpc", auth=(session.user, session.key), json=dict(method=method, params=params, id=1)
        )
        if reply.get("error") or not isinstance(reply.get("result"), list) or len(reply["result"]) > 2000:
            raise Review("Keine vollständige NZBGet-Antwort.")
        for item in reply["result"]:
            yield (
                item["NZBID"],
                item.get("FinalDir") or item.get("DestDir"),
                item.get("Category"),
                method == "history" and item["Status"].startswith("SUCCESS/"),
            )


def _presence(profile, ctx, ident, folder, *, after):
    session = music_clients.Session(profile, ctx)
    try:
        client_root = profile["prefix"]
        download = PurePosixPath(client_root) / folder
        seen = set()
        found = False
        read = _sab if profile["kind"] == "sabnzbd" else _nzbget
        for key, path, category, finished in read(session, ctx):
            if type(key) not in (str, int) or not key or str(key).casefold() in seen:
                raise Review("Client-ID fehlt oder ist nicht eindeutig.")
            seen.add(str(key).casefold())
            if str(key).casefold() == ident.casefold():
                if after:
                    raise Review("Der Download steht noch im Client oder in dessen Verlauf.")
                if (
                    str(key) != ident
                    or not finished
                    or category != profile["category"]
                    or relative(path, client_root) != folder
                ):
                    raise Review("Status, Zuordnung, Pfad oder Kategorie im Client weicht ab.")
                found = True
            elif path:
                relative(path, "/")
                other = PurePosixPath(path)
                if other.is_relative_to(download) or download.is_relative_to(other):
                    raise Review("Ein weiterer Auftrag nutzt denselben Downloadpfad.")
        if not after and not found:
            raise Review("Abgeschlossener Auftrag im Download-Client nicht gefunden.")
    finally:
        session.http.close()


@contextlib.contextmanager
def _parent(root, folder):
    if len(folder.parts) > 1:
        with opened(root, folder.parent, directory=True) as fd:
            yield fd
    else:
        fd = os.open(mounted(root), os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        try:
            yield fd
        finally:
            os.close(fd)


def _folder_id(fd):
    stat = os.fstat(fd)
    return [stat.st_dev, stat.st_ino]


def capture(db, ctx, row, entries):
    """Bind the confirmation to the actual profile, directory and complete file list."""
    music22.require_window(ctx)
    name = row["downloadClient"]
    profile = _profile(db, name)
    ident = row["downloadId"]
    folder = music22.folder_of(row, db.config)
    try:
        _presence(profile, ctx, ident, folder, after=False)
        music22.require_window(ctx)
        root = music22.DOWNLOADS
        with _parent(root, folder) as fd, opened(root, folder, directory=True) as sub:
            before = _folder_id(fd)
            child = _folder_id(sub)
            files = inventory(root, folder, db.config, allow_empty=True)
            sizes = {str(relative(item["path"], row["outputPath"])): item.get("size") for item in entries}
            if (
                not files
                or len(sizes) != len(entries)
                or set(files) != set(sizes)
                or any(
                    type(sizes[n]) is not int or sizes[n] != s[2] or s[-1] != 1 or s[0] != child[0]
                    for n, s in files.items()
                )
                or before[0] != child[0]
            ):
                raise Review("Dateiliste, Größe oder Verknüpfungen widersprechen der Freigabe.")
            with opened(root, folder, directory=True) as verify:
                if _folder_id(verify) != child:
                    raise Review("Downloadordner wurde ersetzt.")
        return dict(
            client=name,
            serviceKind=profile["kind"],
            profile=digest(profile),
            download=ident,
            folder=str(folder),
            inbox=db.config["inbox"],
            parent=before,
            directory=child,
            files=digest(files),
            count=len(files),
        )
    except Review:
        raise
    except Exception:
        raise Review(
            "Client oder Downloadpfad nicht eindeutig prüfbar. Kein Löschauftrag möglich."
        ) from None


def remember(db, ctx, proof, key, scope, queue_id):
    bound = dict(proof, scope=scope, queue=queue_id, case=key)
    db.put(STORE + key, ctx["seal"](json.dumps(bound)))


def verify(db, ctx, key, scope, service, rows):
    """An empty queue alone cannot attest removal. Rechecks use no mutation APIs."""
    music22.require_window(ctx)
    payload = db.get(STORE + key)
    if not payload:
        raise Review("Für diesen Auftrag ist kein Client-Nachweis hinterlegt.")
    try:
        proof = json.loads(ctx["unseal"](payload))
        profile = _profile(db, proof["client"])
        if (
            proof["case"] != key
            or proof["service"] != service
            or proof["scope"] != scope
            or proof["profile"] != digest(profile)
            or proof["inbox"] != db.config["inbox"]
        ):
            raise Review("Dienst, Pfad oder Clientprofil seit der Bestätigung geändert.")
        if rows.get("totalRecords") != len(rows["records"]) or any(
            r["id"] == proof["queue"]
            or str(r.get("downloadId", "")).casefold() == proof["download"].casefold()
            for r in rows["records"]
        ):
            raise Review("Der Auftrag ist noch in Arr sichtbar oder die Auskunft ist unvollständig.")
        folder = relative("/" + proof["folder"], "/")
        _presence(profile, ctx, proof["download"], folder, after=True)
        music22.require_window(ctx)
        root = music22.DOWNLOADS
        with _parent(root, folder) as fd:
            if _folder_id(fd) != proof["parent"]:
                raise Review("Übergeordneter Downloadordner wurde ersetzt.")
            try:
                os.stat(folder.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                with opened(root, folder, directory=True) as sub:
                    if _folder_id(sub) != proof["directory"] or inventory(
                        root, folder, db.config, allow_empty=True
                    ):
                        raise Review("Dateien liegen noch im Downloadordner oder der Pfad wurde ersetzt.")
        return dict(removed=True, client_verified=True, files_verified=True, count=proof["count"])
    except Review:
        raise
    except Exception:
        raise Review("Client, Arr oder Dateisystem nicht eindeutig prüfbar.") from None
