"""Opt-in MCP over stateless Streamable HTTP. No shell, general URL fetch or write tools."""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from ai22 import AIError, _clean, _json, database, load, save

PROTOCOLS = ('2025-11-25', '2025-06-18', '2025-03-26')
DEFAULT = dict(internal=False, external=False, allowed=[], accounts=[], revision=0)
PORT = 8791
_server = None
_guard = threading.Lock()
_ROUTES = {
    'status': ('system/status', 'Dienststatus und Version'),
    'calendar': ('calendar', 'Kalender'),
    'history': ('history', 'Verlauf'),
    'profiles': ('qualityprofile', 'Qualitätsprofile'),
    'indexers': ('indexer', 'Indexer ohne Zugangsdaten'),
    'queue': ('queue', 'Warteschlange'),
    'diagnostics': ('health', 'Zustand und Fehler'),
    'requests': ('wanted/missing', 'Fehlende Titel'),
    'tags': ('tag', 'Kennzeichnungen'),
}
_ALLOWED_FIELDS = {'id', 'appName', 'name', 'title', 'albumTitle', 'artistName', 'authorName',
                   'version', 'date', 'releaseDate', 'year', 'eventType', 'status', 'monitored',
                   'qualityProfileId', 'albumId', 'artistId', 'bookId', 'authorId', 'label',
                   'enableRss', 'enableAutomaticSearch', 'enableInteractiveSearch', 'type', 'message'}


def _safe(data, depth=0):
    if depth > 4:
        return None
    if isinstance(data, dict):
        return {k: _safe(v, depth+1) for k, v in list(data.items())[:100]
                if re.fullmatch(r'[\w.-]{1,60}', str(k)) and not re.search(
                    r'(?i)secret|token|key|auth|password|passwort|cookie|path|url|credential|(?:^|_)env|config', str(k))}
    if isinstance(data, list):
        return [_safe(v, depth+1) for v in data[:100]]
    if isinstance(data, str):
        return _clean(data)
    if type(data) in (float, int, bool):
        return data


def _arr(ctx, service, route, expected_scope):
    import music_lidarr
    if not ctx.get('media_allowed',lambda:False)():
        raise AIError('busy')
    if service == 'lidarr':
        import music22
        with music22.database(ctx, write=False) as db:
            cfg = db.config
        if _scope(cfg.get('url'), cfg.get('secret')) != expected_scope:
            raise AIError('stale')
        data = music_lidarr.Lidarr(cfg, ctx).get(route)
    else:
        prefix = 'SERIES_' + service.upper()
        url = music_lidarr.origin(os.environ[prefix + '_ORIGIN'])
        key_path = Path(os.environ[prefix + '_KEY_FILE'])
        if _scope(url, str(key_path), key_path.stat().st_mtime_ns) != expected_scope:
            raise AIError('stale')
        key = key_path.read_text().strip()
        data = music_lidarr.request(url + '/api/v1/' + route, {}, {'X-Api-Key': key})
    if isinstance(data, dict) and 'records' in data:
        data = data['records']
    rows = data if isinstance(data, list) else [data]
    return {'service': service, 'count': len(rows), 'tracks': [
        {k: v for k, v in row.items() if k in _ALLOWED_FIELDS and type(v) in (str, bool, int)}
        for row in rows[:100] if isinstance(row, dict)]}


def _care_tools(ctx):
    """Include the approved account scope in each tool ID so changed targets need new grants."""
    try:
        import music_care
        scopes = music_care.profile_scopes(ctx)
    except (ImportError, AttributeError, OSError, ValueError, KeyError):
        return {}
    result = {}
    for service, stamp in scopes.items():
        if not stamp or service not in music_care.MCP_ACTIONS:
            continue
        scope = hashlib.sha256(str(stamp).encode()).hexdigest()[:16]
        for action, label in music_care.MCP_ACTIONS[service].items():
            def read(s=service, a=action, approved=stamp):
                if music_care.profile_scopes(ctx).get(s) != approved:
                    raise AIError('stale')
                data = music_care.read_profile(ctx,s,a)
                if music_care.profile_scopes(ctx).get(s) != approved:
                    raise AIError('stale')
                return data
            result[f'care.{service}.{action}.{scope}'] = (service + ' · ' + label, read)
        if service in ('sonarr','radarr','readarr','seerr','lidarr'):
            for action in ('search','scan','monitor','tags'):
                result[f'care.{service}.suggest_{action}.{scope}'] = (
                    f'{service} · {action} zur Prüfung vormerken', None)
    return result


