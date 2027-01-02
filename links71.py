"""Stable identities for monitoring, case list and inbox. Never project raw message text."""
import re
from operations22 import digest

SERVICES = {
    'cardcal26.tasks': ('cardcal26', 'Aufgabenabgleich', 'Automatik nach einem Fehler angehalten.'),
    'rpodder27.sync': ('podcasts', 'rPodder', 'Abgleich mit PinePods prüfen.'),
    'livetv26.streams': ('livetv26', 'LiveTV-HD', 'Wiederholte Fehler beim Abruf von Streams.'),
    'livetv26.bind': ('livetv26', 'LiveTV-HD', 'Lokalen Anschluss prüfen.'),
}
PAGES = ('cardcal26', 'livetv26', 'podcasts', 'books', 'audiobooks', 'maintenance22',
         'ntfy35', 'series22', 'ai22', 'music22', 'deliveries')


def page(item):
    target = item.get("page71")
    if target in PAGES:
        return target
    return {"audiobook_review":"audiobooks", "ebook_review":"books", "podcast_review":"podcasts",
            "podcast_delivery":"deliveries", "catalog_attention":"series22"}.get(
                item.get("evidence",{}).get("code"), "maintenance22" if item.get("category")=="report" else "problems68")


def incident_rows(db, *, current=False, night=False, known=()):
    # Read the incident and its notification history in the same transaction.
    with db.transaction(False) as con:
        notices = {}
        for key, stamp, level in con.execute(
                "SELECT k,stamp,level FROM notices WHERE level IN ('critical','recovered') ORDER BY seq DESC LIMIT 3000"):
            log = notices.setdefault(key, [])
            if len(log)<6:
                log.append(dict(at=int(stamp), level=level))
        sql = "SELECT k,active,stamp FROM incidents ORDER BY active DESC,stamp DESC"
        for key, active, at in con.execute(sql):
            if key.startswith(("repair68.","found68.","repaired68.")):
                continue
            if active and night and key.startswith("plan40."):
                continue
            ident = digest(["monitor",key])
            typed = key in SERVICES or key.startswith(("dav26.", "series22.catalog."))
            if current and not typed and ident not in known:
                continue
            if not active and ident not in known:
                continue
            scope = next((k for k in ("snapraid","kopia","docker","ntfy") if key.startswith(k)),"server")
            if key.startswith("plan40.snapraid-guard"):
                scope="snapraid"
            if key.startswith("plan40.stacks-backup"):
                scope="kopia"
            target = next((p for prefix,p in (("music","music22"),("series","series22"),("ai22","ai22"),
                          ("maintenance","maintenance22"),("plan40","maintenance22"),("tracking","deliveries"))
                          if key.startswith(prefix)),"ntfy35")
            title, reason = "Dienstmeldung · "+scope, "Der Dienst meldet einen aktiven Vorfall."
            evidence = dict(check="incident",status="active" if active else "closed",kind=scope,at=int(at))
            extra = {}
            if key in SERVICES:
                target,title,reason = SERVICES[key]
                info = db.get("services71."+key, {}, con)
                if info.get("status") == "failed":
                    count = info.get("count")
                    if type(count) is int and 0 <= count <= 10**8:
                        evidence.update(count=count)
                        reason += " Betroffen · "+str(count)
                    from services71 import MESSAGES
                    if info.get("cause") in MESSAGES.get(key,{}):
                        evidence["cause"]=info["cause"]
                        reason=MESSAGES[key][info["cause"]] + " Betroffen · "+str(evidence.get("count","?"))
            elif key.startswith("dav26."):
                target, title = "cardcal26","Kalender und Kontakte"
                reason = "Offene Unterschiede prüfen." if key.endswith(".drift") else "DAV-Auftrag prüfen."
                ref = key.split(".")[1]
                if re.fullmatch("[0-9a-f]{20}", ref):
                    extra["dav71"]=ref
            elif key.startswith("series22.catalog."):
                title,reason="Buchkatalog","Katalogprüfung erfordert eine Entscheidung."
            yield key, dict(key=ident,task="maintenance."+scope,category="incident",title=title,
                            reason=reason if active else "Behebung bestätigt.",page71=target,
                            evidence=evidence, details={}, risk="read", cost="lokal", duration="Sekunden",
                            action="review", state="open" if active else "resolved", notices71=notices.get(key,[]),
                            proposal="Betroffenen Dienst öffnen und den letzten Auftrag prüfen.", **extra)


def inbox(item):
    return {key:item[key] for key in ("dav71","notices71","ref71") if key in item}
