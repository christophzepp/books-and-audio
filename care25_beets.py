"""Isolated Beets library task using the installed Beets interpreter.
Adapted from Beets-Flask library/stats.py and importer/session.py duplicate resolution.
MIT, see third_party/care/beets/LICENSE. No server, shell, plugin code or arbitrary paths.
"""

import json
import os
import sys
import hashlib
from pathlib import Path
import itertools


def field(item, key, default=""):
    value = item.get(key)
    return value if value is not None else default


def sources(item):
    """Port of Beets-Flask library/resources.py __get_id and source deduplication."""
    data = {}
    for prefix in ("mb", "spotify", "tidal", "discogs"):
        values = {}
        for key in ("artist", "album", "track"):
            value = item.get(f"{prefix}_{key}_id") or item.get(f"{prefix}_{key}id")
            if value:
                values[key] = str(value)[:100]
        if values:
            data[prefix] = values
    mb = data.get("mb", {})
    key = "track" if "track" in mb else "album"
    for prefix in ("spotify", "tidal", "discogs"):
        if mb.get(key) and data.get(prefix, {}).get(key) == mb[key]:
            data[prefix] = data.pop("mb") | data[prefix]
            break
    return data


def record(item, console=False):
    data = {
        name: str(field(item, name))[:240]
        for name in (
            "albumartist",
            "artist",
            "album",
            "title",
            "label",
            "genre",
            "format",
            "mb_albumid",
            "mb_trackid",
        )
    }
    for k in (
        "id",
        "album_id",
        "year",
        "disc",
        "track",
        "bitrate",
        "samplerate",
        "length",
        "added",
    ):
        data[k] = int(field(item, k, 0) or 0)
    if not data["genre"]:
        genres = field(item, "genres", [])
        if isinstance(genres, (tuple, list)):
            data["genre"] = "; ".join(str(g) for g in genres)[:240]
    if field(item, "path"):
        path = os.fsdecode(item.path)
        data["filekey"] = hashlib.sha256(os.fsencode(path)).hexdigest()
    data["sources"] = sources(item)
    if console:
        for key in ("composer", "country", "catalognum", "artist_sort", "albumartist_sort",
                    "albumstatus", "media", "language", "isrc", "mb_releasetrackid", "albumtype",
                    "artist_credit", "albumartist_credit", "grouping", "subtitle", "disctitle",
                    "lyricist", "arranger", "script", "barcode", "asin", "mb_releasegroupid",
                    "mb_artistid", "mb_albumartistid"):
            data[key] = str(field(item, key))[:240]
        for key in ("tracktotal", "disctotal", "month", "day", "bitdepth", "channels", "bpm", "comp",
                    "original_year", "original_month", "original_day"):
            data[key] = int(field(item, key, 0) or 0)
        for key in ("artists", "albumartists", "genres", "albumtypes", "artists_sort",
                    "albumartists_sort", "mb_artistids", "mb_albumartistids"):
            values = field(item, key)
            if isinstance(values, (tuple, list)):
                data[key] = [str(x)[:240] for x in values[:80]]
    return data


def stats(lib):
    # Beets-Flask stats, sum stored file sizes to avoid an extra library walk.
    with lib.transaction() as tx:
        albums, labels, artists = tx.query(
            "SELECT COUNT(*), COUNT(DISTINCT NULLIF(label,'')), COUNT(DISTINCT NULLIF(albumartist,'')) FROM albums"
        )[0]
        tracks, latest, modified, runtime, amount = tx.query(
            "SELECT COUNT(*), MAX(added), MAX(mtime), SUM(length), SUM(length*bitrate/8) FROM items"
        )[0]
    return dict(
        albums=albums,
        labels=labels,
        artists=artists,
        tracks=tracks,
        runtime=int(runtime or 0),
        size=int(amount or 0),
        latest=latest,
        modified=modified,
    )


def signature(item):
    return (
        field(item, "disc", 1) or 1,
        field(item, "track", 0),
        str(field(item, "title")).strip().casefold(),
    )


def beneath(path, roots):
    if ".." in path.parts:
        return False
    for base in roots:
        if not path.is_relative_to(base):
            continue
        # A platform may use aliases above the administrator-approved base.
        # Check the base itself and every component below it.
        for parent in path.parents:
            if parent.is_symlink():
                return False
            if parent == base:
                return True
    return False


