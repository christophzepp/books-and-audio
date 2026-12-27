"""Server-rendered configuration forms. Uses the same policy and revision as the GUI.
Based on arr-mcp/src/web/routes.ts, stripped of standalone server state."""

from html import escape
from urllib.parse import parse_qsl


def form(handler):
    from admin_web import WebError

    lengths = handler.headers.get_all("Content-Length", [])
    if (
        handler.headers.get_content_type() != "application/x-www-form-urlencoded"
        or "Transfer-Encoding" in handler.headers
        or len(lengths) != 1
        or not lengths[0].isdigit()
        or not 1 <= int(lengths[0]) <= 160000
    ):
        raise WebError(400, "Formular prüfen.")
    data = handler.rfile.read(int(lengths[0]))
    fields = parse_qsl(data.decode(), keep_blank_values=True, strict_parsing=True, max_num_fields=12)
    if len(dict(fields)) != len(fields):
        raise WebError(400, "Feld mehrfach vorhanden.")
    return dict(fields)


def _table(title, columns, rows):
    head = "".join(f"<th scope='col'>{escape(label)}</th>" for label in columns)
    body = "".join(
        "<tr>"
        + "".join(f"<td>{escape(str(value if value is not None else '–')[:500])}</td>" for value in row)
        + "</tr>"
        for row in rows
    )
    if not body:
        return f"<p>{escape(title)} · Keine Einträge</p>"
    return f"<table><caption>{escape(title)}</caption><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _dashboard(ctx, revision):
    """arr-mcp src/web/routes.ts health=blocking, triggered only by a user POST."""
    import arr23

    data = arr23.handle(
        "read",
        {"revision": revision, "name": "get_stack_health", "args": {"detail": "standard", "limit": 50}},
        ctx,
    )
    state = data.get("value")
    if data.get("refused") or not isinstance(state, dict) or not isinstance(state.get("services"), list):
        raise ValueError("Keine aktuelle Antwort der Medienwerkzeuge.")

    def size(n):
        return f"{n / 1024**3:.1f} GiB" if type(n) in (float, int) else "–"

    def details(row):
        err = row.get("error") or {}
        return "Erreichbar" if row.get("ok") else (err.get("remedy") or err.get("kind") or "Nicht erreichbar")

    return "".join(
        (
            _table(
                "Verbindungen",
                ["Dienst", "Status"],
                ((s.get("service"), details(s)) for s in state["services"]),
            ),
            _table(
                "Speicher",
                ["Dienste", "Frei", "Gesamt"],
                (
                    (", ".join(d.get("services", [])), size(d.get("freeSpace")), size(d.get("totalSpace")))
                    for d in state.get("disks", {}).get("items", [])
                ),
            ),
            _table(
                "Probleme",
                ["Dienst", "Hinweis"],
                ((h.get("service"), h.get("message")) for h in state.get("failures", {}).get("items", [])),
            ),
            _table(
                "Bibliotheksprüfungen",
                ["Dienst", "Letzter Abschluss", "Läuft"],
                (
                    (s.get("service"), s.get("lastCompleted"), "Ja" if s.get("running") else "–")
                    for s in state.get("scans", [])
                ),
            ),
        )
    )


def _panel(ctx, data):
    import arr23

    action = data["action"]
    rev = int(data["revision"])
    if action == "health":
        return _dashboard(ctx, rev)
    if action in ("logs", "audit"):
        query = {"level": "warn" if data.get("issues") == "on" else "trace", "limit": 50}
        if data.get("service"):
            query["app"] = data["service"]
        events = arr23.handle(action, dict(query=query), ctx)["records"]
        return _table(
            "Letzte 50 Ereignisse" if action == "logs" else "Letzte 50 Schreibvorgänge",
            ["Zeit", "Dienst", "Werkzeug", "Status"],
            (
                (
                    event.get("at"),
                    event.get("service", event.get("app")),
                    event.get("tool", event.get("fields", {}).get("tool")),
                    event.get("status", event.get("message")),
                )
                for event in events
            ),
        )
    if action in ("remove", "toggle"):
        if data.get("agree") != "on":
            raise ValueError("Änderung bitte ausdrücklich bestätigen.")
        if action == "remove":
            arr23.handle("remove", dict(id=data.get("service"), revision=rev), ctx)
            return "<p>Profil entfernt. Dateien und Dienst bleiben erhalten.</p>"
        arr23.handle("toggle", dict(enabled=data.get("enabled") == "yes", revision=rev), ctx)
        return "<p>Status der Medienwerkzeuge gespeichert.</p>"
    raise ValueError("Unbekannte Aktion.")


def _panels(cfg, csrf, result):
    import arr23

    enabled = cfg["enabled"]
    profiles = [name for name, _ in arr23._instances(cfg["services"])]
    options = "".join(f'<option value="{escape(s)}">{escape(s)}</option>' for s in profiles)
    start = f'<form method="post" action="/media"><input name="csrf" type="hidden" value="{escape(csrf)}"><input type="hidden" name="revision" value="{cfg["revision"]}">'
    current = "aktiv" if enabled else "aus"
    health = (
        '<button name="action" value="health">Verbindungen und Speicher prüfen</button>' if enabled else ""
    )
    remove = (
        (
            f'{start}<label>Profil<select name="service">{options}</select></label>'
            '<label><input name="agree" type="checkbox" required>Nur dieses Medienprofil entfernen</label>'
            '<button name="action" value="remove">Profil entfernen</button></form>'
        )
        if profiles
        else ""
    )
    return f"""
      <section><h2>Medienwerkzeuge · {current}</h2>
      <p>Die Verbindungskontrolle beachtet das Medienfenster. Das Protokoll liegt lokal.</p>
      {start}{health}
      <label>Protokoll filtern<select name="service"><option value="">Alle Dienste</option>{options}</select></label>
      <label><input name="issues" type="checkbox">Ab Warnstufe</label>
      <button name="action" value="logs">Ereignisse</button>
      <button name="action" value="audit">Schreibvorgänge</button></form>
      {result}
      <details><summary>Profile entfernen oder Werkzeuge umschalten</summary>
      {remove}
      {start}<input name="enabled" type="hidden" value="{"no" if enabled else "yes"}">
      <label><input name="agree" type="checkbox" required>Änderung für alle Medienprofile bestätigen</label>
      <button name="action" value="toggle">Medienwerkzeuge {"ausschalten" if enabled else "einschalten"}</button>
      </form></details>
      {start}<button name="action" value="logout">Abmelden</button></form></section>"""


