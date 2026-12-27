"""Client adapters adapted 2026-12-23 from Cleanuparr's Transmission, Deluge,
UTorrent and RTorrent clients. Copyright their contributors. GPL-3.0, see
third_party/care/cleanuparr/LICENSE. Only an explicit purge command may remove data.
"""

import re
from urllib.parse import unquote, quote, urlsplit
from xmlrpc.client import dumps, loads

import care23_profiles as legacy
import music_clients
from music_audio import Review

SUPPORTED = ("qbittorrent", "transmission", "deluge", "utorrent", "rtorrent")


def wanted(name, index, size, priority, done):
    if (
        type(index) is not int
        or type(size) is not int
        or size < 0
        or type(priority) is not int
        or priority < 0
        or type(done) not in (int, float)
        or done < 0
    ):
        raise Review("Datei unvollständig")
    return dict(
        name=name,
        index=index,
        size=size,
        priority=priority,
        progress=0 if done == 0 else 1,
    )


def domains(values):
    hosts = set()
    for url in values:
        try:
            host = urlsplit(url).hostname
        except (ValueError, TypeError):
            return []
        if not host:
            return []
        hosts.add(host)
    return sorted(hosts)


def finish(sample, private, finished, active, paused, tags=None, trackers=(), **extra):
    if tags is not None and (
        not isinstance(tags, list) or any(type(t) is not str for t in tags)
    ):
        raise Review("Fehlerhafte Tagliste")
    state = "inactive"
    if active:
        state = "uploading" if finished else "downloading"
    elif paused:
        state = "pausedUP" if finished else "pausedDL"
    return dict(
        sample,
        private=private if type(private) is bool else None,
        finished=finished,
        state=state,
        tags=tags,
        tracker=trackers[0] if trackers else None,
        all_trackers=trackers,
        completeTrackers=bool(trackers),
        **extra,
    )