def jobs(lib, p):
    from beets.library import Item

    mode = p["op"]
    if mode == "stats":
        return stats(lib)
    if mode == "formats":
        with lib.transaction() as tx:
            found = tx.query(
                "SELECT format, samplerate, COUNT(*) FROM items "
                "GROUP BY format,samplerate ORDER BY count(*) DESC,format,samplerate LIMIT 101"
            )
        return dict(rows=[dict(format=r[0],samplerate=r[1],tracks=r[2]) for r in found[:100]],
                    more=len(found)>100)
    if mode == "duplicates":
        # Report only, never choose or remove an edition on the basis of names alone.
        with lib.transaction() as tx:
            found = tx.query(
                "SELECT artist, album, disc, track, title, COUNT(*) FROM items "
                "WHERE title IS NOT NULL AND title<>'' AND artist IS NOT NULL AND artist<>'' "
                "GROUP BY artist,album,disc,track,title HAVING COUNT(*)>1 "
                "ORDER BY artist,album,disc,track,title LIMIT 51 OFFSET ?", (p["offset"],)
            )
        return dict(rows=[dict(artist=r[0],album=r[1],disc=r[2],track=r[3],title=r[4],count=r[5])
                          for r in found[:50]], more=len(found)>50)
    if mode == "measure":
        import stat

        roots = [Path(p["base"]), Path(p["mount"])]
        count = size = skipped = 0
        seen = set()
        for item in lib.items():
            path = Path(os.fsdecode(item.path))
            try:
                # Reject links and special files. No directory enumeration or content reads.
                if not beneath(path, roots):
                    raise OSError
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise OSError
            except OSError:
                skipped += 1
                continue
            count += 1
            inode = (info.st_dev, info.st_ino)
            if inode not in seen:
                size += info.st_size
                seen.add(inode)
        return dict(tracks=count, files=len(seen), size=size, skipped=skipped)
    if mode == "artist":
        # Beets-Flask artists.py aggregation. Bind parameters, do not interpret a name as a query.
        with lib.transaction() as tx:
            args = (p["name"], p["name"])
            count, albums, runtime, last = tx.query(
                "SELECT COUNT(*),COUNT(DISTINCT album_id),SUM(length),MAX(added) FROM items WHERE artist=? OR albumartist=?",
                args,
            )[0]
            grouped = tx.query(
                "SELECT album_id,album,year,COUNT(*),SUM(length) FROM items WHERE artist=? OR albumartist=? GROUP BY album_id,album,year ORDER BY year DESC,album,album_id LIMIT 51 OFFSET ?",
                (*args, p["offset"]),
            )
        return dict(
            artist=p["name"],
            tracks=count,
            albums=albums,
            length=round(runtime or 0),
            last=int(last or 0),
            more=len(grouped) > 50,
            rows=[
                dict(id=k, album=album, year=year, count=n, length=round(s or 0))
                for k, album, year, n, s in grouped[:50]
            ],
        )
    if mode == "inline_snapshot":
        # A numeric ID is the only input. No expression ever reaches the Beets process.
        with lib.transaction():
            obj = lib.get_album(p["key"]) if p["album"] else lib.get_item(p["key"])
            if obj is None:
                return {"missing": True}
            children = list(itertools.islice(obj.items(), 81)) if p["album"] else []
            if len(children) > 80:
                return {"overflow": True}
            return {"row": record(obj, True), "items": [record(child, True) for child in children]}
    if mode == "query":
        results = lib.albums(p["terms"]) if p["albums"] else lib.items(p["terms"])
        rows = [
            record(i, p.get("console")) for i in itertools.islice(results, p["offset"], p["offset"] + 51)
        ]
        return dict(rows=rows[:50], more=len(rows) > 50)
    if mode == "import":
        files = [Item.from_path(path) for path in p["paths"]]
        if not files:
            raise ValueError

        def exact(item):
            return tuple(
                str(field(item, key)).casefold()
                for key in ("album", "albumartist", "mb_albumid")
            )

        for x in files:
            if not field(x, "albumartist"):
                x.albumartist = x.artist
        if len(set(map(exact, files))) != 1:
            raise ValueError
        first = files[0]
        albums = [
            x for x in lib.albums(["album:=" + first.album]) if exact(x) == exact(first)
        ]
        resolution = p["duplicate"]
        replaced = [a.id for a in albums] if resolution in ("merge", "replace") else []
        skipped = []
        if albums and resolution == "skip":
            return dict(skipped=True)
        if albums and resolution in ("merge", "replace"):
            if not first.album or not first.albumartist:
                raise ValueError
            # As in ImportSession.resolve_duplicate, merge in memory before removing catalog entries.
            if resolution == "merge":
                old = [t for album in albums for t in album.items()]
                existing = {signature(x) for x in old}
                skipped = [
                    os.fsdecode(x.path) for x in files if signature(x) in existing
                ]
                files = [x for x in files if signature(x) not in existing]
                if not files:
                    return dict(skipped=True)
                files += old
        with lib.transaction():
            if resolution in ("merge", "replace"):
                for album in albums:
                    album.remove(delete=False, with_items=resolution == "replace")
            album = lib.add_album(files)
        return dict(
            album=album.id,
            tracks=[record(i) for i in album.items()],
            unused=skipped,
            replaced=replaced,
        )
    if mode == "group":
        groups = {}
        for album in lib.albums():
            key = (
                str(album.albumartist).casefold(),
                str(album.album).casefold(),
                field(album, "mb_albumid"),
            )
            if not all(key[:2]):
                continue
            groups.setdefault(key, []).append(album)
        result = []
        for albums in groups.values():
            if len(albums) < 2:
                continue
            ordered = sorted(
                albums, key=lambda a: (field(a, "added", 0), a.id), reverse=True
            )
            result.append(dict(album=record(ordered[0]), ids=[a.id for a in ordered]))
            if len(result) >= 100:
                break
        return dict(rows=result)
    if mode == "merge":
        ids = p["ids"]
        if not any(r["ids"] == ids for r in jobs(lib, {"op": "group"})["rows"]):
            raise ValueError
        albums = [lib.get_album(i) for i in ids]
        combined = {}
        for a in albums:
            for t in a.items():
                combined.setdefault(signature(t), t)
        if not combined:
            raise ValueError
        with lib.transaction():
            keep = {item.id for item in combined.values()}
            for album in albums:
                for item in album.items():
                    if item.id not in keep:
                        item.remove(delete=False, with_album=False)
                album.remove(delete=False, with_items=False)
            return dict(album=lib.add_album(list(combined.values())).id)
    if mode == "remove":
        with lib.transaction():
            album = lib.get_album(p["album"])
            keys = sorted(record(t)["filekey"] for t in album.items())
            if keys != sorted(p["keys"]):
                raise ValueError
            album.remove(delete=False)
        return dict(removed=True)
    if mode == "missing":
        base = Path(p["base"])
        result = []
        for t in lib.items():
            path = Path(os.fsdecode(t.path))
            if not beneath(path, [base]):
                continue
            try:
                path.lstat()
            except FileNotFoundError:
                result.append(record(t))
            if len(result) >= 100:
                break
        if p.get("commit"):
            if result != p["expected"]:
                raise ValueError
            with lib.transaction():
                for row in result:
                    lib.get_item(row["id"]).remove(delete=False)
        return dict(rows=result)
    raise ValueError