def _scope(url, identity, *extra):
    if not url or not identity:
        return None
    return hashlib.sha256(_json([url, identity, *extra]).encode()).hexdigest()[:16]


def _server_scope(ctx,service):
    try:
        if service=='lidarr':
            import music22
            if (Path(ctx['root'])/'music.sqlite').is_file():
                with music22.database(ctx,write=False) as db:
                    return _scope(db.config.get('url'),db.config.get('secret'))
        else:
            import music_lidarr
            prefix='SERIES_'+service.upper()
            url=music_lidarr.origin(os.environ[prefix+'_ORIGIN'])
            key_path=Path(os.environ[prefix+'_KEY_FILE'])
            return _scope(url,str(key_path),key_path.stat().st_mtime_ns)
    except (OSError,ValueError,KeyError):
        return None


def catalog(ctx):
    tools = dict(ctx.get('mcp_tools', {}))
    tools.update(_care_tools(ctx))
    for service in ('lidarr', 'readarr', 'bookshelf', 'chaptarr'):
        if service != 'lidarr' and not all(os.getenv('SERIES_' + service.upper() + suffix)
                                           for suffix in ('_ORIGIN', '_KEY_FILE')):
            continue
        routes = dict(_ROUTES)
        if service == 'lidarr':
            routes.update(artists=('artist', 'Künstler'), albums=('album', 'Alben'))
        else:
            routes.update(authors=('author', 'Autoren'), books=('book', 'Bücher'))
        scope = _server_scope(ctx,service)
        if scope:
            for name, (route, desc) in routes.items():
                tools[f'{service}.{name}.{scope}'] = (service + ' · ' + desc,
                    lambda s=service, r=route, current=scope: _arr(ctx,s,r,current))
        for kind in ('search', 'scan', 'tags', 'monitor'):
            tools[f'{service}.suggest_{kind}'] = (f'{service} · {kind} zur Prüfung vormerken', None)
    return {k: v for k, v in tools.items() if re.fullmatch(r'[A-Za-z0-9._-]{1,64}', k)}


def _record(conn, actor, action, result):
    events = load(conn, 'mcp-audit', [])
    save(conn, 'mcp-audit', [dict(at=int(time.time()), actor=actor, tool=action, status=result), *events[:199]])


def state(conn, ctx):
    cfg = load(conn, 'mcp', DEFAULT)
    return {**cfg, 'accounts': [{k: v for k, v in a.items() if k != 'digest'} for a in cfg['accounts']],
            'catalog': {k: dict(label=v[0], readonly=callable(v[1])) for k, v in catalog(ctx).items()},
            'events': load(conn, 'mcp-audit', [])[:40], 'requests': load(conn, 'mcp-review', []),
            'listening': bool(_server), 'port': PORT}


def pending(ctx):
    with database(ctx) as conn:
        return load(conn, 'mcp-review', [])


def _selection(tools, chosen):
    if not isinstance(chosen, list) or not all(k in tools for k in chosen):
        raise AIError('tool')
    return sorted(set(chosen))