class Client(music_clients.Session):
    def __init__(self, cfg, ctx):
        super().__init__(cfg, ctx)
        self.kind = cfg["kind"]
        self.token = None
        self.entries = {}
        self.priorities = {}

    def transmission(self, method, **args):
        reply = self.fetch(
            "/transmission/rpc",
            json=dict(method=method, arguments=args),
            auth=(self.user, self.key),
        )
        if reply.get("result") != "success":
            raise Review("Transmission konnte den Auftrag nicht bestätigen")
        return reply.get("arguments", {})

    def deluge(self, method, *args):
        reply = self.fetch("/json", json=dict(id=19, method=method, params=list(args)))
        if reply.get("id") != 19 or reply.get("error") or "result" not in reply:
            raise Review("Deluge konnte den Auftrag nicht bestätigen")
        return reply["result"]

    def utorrent(self, **params):
        if not self.token:
            login = self.fetch("/gui/token.html", raw=True, auth=(self.user, self.key))
            token = re.search(
                rb'<div[^>]*id=["\x27]token["\x27][^>]*>([A-Za-z0-9._-]+)</div>', login
            )
            if not token:
                raise Review("µTorrent-Sitzung nicht verfügbar")
            self.token = token[1].decode()
        reply = self.fetch(
            "/gui/", params=dict(params, token=self.token), auth=(self.user, self.key)
        )
        if not isinstance(reply, dict) or reply.get("error"):
            raise Review("µTorrent-Antwort unklar")
        return reply

    def xml_action(self, method, *args):
        if method not in ("d.custom1.set", "d.stop", "d.erase", "f.priority.set"):
            raise Review("rTorrent-Aktion unbekannt")
        raw = self.fetch(
            "",
            raw=True,
            data=dumps(args, methodname=method).encode(),
            headers={"Content-Type": "text/xml"},
            auth=(self.user, self.key),
        )
        if (
            len(raw) > 10240
            or b"<!" in raw
            or b"\0" in raw
            or not raw.decode("utf-8").lstrip().startswith(("<?xml", "<methodResponse"))
        ):
            raise Review("Ungültige RPC-Antwort")
        if raw.lstrip().startswith(b"<?xml"):
            header = raw.split(b"?>", 1)[0].lower()
            if b"encoding" in header and not re.search(
                rb"""encoding\s*=\s*['"]utf-8['"]""", header
            ):
                raise Review("rTorrent erwartet UTF-8")
        response, name = loads(raw)
        if name or len(response) != 1 or type(response[0]) not in (str, int):
            raise Review("rTorrent-Antwort unklar")

    def downloads(self, cfg):
        if self.kind == "transmission":
            fields = "hashString name status labels downloadDir uploadRatio secondsSeeding percentDone error isPrivate trackerStats downloadedEver addedDate activityDate peersSendingToUs rateDownload rateUpload".split()
            for item in self.transmission("torrent-get", fields=fields)["torrents"]:
                tags = item["labels"]
                category = (
                    cfg["category"] if cfg["category"] in tags else ",".join(tags)
                )
                completed = item["percentDone"] == 1 and not item["error"]
                value = music_clients.row(
                    item["hashString"],
                    item["name"],
                    category,
                    legacy._join(item["downloadDir"], item["name"]),
                    item["status"],
                    completed,
                    item["uploadRatio"],
                    item["secondsSeeding"],
                )
                raw = item.get("trackerStats") or []
                current = [t for t in raw if not t.get("isBackup")]
                # TransmissionItemWrapper: a successful or in-flight announce takes precedence.
                failed = bool(current) and all(
                    t.get("lastAnnounceSucceeded") is False
                    and t.get("hasAnnounced") is True
                    and t.get("announceState") != 3
                    for t in current
                )
                available = [t.get("seederCount") for t in current]
                seeds = (
                    max(available)
                    if available and all(type(i) is int and i >= 0 for i in available)
                    else None
                )
                inactive = 0 if any((item.get(key) or 0)>0 for key in ("rateDownload","rateUpload")) else legacy._seconds(item.get("activityDate"))
                yield finish(
                    value,
                    item.get("isPrivate"),
                    completed,
                    item["status"] in (4, 6),
                    item["status"] == 0,
                    tags,
                    domains(t.get("announce") for t in raw),
                    added=item.get("addedDate"),
                    received=item.get("downloadedEver"),
                    seeders=seeds,
                    linked=item.get("peersSendingToUs"),
                    inactive=inactive / 86400 if inactive != None else None,
                    client_fault={1:'Trackerwarnung',2:'Trackerfehler',3:'Lokaler Fehler'}.get(item.get('error'),''),
                    failure=[t.get("lastAnnounceResult") for t in current]
                    if failed
                    else [],
                )
        elif self.kind == "deluge":
            if self.deluge("auth.login", self.key) is not True:
                raise Review("Deluge-Anmeldung fehlgeschlagen")
            fields = "name save_path state label progress ratio seeding_time total_seeds num_seeds time_added total_done private trackers last_seen_complete last_activity tracker_status upload_payload_rate download_payload_rate".split()
            result = self.deluge("web.update_ui", fields, {})
            for key, t in result["torrents"].items():
                completed = t["progress"] == 100
                category = t.get("label")
                value = music_clients.row(
                    key,
                    t["name"],
                    category,
                    legacy._join(t["save_path"], t["name"]),
                    t["state"],
                    completed,
                    t["ratio"],
                    t["seeding_time"],
                )
                yield finish(
                    value,
                    t.get("private"),
                    completed,
                    t["state"] in ("Downloading", "Seeding"),
                    t["state"] == "Paused",
                    [category] if category else [],
                    domains(a.get("url") for a in t.get("trackers", [])),
                    added=t.get("time_added"),
                    linked=t.get("num_seeds"),
                    received=t.get("total_done"),
                    client_fault='Deluge-Fehler' if t['state']=='Error' else '',
                    seeders=t.get("total_seeds"),
                    failure=[t['tracker_status']] if len(t.get('trackers') or [])==1 and t.get('tracker_status') else [],
                    inactive=0 if any((t.get(key) or 0)>0 for key in ('upload_payload_rate','download_payload_rate')) else legacy._seconds(t.get('last_activity'))/86400 if legacy._seconds(t.get('last_activity')) is not None else None,
                )
        elif self.kind == "utorrent":
            for t in self.utorrent(list=1)["torrents"]:
                if not isinstance(t, list) or len(t) < 27:
                    raise Review("µTorrent-Auftrag unvollständig")
                completed = t[4] == 1000
                bits = t[1]
                paused = bool(bits & 32 or not bits & 1)
                active = bool(bits & 1 and bits & 8 and not bits & (2 | 16 | 32))
                value = music_clients.row(
                    t[0],
                    t[2],
                    t[11],
                    t[26],
                    bits,
                    completed,
                    t[7] / 1000,
                    legacy._seconds(t[24]) if completed else None,
                )
                yield finish(
                    value,
                    None,
                    completed,
                    active,
                    paused,
                    [t[11]] if t[11] else [],
                    added=t[23],
                    linked=t[14],
                    received=t[5],
                    client_fault='µTorrent-Fehler' if bits&16 else '',
                    seeders=t[15],
                )
        elif self.kind == "rtorrent":
            for t in legacy._xml(self):
                (
                    key,
                    name,
                    privacy,
                    size,
                    done,
                    speed,
                    ratio,
                    state,
                    complete,
                    since,
                    label,
                    base,
                    folder,
                    active,
                    multi,
                ) = t
                if type(label) is not str:
                    raise Review("Ungültige Flood-Tags")
                tags = [unquote(tag) for tag in label.split(",") if tag]
                category = (
                    cfg["category"] if cfg["category"] in tags else unquote(label)
                )
                completed = size > 0 and complete == 1 and done == size
                value = music_clients.row(
                    key,
                    name,
                    category,
                    base or (folder if multi else legacy._join(folder, name)),
                    state,
                    completed,
                    ratio / 1000 if ratio >= 0 else None,
                    legacy._seconds(since) if completed else None,
                )
                yield finish(
                    value,
                    privacy == 1 if privacy in (1, 0) else None,
                    completed,
                    state == 1 and active == 1,
                    state == 0,
                    tags,
                    raw_label=label,
                    received=done,
                )

    def enrich(self, item, need_trackers=False):
        if self.kind=='rtorrent' and need_trackers:
            hosts=domains(r[0] for r in legacy._xml(self,item['id'],trackers=True))
            item.update(all_trackers=hosts,tracker=hosts[0] if hosts else None,completeTrackers=bool(hosts))
        if self.kind == "utorrent":
            data = self.utorrent(action="getprops", hash=item["id"])["props"]
            if (
                len(data) != 1
                or data[0].get("hash", "").casefold() != item["id"].casefold()
            ):
                raise Review("µTorrent-Eigenschaften nicht eindeutig")
            pex = data[0].get("pex")
            hosts = domains(
                t.strip() for t in data[0].get("trackers", "").splitlines() if t.strip()
            )
            item.update(
                private=pex == -1 if type(pex) is int and pex in (-1, 0, 1) else None,
                tracker=hosts[0] if hosts else None,
                all_trackers=hosts,
                completeTrackers=bool(hosts),
            )

    def files(self, key):
        if self.kind == "transmission":
            result = self.transmission(
                "torrent-get", ids=[key], fields=["hashString", "files", "fileStats"]
            )["torrents"]
            if len(result) != 1 or result[0]["hashString"] != key:
                raise Review("Transmission-Dateien nicht eindeutig")
            files, stats = result[0]["files"], result[0]["fileStats"]
            if len(files) != len(stats) or any(
                type(item.get("wanted")) is not bool for item in stats
            ):
                raise Review("Transmission-Dateistatus unvollständig")
            rows = [
                wanted(
                    item["name"],
                    i,
                    item["length"],
                    int(stats[i]["wanted"]),
                    item["bytesCompleted"],
                )
                for i, item in enumerate(files)
            ]
        elif self.kind == "deluge":
            response = self.deluge(
                "core.get_torrent_status",
                key,
                ["files", "file_progress", "file_priorities"],
            )
            files, progress, priority = (
                response[k] for k in ("files", "file_progress", "file_priorities")
            )
            if not len(files) == len(progress) == len(priority):
                raise Review("Deluge-Dateistatus unvollständig")
            if sorted(f["index"] for f in files) != list(range(len(files))):
                raise Review("Deluge-Dateinummern nicht eindeutig")
            self.priorities[key] = priority
            rows = [
                wanted(
                    f["path"],
                    f["index"],
                    f["size"],
                    priority[f["index"]],
                    progress[f["index"]],
                )
                for f in files
            ]
        elif self.kind == "utorrent":
            pair = self.utorrent(action="getfiles", hash=key)["files"]
            if len(pair) != 2 or pair[0].casefold() != key.casefold():
                raise Review("µTorrent-Dateien nicht eindeutig")
            rows = [wanted(f[0], i, f[1], f[3], f[2]) for i, f in enumerate(pair[1])]
        else:
            rows = [
                wanted(f[0], i, f[1], f[2], f[3])
                for i, f in enumerate(legacy._xml(self, key))
            ]
        if not 1 <= len(rows) <= 5000:
            raise Review("Dateiliste unvollständig oder zu lang")
        return rows

    def issue(self, action):
        key = action["hash"]
        row = self.entries[key]
        op, target, indices = (action[k] for k in ("op", "target", "indices"))
        if op == "skip" and not indices:
            raise Review("Dateiauswahl fehlt")
        if self.kind == "transmission":
            args = dict(ids=[key])
            if op == "skip":
                self.transmission("torrent-set", **args, **{"files-unwanted": indices})
            elif op == "tag":
                self.transmission("torrent-set", **args, labels=[*row["tags"], target])
            elif op == "pause":
                self.transmission("torrent-stop", **args)
            elif op in ("detach","purge"):
                self.transmission(
                    "torrent-remove", **args, **{"delete-local-data": op=="purge"}
                )
            else:
                raise Review("Aktion für Transmission nicht möglich")
        elif self.kind == "deluge":
            if op == "skip":
                priorities = [
                    0 if i in indices else v for i, v in enumerate(self.priorities[key])
                ]
                result = self.deluge(
                    "core.set_torrent_options", [key], {"file_priorities": priorities}
                )
            elif op == "pause":
                result = self.deluge("core.pause_torrents", [key])
            elif op in ("detach","purge"):
                result = self.deluge("core.remove_torrents", [key], op=="purge")
            elif op == "category":
                if target not in self.deluge("label.get_labels"):
                    raise Review("Ziel-Label prüfen")
                result = self.deluge("label.set_torrent", key, target)
            else:
                raise Review("Aktion für Deluge nicht möglich")
            if result not in (None, True, []):
                raise Review("Deluge meldet Fehler")
        elif self.kind == "utorrent":
            args = dict(hash=key)
            if op == "skip":
                self.utorrent(action="setprio", p=0, f=indices, **args)
            elif op == "pause":
                self.utorrent(action="stop", **args)
            elif op in ("detach","purge"):
                self.utorrent(action="removedatatorrent" if op=="purge" else "removetorrent", **args)
            elif op == "category":
                self.utorrent(action="setprops", s="label", v=target, **args)
            else:
                raise Review("Aktion für µTorrent nicht möglich")
        elif self.kind == "rtorrent":
            key = key.upper()
            if op == "skip":
                for i in indices:
                    self.xml_action("f.priority.set", f"{key}:f{i}", 0)
            elif op == "pause":
                self.xml_action("d.stop", key)
            elif op == "detach":
                self.xml_action("d.erase", key)
            elif op == "tag":
                # FloodTags.Append preserves the existing escaped segments verbatim.
                self.xml_action(
                    "d.custom1.set",
                    key,
                    ",".join(filter(None, [row["raw_label"], quote(target, safe="")])),
                )
            else:
                raise Review("Aktion für rTorrent nicht möglich")

    def inspect(self, cfg, run):
        try:
            rows = []
            for row in self.downloads(cfg):
                if len(rows) >= 1000 or not re.fullmatch("[a-fA-F0-9]{40}", row["id"]):
                    raise Review("Unvollständige Clientliste")
                rows.append(row)
                self.entries[row["id"]] = row
            return run(rows, self)
        except Review:
            raise
        except Exception:
            raise Review("Clientantwort prüfen") from None
        finally:
            self.http.close()
