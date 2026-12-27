"""Local service inventory. Port and alias table adapted from arr-mcp/src/discovery/catalog.ts."""

import ipaddress
import re
from urllib.parse import urlsplit

CATALOG = {
    "radarr": ("radarr", 7878),
    "sonarr": ("sonarr", 8989),
    "lidarr": ("lidarr", 8686),
    "whisparr": ("whisparr", 6969),
    "prowlarr": ("prowlarr", 9696),
    "bazarr": ("bazarr", 6767),
    "jellyfin": ("jellyfin", 8096),
    "embyserver": ("emby", 8096),
    "emby": ("emby", 8096),
    "plex": ("plex", 32400),
    "seerr": ("seerr", 5055),
    "jellyseerr": ("seerr", 5055),
    "overseerr": ("seerr", 5055),
    "sabnzbd": ("sabnzbd", 8080),
    "nzbget": ("nzbget", 6789),
    "transmission": ("transmission", 9091),
    "qbittorrent": ("qbittorrent", 8080),
    "deluge": ("deluge", 8112),
    "profilarr": ("profilarr", 6868),
    "cleanuparr": ("cleanuparr", 11011),
    "reclaimerr": ("reclaimerr", 8000),
    "maintainerr": ("maintainerr", 6246),
    "suggestarr": ("suggestarr", 5000),
    "tracearr": ("tracearr", 3000),
    "dispatcharr": ("dispatcharr", 9191),
    "shelfmark": ("shelfmark", 8084),
    "grimmory": ("grimmory", 6060),
}

NETWORKS = tuple(
    ipaddress.ip_network(v) for v in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def detect(ctx, data):
    import arr23

    network = data.get("network", "")
    if network:
        network = ipaddress.ip_network(network)
        if not any(n.version == network.version and network.subnet_of(n) for n in NETWORKS):
            raise ValueError("Nur lokale Netzbereiche sind zulässig.")
    records = data.get("records", [])
    if not isinstance(records, list) or len(records) > 300:
        raise ValueError("Höchstens 300 Dienste einlesen.")
    choices = set()

    def add(alias, address, origin):
        if not isinstance(alias, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", alias):
            return
        name = alias.lower()
        options = [CATALOG[t] for t in re.split("[-._]", name) if t in CATALOG]
        if len(options) != 1:
            return
        kind, default = options[0]
        if kind not in arr23.SURFACE["services"]:
            return
        if not address:
            if network:
                return
            address = f"http://{name}:{default}"
        else:
            url = urlsplit(address)
            if (
                len(address) > 300
                or not re.fullmatch(r"https?://[A-Za-z0-9.:_\[\]-]+/?", address)
                or not url.hostname
                or url.port == 0
            ):
                raise ValueError("Nur reine Dienstadressen ohne Pfad und Zugangsdaten einlesen.")
            if network:
                try:
                    ip = ipaddress.ip_address(url.hostname)
                except ValueError:
                    return
                if ip not in network:
                    return
        choices.add((kind, address.rstrip("/"), origin))

    for row in records:
        if not isinstance(row, list) or len(row) != 2 or not all(isinstance(v, str) for v in row):
            raise ValueError("Inventar prüfen.")
        add(*row, "Inventar")
    if not network and ctx.get("host"):
        try:
            status = ctx["host"]({"op": "status"})
        except (ValueError, OSError, RuntimeError):
            status = {}
        for service in (status or {}).get("containers", [])[:300]:
            add(service.split("/")[-1], "", "Container")
    return {"candidates": [dict(kind=k, url=u, origin=s) for k, u, s in sorted(choices)]}