def main():
    plugin_dir = os.getenv("PYTHONPATH")
    if plugin_dir:
        sys.path.append(plugin_dir)
    import beets
    from beets.library import Library

    data = json.load(sys.stdin)
    if os.getenv("BA_BEETS_CONFIG"):
        beets.config.set_file(os.environ["BA_BEETS_CONFIG"], base_for_paths=True)
    # Never use a configuration file from a user-controlled library directory.
    if not plugin_dir:
        beets.config["plugins"] = []
    # -I drops PYTHONPATH. Re-add only the dedicated immutable package directory
    # passed by beets_runtime25.env(), never a path or code submitted by a browser.
    beets.config["pluginpath"] = [plugin_dir] if plugin_dir else []
    beets.config["library"] = data["file"]
    beets.config["directory"] = data["base"]
    if plugin_dir:
        import inspect
        import beets.plugins

        load = beets.plugins.load_plugins
        if inspect.signature(load).parameters:
            load(beets.config["plugins"].as_str_seq())
        else:
            load()
    if data["op"] == "plugins":
        providers = []
        if plugin_dir:
            for plugin in beets.plugins.find_plugins():
                providers.append(
                    dict(
                        name=str(plugin.name)[:120],
                        provider=str(getattr(plugin, "data_source", "") or "")[:120],
                    )
                )
        print(
            json.dumps(
                dict(
                    installed=providers,
                    version=beets.__version__,
                    enabled=bool(plugin_dir),
                )
            )
        )
        return
    library = Library(data["file"], directory=data["base"])
    response = jobs(library, data)
    response["version"] = beets.__version__
    print(json.dumps(response, ensure_ascii=True))


if __name__ == "__main__":
    main()
