"""One-shot execution of previously reviewed arr-mcp actions for a single external account."""

import hmac
import secrets
import time
import ai22
import arr23
from operations22 import digest

KEY = "arr24.delegation"
TOOL = "books.execute_once"
DELETIONS = frozenset(
    {
        "delete_media",
        "delete_episode_files",
        "delete_request",
        "delete_indexer",
        "remove_queue_item",
        "remove_blocklist_item",
        "blocklist_media",
        "fix_profile",
        "fix_metadata",
        "update_media",
    }
)


def live(account):
    return not account.get("expires") or account["expires"] > time.time()


def privileges(p):
    days = p.get("days", 0)
    if type(days) != int or not 0 <= days <= 3650:
        raise ai22.AIError("field")
    writes = p.get("actions", [])
    if not isinstance(writes, list) or not all(isinstance(t, str) and t in arr23.MUTATIONS for t in writes):
        raise ai22.AIError("tool")
    if writes and (p.get("allow_once") is not True or not days):
        raise ai22.AIError("field")
    delete = p.get("deletion") is True
    if delete and (not set(writes) & DELETIONS or p.get("confirm_delete") != "LÖSCHEN"):
        raise ai22.AIError("field")
    if set(writes) & DELETIONS and not delete:
        raise ai22.AIError("field")
    now = int(time.time())
    return dict(
        actions=sorted(set(writes)), deletion=delete, created=now, expires=now + days * 86400 if days else 0
    )


def eligible(account, tool):
    return (
        live(account)
        and tool in account.get("actions", [])
        and (tool not in DELETIONS or account.get("deletion") is True)
    )


def current(ctx, name, stamp=None):
    with ai22.database(ctx) as conn:
        cfg = ai22.load(conn, "mcp", {})
    if cfg.get("external"):
        return next(
            (
                a
                for a in cfg["accounts"]
                if a["name"] == name and live(a) and (not stamp or hmac.compare_digest(a["digest"], stamp))
            ),
            None,
        )


def delegate(ctx, data):
    # The GUI validates the exact same ticket, target and inputs as a direct execution.
    ops = ctx["ops"]
    account = current(ctx, data.get("account"))
    with arr23.GUARD, ops.transaction() as con:
        pending = ops.get(arr23.PENDING, {}, con)
        if (
            not account
            or not pending
            or pending.get("expires", 0) <= time.time()
            or pending.get("revision") != ops.get(arr23.CONFIG, {}, con).get("revision")
            or not eligible(account, pending.get("name"))
            or data.get("agree") is not True
            or (pending.get("plan", {}).get("tier") == "destructive" and pending["name"] not in DELETIONS)
            or any(data.get(k) != pending.get(k) for k in ("ticket", "name", "args", "revision"))
            or data.get("target") != pending.get("display")
            or (pending["name"] in DELETIONS and data.get("confirm_delete") != "LÖSCHEN")
        ):
            raise ValueError("Keine passende Einzelfreigabe. Vorschau, Ziel und Kontorechte prüfen.")
        grant = dict(
            id=secrets.token_hex(16),
            account=account["digest"],
            name=account["name"],
            tool=pending["name"],
            target=pending["display"],
            expires=pending["expires"],
            epoch=account.get("epoch"),
            plan=digest(pending),
        )
        ops.put(KEY, grant, con)
        arr23._journal(
            ops, con, pending["name"], "Einmalig delegiert", actor=account["name"], target=grant["target"]
        )
    return {"ok": True, "expires": grant["expires"]}


def revoke(ctx):
    with arr23.GUARD, ctx["ops"].transaction() as con:
        ctx["ops"].put(KEY, {}, con)
    return {"ok": True}


def granted(ctx, account):
    if not account.get("actions") or not account.get("digest") or not ctx.get("ops"):
        return None
    ops = ctx["ops"]
    with ops.transaction(False) as con:
        item = ops.get(KEY, {}, con)
        if (
            item
            and item["account"] == account["digest"]
            and item["expires"] > time.time()
            and item.get("epoch") == account.get("epoch")
            and eligible(account, item["tool"])
            and item["plan"] == digest(ops.get(arr23.PENDING, {}, con))
        ):
            return item


def describe(grant):
    return dict(
        name=TOOL,
        description="Einmalig freigegeben: " + grant["tool"] + " für " + ai22._clean(str(grant["target"])),
        inputSchema={
            "type": "object",
            "additionalProperties": False,
            "required": ["approval"],
            "properties": {"approval": {"type": "string", "enum": [grant["id"]]}},
        },
        annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False},
    )


def execute(ctx, account, args):
    ops = ctx["ops"]
    with arr23.GUARD:
        entry = current(ctx, account["name"], account["digest"])
        grant = granted(ctx, entry) if entry else None
        if not grant or args != {"approval": grant["id"]}:
            raise ai22.AIError("stale")
        with ops.transaction() as con:
            pending = ops.get(arr23.PENDING, {}, con)
            if grant != ops.get(KEY, {}, con) or grant["plan"] != digest(pending):
                raise ai22.AIError("stale")
            # Consume before submitting. An interrupted write can never be retried by a client.
            ops.put(KEY, {}, con)
        data = {k: pending[k] for k in ("revision", "ticket", "name", "args")}
        data.update(agree=True, target=grant["target"])
        answer = arr23.handle("apply", data, dict(ctx, media_actor="MCP · " + account["name"]))
        return {"applied": answer["value"]["applied"], "tool": grant["tool"]}