def handle(action, payload, ctx):
    tools = catalog(ctx) if action != 'review' else {}
    if action == 'test':
        return {'result': diagnostic(payload.get('tool'), ctx)}
    with database(ctx) as conn:
        conn.execute('BEGIN IMMEDIATE')
        cfg = load(conn, 'mcp', dict(DEFAULT, accounts=[]))
        if action == 'review':
            decision = payload.get('decision', 'reviewed')
            if decision not in ('reviewed', 'declined'):
                raise AIError('field')
            entries = load(conn, 'mcp-review', [])
            selected = next((r for r in entries if r['id'] == payload.get('id')), None)
            if not selected:
                raise AIError('stale')
            save(conn, 'mcp-review', [r for r in entries if r != selected])
            _record(conn, 'admin', selected['tool'], 'geprüft' if decision == 'reviewed' else 'verworfen')
            return {'reviewed': True}
        if payload.get('revision', 0) != cfg['revision']:
            raise AIError('stale')
        response = {'ok': True}
        if action == 'configure':
            cfg['internal'] = payload.get('internal') is True
            cfg['allowed'] = _selection({k: v for k, v in tools.items() if callable(v[1])},
                                        payload.get('allowed', []))
            cfg['external'] = payload.get('external') is True
            if cfg['external'] and not cfg['accounts']:
                raise AIError('tool')
        elif action == 'add':
            name = payload.get('name', '')
            allowed = _selection(tools, payload.get('allowed'))
            if (not allowed or len(cfg['accounts']) >= 16 or not re.fullmatch(r'[\w .-]{1,64}', name)
                    or any(a['name'] == name for a in cfg['accounts'])):
                raise AIError('field')
            token = secrets.token_urlsafe(36)
            cfg['accounts'].append(dict(name=name, allowed=allowed, digest=hashlib.sha256(token.encode()).hexdigest()))
            response['token'] = token
        elif action == 'remove':
            cfg['accounts'] = [a for a in cfg['accounts'] if a['name'] != payload['name']]
            if not cfg['accounts']:
                cfg['external'] = False
        else:
            raise AIError('tool')
        cfg['revision'] += 1
        save(conn, 'mcp', cfg)
        _record(conn, 'admin', action, 'ok')
        return response


def _read(name, callback, actor, ctx):
    try:
        result = _safe(callback())
        if len(_json(result).encode()) > 128*1024:
            raise AIError('size')
        status = 'ok'
    except Exception:
        status = 'Fehler'
    with database(ctx) as conn:
        conn.execute('BEGIN IMMEDIATE')
        _record(conn, actor, name, status)
    if status != 'ok':
        raise AIError('tool')
    return result


def diagnostic(name, ctx):
    with database(ctx) as conn:
        cfg = load(conn, 'mcp', DEFAULT)
    tools = catalog(ctx)
    if not cfg['internal'] or name not in cfg['allowed'] or name not in tools or not callable(tools[name][1]):
        raise AIError('tool')
    return _read(name, tools[name][1], 'intern', ctx)


def authenticate(token, ctx):
    if not re.fullmatch(r'[A-Za-z0-9_-]{48}', token):
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    with database(ctx) as conn:
        cfg = load(conn, 'mcp', DEFAULT)
        if cfg['external']:
            return next((a for a in cfg['accounts'] if hmac.compare_digest(a['digest'], digest)), None)


def _suggest(name, args, actor, ctx):
    if set(args) != {'id', 'reason'} or not re.fullmatch('[1-9][0-9]{0,15}', str(args['id'])):
        raise AIError('field')
    if not isinstance(args['reason'], str) or not 1 <= len(args['reason']) <= 500:
        raise AIError('field')
    item = {'tool': name, 'target': str(args['id']), 'reason': _clean(args['reason']), 'actor': actor}
    with database(ctx) as conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = load(conn, 'mcp-review', [])
        if any(all(r[k] == v for k, v in item.items()) for r in rows):
            return {'status': 'Bereits zur Prüfung vorgemerkt'}
        if len(rows) >= 100:
            raise AIError('size')
        rows.append(dict(item, id=secrets.token_hex(12), at=int(time.time())))
        save(conn, 'mcp-review', rows)
        _record(conn, actor, name, 'zur Prüfung')
    return {'status': 'Zur Prüfung vorgemerkt. Keine Aktion ausgeführt.'}


