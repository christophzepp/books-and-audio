"""Scoped implementation of arr-mcp/src/tools/write.ts and core/confirm.ts.

A reviewed action is pinned to one account, argument set, effect, service, and
two configuration versions. This application already keeps an encrypted,
durable journal, so the confirm token is a random single-use reference.
"""
import hmac
import json
import secrets
import time

import ai22
import arr23
import mcp_actions24 as actions
from operations22 import digest

GRANTS = "mcp31.grants"
PREFIX = "mcp31.ticket."


def oauth_account(cfg, claims=None):
    provider = cfg["oauth"]
    until = provider.get("expires", 0)
    active = until and until > time.time()
    proof = (claims is None or claims.get("write") is True) and active
    delete = bool(proof and provider.get("deletion") and
                  (claims is None or claims.get("destructive") is True))
    return dict(name=provider["name"], allowed=provider["allowed"], oauth31=True,
                expires=claims["expires"] if claims is not None else until,
                epoch=cfg["revision"], digest=digest(["oauth", provider, cfg["revision"]]),
                actions=[k for k in provider.get("actions", []) if proof and
                         (k not in actions.DELETIONS or delete)], deletion=delete)


def _account(ctx, name):
    with ai22.database(ctx) as db:
        cfg = ai22.load(db, "mcp", {})
    if cfg.get("external"):
        if cfg.get("oauth", {}).get("name") == name:
            return oauth_account(cfg)
        return next((a for a in cfg.get("accounts", []) if a["name"] == name), None)


def public(ctx, epoch):
    ops = ctx.get("ops")
    if ops is None:
        return []
    rev = ops.get(arr23.CONFIG, arr23.DEFAULT)["revision"]
    return [{k: g[k] for k in ("account", "name", "target", "service", "until", "left", "id")}
            for g in ops.get(GRANTS, []) if g["until"] > time.time() and
            g["revision"] == rev and g["epoch"] == epoch]


def authorize(ctx, data):
    ops = ctx["ops"]
    with arr23.GUARD:
        actor = _account(ctx, data["account"])
        now = int(time.time())
        tool, uses, minutes = data["name"], data["uses"], data["minutes"]
        if (not actor or not actions.eligible(actor, tool) or not actor.get("expires") or
                type(uses) is not int or not 1 <= uses <= 10 or
                type(minutes) is not int or not 1 <= minutes <= 1440 or
                data.get("agree") is not True):
            raise ai22.AIError("field")
        with ops.transaction() as con:
            pending = ops.get(arr23.PENDING, {}, con)
            if (not pending or pending["expires"] <= time.time() or
                    ops.get(arr23.CONFIG, {}, con).get("revision") != pending["revision"] or
                    data["target"] != pending["display"] or
                    any(digest(data.get(k)) != digest(pending[k]) for k in ("name","revision","args","ticket"))):
                raise ai22.AIError("stale")
            plan = pending["plan"]
            if plan["tier"] == "destructive" or tool in actions.DELETIONS:
                if (tool not in actions.DELETIONS or uses != 1 or
                        data.get("confirm_delete") != "LÖSCHEN" or not actor.get("deletion")):
                    raise ai22.AIError("field")
            # No credentials are delegated. The caller must supply exactly the
            # arguments the operator saw, including every optional setting.
            grant = dict(id=secrets.token_hex(16), name=tool, account=actor["name"],
                         revision=pending["revision"], epoch=actor["epoch"], owner=actor["digest"],
                         arguments=digest(pending["args"]), effect=digest(plan),
                         service=plan["service"], target=pending["display"], left=uses,
                         until=min(actor["expires"], now + 60 * minutes))
            current = []
            for item in ops.get(GRANTS, [], con):
                if (item["until"] <= now or item["epoch"] != actor["epoch"] or
                        item["revision"] != pending["revision"] or
                        (item["owner"],item["name"],item["arguments"]) ==
                        (grant["owner"],tool,grant["arguments"])):
                    continue
                current.append(item)
            # Retire expired and previously consumed tickets. Keep the durable
            # audit records but bound scratch storage to the 64 active grants.
            keep = {PREFIX + item["id"] for item in current}
            for (key,) in con.execute("SELECT k FROM kv WHERE k LIKE ?",(PREFIX + "%",)).fetchall():
                if key not in keep:
                    con.execute("DELETE FROM kv WHERE k=?", (key,))
            if len(current) >= 64:
                raise ValueError("Höchstens 64 aktive Freigaben.")
            ops.put(GRANTS, current + [grant], con)
            ops.put(arr23.PENDING, {}, con)
            arr23._journal(ops, con, tool, "Extern freigegeben", actor=actor["name"], target=grant["target"])
            return dict(ok=True, id=grant["id"], expires=grant["until"])


