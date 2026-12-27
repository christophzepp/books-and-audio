"""Editable projection of arr-mcp service configuration without inline credentials."""

import copy
import yaml
import arr_archive24
from operations22 import digest

FIELDS = {
    "kind",
    "name",
    "url",
    "timeout_ms",
    "username",
    "allow_other_users",
    "allow_metadata_repair",
    "default_user",
    "source24",
    "level",
}


class Strict(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("Keine Verweise oder Anker in der Konfiguration verwenden.")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("Schlüssel und Werte erwartet.")
        result = {}
        for k, v in node.value:
            if k.tag != "tag:yaml.org,2002:str" or k.value in result:
                raise ValueError("Doppelter oder ungültiger Schlüssel in Zeile " + str(k.start_mark.line + 1))
            result[k.value] = self.construct_object(v, deep=deep)
        return result


def view(ctx, cfg):
    import arr23

    data = {
        "primary": cfg["primary"],
        "profiles": [],
        "prefs": {k: cfg.get("prefs", {}).get(k, v) for k, v in arr_archive24.OPTIONS.items()},
    }
    for ident, row in arr23._instances(cfg["services"]):
        if ident in cfg.get("links", {}):
            continue
        rights = row.get("permissions", {})
        data["profiles"].append(
            dict(
                kind=ident.split("/")[0],
                **{k: v for k, v in row.items() if k in FIELDS},
                level="destructive"
                if rights.get("destructive")
                else "write"
                if rights.get("safe_write")
                else "read",
                source24=cfg.get("sources24", {}).get(ident, {}).get("source", ""),
            )
        )
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def edit(ctx, cfg, p):
    import arr23

    text = p.get("yaml")
    if not isinstance(text, str) or len(text.encode()) > 48000:
        raise ValueError("Maximal 48 KB YAML eingeben.")
    try:
        if sum(1 for _ in yaml.scan(text, Loader=Strict)) > 5000:
            raise ValueError("Konfiguration zu umfangreich.")
        data = yaml.load(text, Loader=Strict)
    except (yaml.YAMLError, RecursionError, OverflowError, TypeError) as err:
        mark = getattr(err, "problem_mark", None)
        raise ValueError("YAML prüfen" + (" in Zeile " + str(mark.line + 1) if mark else "") + ".") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"profiles", "prefs", "primary"}
        or not isinstance(data["profiles"], list)
        or not isinstance(data["primary"], str)
        or not isinstance(data["prefs"], dict)
        or set(data["prefs"]) != set(arr_archive24.OPTIONS)
        or any(type(data["prefs"][k]) is not type(v) for k, v in arr_archive24.OPTIONS.items())
    ):
        raise ValueError("Profile, Hauptserver und Einstellungen müssen der Vorlage entsprechen.")
    result = copy.deepcopy(cfg)
    arr23._change(result, "prefs", data["prefs"])
    seen = set()
    ids = set(dict(arr23._instances(cfg["services"]))) - set(cfg.get("links", {}))
    for item in data["profiles"]:
        if (
            not isinstance(item, dict)
            or not set(item) <= FIELDS
            or not {"kind", "url", "level"} <= set(item)
            or any(
                type(v) is not (bool if k.startswith("allow_") else int if k == "timeout_ms" else str)
                for k, v in item.items()
            )
            or item["kind"] not in arr23.SURFACE["services"]
        ):
            raise ValueError("Ungültiges Profil. Zugangsdaten ausschließlich im Profilformular hinterlegen.")
        key = item["kind"] + ("/" + item["name"].strip() if item.get("name", "").strip() else "")
        if key in seen:
            raise ValueError("Doppeltes Profil.")
        seen.add(key)
        arr23._change(result, "save", dict(item, grant=True))
    if ids - seen:
        raise ValueError("Vorhandene Profile nur einzeln in der Ansicht Dienste und Rechte entfernen.")
    if data["primary"] and data["primary"] not in set(result["services"]) & {"jellyfin", "emby", "plex"}:
        raise ValueError("Hauptserver prüfen.")
    result["primary"] = data["primary"]
    return result


def validate(ctx, cfg, p, apply=False):
    import arr23

    result = edit(ctx, cfg, p)
    arr23._run(
        ctx, action="validate", services=arr23._resolve(ctx, result)["services"], primary=result["primary"]
    )
    proof = digest([cfg["revision"], p["yaml"], result.get("sources24", {})])
    if not apply:
        return {"proof": proof, "summary": view(ctx, result)}
    if p.get("proof") != proof or p.get("agree") is not True:
        raise ValueError("Vorschau und Rechte bestätigen.")
    return result