def dispatch(request, account, ctx):
    answer = {'jsonrpc': '2.0', 'id': None}

    def err(code, message):
        return {**answer, 'error': {'code': code, 'message': message}}

    if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
        return err(-32600, 'Invalid request')
    method, params = request.get('method'), request.get('params', {})
    if 'id' not in request:
        return None
    if type(request['id']) not in (str, int) or not isinstance(params, dict):
        return err(-32600, 'Invalid request')
    answer['id'] = request['id']
    tools = {k: v for k, v in catalog(ctx).items() if k in account['allowed']}
    if method == 'initialize':
        version = params.get('protocolVersion')
        result = {'protocolVersion': version if version in PROTOCOLS else PROTOCOLS[0],
                  'capabilities': {'tools': {}}, 'serverInfo': {'name': 'books-and-audio', 'version': '0.1.0-beta.22'}}
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': []}
        for name, (description, callback) in tools.items():
            schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}
            if callback is None:
                schema.update(properties={'id': {'type': 'integer', 'minimum': 1},
                                          'reason': {'type': 'string', 'maxLength': 500}},
                              required=['id', 'reason'])
            result['tools'].append({'name': name, 'description': description, 'inputSchema': schema,
                                    'annotations': {'readOnlyHint': callable(callback), 'destructiveHint': False}})
    elif method == 'tools/call':
        name, args = params.get('name'), params.get('arguments', {})
        if not isinstance(name, str) or name not in tools or not isinstance(args, dict):
            return err(-32602, 'Unknown tool or invalid arguments')
        try:
            callback = tools[name][1]
            if callback is None:
                value = _suggest(name, args, account['name'], ctx)
            elif args:
                return err(-32602, 'Unexpected arguments')
            else:
                value = _read(name, callback, account['name'], ctx)
            result = {'content': [{'type': 'text', 'text': _json(value)}], 'isError': False}
        except Exception:
            result = {'content': [{'type': 'text', 'text': 'Werkzeug nicht verfügbar.'}], 'isError': True}
    else:
        return err(-32601, 'Method not found')
    return {**answer, 'result': result}


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def respond(self, status, value=None):
        data = _json(value).encode() if value is not None else b''
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        if status == 401:
            self.send_header('WWW-Authenticate', 'Bearer')
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        self.respond(405)

    def do_POST(self):
        if self.path != '/mcp':
            return self.respond(404)
        if 'Origin' in self.headers:
            return self.respond(403)
        if self.headers.get('MCP-Protocol-Version', PROTOCOLS[0]) not in PROTOCOLS:
            return self.respond(400)
        auth = self.headers.get('Authorization', '')
        account = authenticate(auth[7:] if auth.startswith('Bearer ') else '', self.server.ctx)
        if not account:
            return self.respond(401)
        if self.headers.get_content_type() != 'application/json':
            return self.respond(415)
        size = self.headers.get('Content-Length', '')
        if not re.fullmatch('[0-9]{1,5}', size) or int(size) > 32768 or 'Transfer-Encoding' in self.headers:
            return self.respond(413)
        try:
            req = json.loads(self.rfile.read(int(size)))
            result = dispatch(req, account, self.server.ctx)
        except Exception:
            return self.respond(400)
        return self.respond(202 if result is None else 200, result)


def tick(ctx):
    """AI worker only. Docker port remains unpublished unless the host explicitly exposes it."""
    global _server
    with _guard, database(ctx) as conn:
        external = load(conn, 'mcp', DEFAULT)['external']
        if external and not _server:
            try:
                _server = HTTPServer(('0.0.0.0', PORT), Endpoint)
            except OSError:
                ctx['notify']('mcp-bind', 'MCP-Port nicht verfügbar', level='error')
                return
            _server.ctx = ctx
            threading.Thread(target=_server.serve_forever, kwargs={'poll_interval': 0.1},
                             name='books-mcp', daemon=True).start()
        elif _server and not external:
            _server.shutdown()
            _server.server_close()
            _server = None