def revoke(ctx, data):
    ops = ctx["ops"]
    with arr23.GUARD, ops.transaction() as con:
        items = ops.get(GRANTS, [], con)
        kept = [g for g in items if g["id"] != data["id"]]
        if len(kept) == len(items):
            raise ai22.AIError("stale")
        ops.put(GRANTS, kept, con)
        con.execute("DELETE FROM kv WHERE k=?", (PREFIX + data["id"],))
        ops.log(con, "mcp31", data["id"], "revoke", "done")
    return {"ok": True}


def available(ctx, actor):
    if not ctx.get("ops") or not actor.get("actions") or not actions.live(actor):
        return []
    fresh = _account(ctx, actor["name"])
    if (not fresh or fresh["digest"] != actor.get("digest") or
            fresh["epoch"] != actor.get("epoch") or not actions.live(fresh)):
        return []
    cfg = ctx["ops"].get(arr23.CONFIG, arr23.DEFAULT)
    if not cfg["enabled"]:
        return []
    return [g for g in ctx["ops"].get(GRANTS, []) if
            g["owner"] == fresh["digest"] and g["epoch"] == fresh["epoch"] and
            g["revision"] == cfg["revision"] and g["left"] > 0 and g["until"] > time.time()
            and actions.eligible(fresh,g["name"]) and actions.eligible(actor,g["name"])]


def tools(ctx, actor):
    grants = available(ctx, actor)
    if not grants:
        return []
    result = []
    for spec in ctx["ops"].get(arr23.CONFIG, arr23.DEFAULT)["catalog"].get("tools", []):
        name = spec["name"]
        if not any(g["name"] == name for g in grants):
            continue
        schema = spec["inputSchema"]
        fields = dict(schema.get("properties", {}), confirm={"type":"string"}, dry_run={"type":"boolean"})
        result.append(dict(name=name, inputSchema=dict(schema,properties=fields),
                           description="Nur geprüfte Eingaben. Vorschau ohne confirm. Für die Ausführung confirm_token als confirm wiederholen.",
                           annotations=dict(readOnlyHint=False, destructiveHint=name in actions.DELETIONS,
                                            idempotentHint=False)))
    return result


def perform(ctx, actor, name, args):
    ops, args = ctx["ops"], dict(args)
    dry = args.pop("dry_run", False)
    confirm = args.pop("confirm", None)
    if type(dry) is not bool or confirm is not None and (not isinstance(confirm, str) or not confirm or dry):
        raise ai22.AIError("field")
    with arr23.GUARD:
        grant = next((g for g in available(ctx,actor)
                      if g["name"] == name and g["arguments"] == digest(args)), None)
        if not grant:
            raise ai22.AIError("stale")
        key = PREFIX + grant["id"]
        bound = dict(ctx, media_actor="MCP · "+actor["name"], mcp_pending31=key)
        data = dict(revision=grant["revision"], name=name, args=args)
        if confirm is None:
            result = arr23.handle("preview", data, bound)
            pending = ops.get(key, {})
            if (not result.get("ticket") or result["ticket"] != pending.get("ticket") or
                    grant["effect"] != digest(pending["plan"]) or grant not in available(ctx, actor)):
                ops.put(key,{})
                raise ai22.AIError("stale")
            answer = dict(applied=False, target=grant["target"], service=grant["service"],
                          expires=min(result["expires"],grant["until"]))
            if dry:
                ops.put(key,{})
            else:
                answer["confirm_token"] = result["ticket"]
            return answer
        with ops.transaction() as con:
            pending = ops.get(key, {}, con)
            if (not pending or not hmac.compare_digest(pending["ticket"], confirm) or
                    pending["expires"] <= time.time() or pending["revision"] != grant["revision"] or
                    pending["name"] != name or digest(pending["args"]) != grant["arguments"] or
                    digest(pending["plan"]) != grant["effect"]):
                raise ai22.AIError("stale")
            items = ops.get(GRANTS, [], con)
            if grant not in items:
                raise ai22.AIError("stale")
            items.remove(grant)
            if grant["left"] > 1:
                items.append(dict(grant, left=grant["left"]-1))
            ops.put(GRANTS, items, con)
            # Exchange the presented ticket for a private one before sending.
            # A crash or retry cannot revive a consumed confirmation.
            ticket = secrets.token_urlsafe(24)
            ops.put(key, dict(pending,ticket=ticket), con)
        data.update(agree=True, target=grant["target"], ticket=ticket)
        result = arr23.handle("apply", data, bound)
        return dict(applied=result["value"]["applied"], service=grant["service"], tool=name)


def respond(ctx, actor, name, args):
    try:
        answer = perform(ctx,actor,name,args)
        result = dict(content=[dict(type="text",text=json.dumps(answer,ensure_ascii=False))],
                      structuredContent=answer,isError=False)
    except Exception:
        result = dict(content=[dict(type="text",text="Ziel, Freigabe und Ausführungsprotokoll prüfen.")],
                      isError=True)
    import mcp22
    with ai22.database(ctx) as db:
        mcp22._record(db,actor["name"],name, "abgelehnt oder offen" if result["isError"] else
                      "ausgeführt" if result["structuredContent"]["applied"] else "Vorschau")
    return result