def render(handler, session, cookies):
    import arr23
    from admin_web import COOKIE, CSRF_COOKIE, CSRF_SECONDS, WebError
    from runtime22 import context

    auth = handler.server.auth
    ops = handler.server.operations
    message = ""
    content = None
    proof = ""
    output = ""
    panel = result_panel = ""
    deliver = []
    if handler.command == "POST":
        handler.origin(handler.host())
        data = form(handler)
        auth.check_csrf(session, cookies.get(CSRF_COOKIE), data.pop("csrf", None))
        if data.get("action") == "login":
            if handler.policy25["only"] or session:
                raise WebError(403, "Anmeldeweg prüfen.")
            data.pop("action")
            try:
                token, csrf = auth.login(data, handler.addr25, cookies.get(CSRF_COOKIE))
            except WebError as err:
                if err.code == 401:
                    print(f"WEBUI LOGIN FAILED ip={handler.addr25}", flush=True)
                raise
            session = auth.session(token)
            deliver = [
                handler.set_cookie(COOKIE, token, http_only=True, max_age=auth.seconds25),
                handler.set_cookie(CSRF_COOKIE, csrf, max_age=auth.seconds25),
            ]
        elif data.get("action") in ("logs", "audit", "health", "toggle", "remove", "logout"):
            handler.require_session(session)
            if data["action"] == "logout":
                auth.logout(cookies.get(COOKIE))
                deliver.append(handler.set_cookie(COOKIE, "", http_only=True, clear=True))
                session = None
                message = "Abgemeldet."
            else:
                try:
                    result_panel = _panel(context(ops), data)
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    message = (
                        str(exc)
                        if isinstance(exc, ValueError) and str(exc)
                        else "Dienst oder Auswahl prüfen."
                    )
        else:
            handler.require_session(session)
            action = data.get("action")
            source = data.get("yaml", "").replace("\r\n", "\n")
            if action not in ("applyYaml", "validateYaml"):
                raise WebError(400, "Unbekannte Aktion.")
            try:
                result = arr23.handle(
                    action,
                    {
                        "revision": int(data["revision"]),
                        "yaml": source,
                        "proof": data.get("proof"),
                        "agree": data.get("agree") == "on",
                    },
                    context(ops),
                )
                if action == "validateYaml":
                    proof = result["proof"]
                    content = source
                    output = "<h2>Vorschau</h2><pre>" + escape(result["summary"]) + "</pre>"
                else:
                    message = "Änderungen gespeichert."
            except (ValueError, TypeError, KeyError) as err:
                if action == "validateYaml":
                    content = source
                message = str(err) if isinstance(err, ValueError) else "Eingaben prüfen."
    if session:
        cfg = ops.get(arr23.CONFIG, arr23.DEFAULT.copy())
        csrf = session["csrf"]
        panel = _panels(cfg, csrf, result_panel)
        import arr_config24

        if content is None:
            content = arr_config24.view(context(ops), cfg)
        controls = f"""<h1>Medienprofile und Archiv</h1>
          <p>Trage Schlüsselverweise statt Passwörtern ein. Prüfe jede Änderung in der Vorschau.</p>
          <input type="hidden" name="revision" value="{cfg["revision"]}">
          <textarea aria-label="Konfiguration" rows="22" cols="72" name="yaml">{escape(content)}</textarea>
          <button name="action" value="validateYaml">Vorschau anzeigen</button>{output}"""
        if proof:
            controls += f"""<input type="hidden" name="proof" value="{escape(proof)}">
              <label><input type="checkbox" name="agree">Ziele und Rechte geprüft</label>
              <button name="action" value="applyYaml">Änderungen übernehmen</button>"""
    else:
        if handler.policy25["only"]:
            raise WebError(403, "Bitte zuerst über den Identitätsdienst anmelden.")
        csrf = auth.nonce()
        deliver.append(handler.set_cookie(CSRF_COOKIE, csrf, max_age=CSRF_SECONDS))
        controls = """<h1>Bei Books &amp; Audio anmelden</h1>
        <label>Benutzername<input name="username" required autocomplete="username"></label>
        <label>Passwort<input type="password" name="password" required autocomplete="current-password"></label>
        <label>Zweiter Faktor (falls eingerichtet)<input name="code" autocomplete="one-time-code"></label>
        <button name="action" value="login">Anmelden</button>"""
    page = f"""<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Medienprofile · Books &amp; Audio</title><link rel="stylesheet" href="/style.css"><body>
    <main class="panel"><a href="/">Books &amp; Audio</a><p role="status">{escape(message)}</p>
    <form method="post" action="/media"><input name="csrf" type="hidden" value="{escape(csrf)}">{controls}</form>{panel}
    </main></body></html>"""
    return handler.respond(200, page.encode(), content_type="text/html; charset=utf-8", cookies=deliver)
