"""Export personal GUID evidence for queued audio address changes only."""
import argparse
from collections import Counter
from contextlib import closing
import inspect
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time

from tracking_guid_host import digest


MAX_REQUESTS = 2000
CONTAINER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
HASH = re.compile(r'[0-9a-f]{64}')


def required(db_path, scope, limit):
    """Run inside the existing worker. Never send credentials to the host."""
    uri = Path(db_path).absolute().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        rows = db.execute("SELECT value FROM state WHERE id GLOB '_pine_move_request:*' LIMIT ?",
                          (limit + 1,)).fetchall()
        if not rows:
            return []
        account = json.loads(db.execute("SELECT value FROM state WHERE id='_podcast_accounts'").fetchone()[0])['pinepods']
        uid = account['native_user_id']
        if (len(rows) > limit or type(uid) is not int or uid <= 1
                or digest([account['base_url'].rstrip('/'), account['username']]) != scope):
            raise ValueError('Unconfirmed podcast account or incomplete requests')
        items = [json.loads(row[0]) for row in rows]
        return [r for r in items if r['user_id'] == uid and r['scope'] == scope]


def required_from_container(container, scope, *, run=subprocess.run):
    if not CONTAINER.fullmatch(container):
        raise ValueError('Invalid worker container')
    script = '\n'.join((
        'from contextlib import closing',
        'from pathlib import Path',
        'import hashlib, json, sqlite3, sys',
        inspect.getsource(digest),
        inspect.getsource(required),
        "print(json.dumps(required('/state/state.sqlite', sys.argv[1], int(sys.argv[2]))))",
    ))
    proc = run(['docker', 'exec', '-i', container, 'python', '-I', '-B', '-', scope, str(MAX_REQUESTS)],
               input=script.encode(), capture_output=True, timeout=20, check=False)
    if proc.returncode or len(proc.stdout) > 2 * 1024 * 1024:
        raise ValueError('Cannot read address requests')
    return json.loads(proc.stdout)


def valid_id(value, minimum=1):
    return type(value) is int and minimum <= value <= 2147483647


def requests_by_id(items, scope):
    fields = {'schema', 'scope', 'user_id', 'podcast_id', 'episode_id', 'feed', 'guid'}
    if not isinstance(items, list) or len(items) > MAX_REQUESTS:
        raise ValueError('Invalid address queue')
    counts = Counter()
    for row in items:
        if (not isinstance(row, dict) or set(row) != fields
                or type(row['schema']) is not int or row['schema'] != 1
                or row['scope'] != scope or not valid_id(row['user_id'], 2)
                or not valid_id(row['podcast_id'])
                or row['episode_id'] is not None and not valid_id(row['episode_id'])
                or any(not isinstance(row[k], str) or not HASH.fullmatch(row[k]) for k in ('guid', 'feed'))):
            raise ValueError('Invalid address request')
        counts[row['user_id'], row['podcast_id'], row['guid']] += 1
    return {digest(r): r for r in items if counts[r['user_id'], r['podcast_id'], r['guid']] == 1}


def query_db(container, items, upstream, pine_user, *, run=subprocess.run):
    """One read-only snapshot. Count collisions before applying any episode filter."""
    if not CONTAINER.fullmatch(container):
        raise ValueError('Invalid database container')
    wanted = requests_by_id(items, digest([upstream.rstrip('/'), pine_user]))
    if not wanted:
        return {}
    # Only strictly validated integers and hex hashes enter the SQL. Hash the
    # JSON string values in PostgreSQL so private feed and media URLs never
    # leave the database container. Zero denotes first enrollment without ID.
    values = ','.join(
        f"('{key}',{r['user_id']},{r['podcast_id']},{r['episode_id'] or 0},'{r['feed']}','{r['guid']}')"
        for key, r in wanted.items())
    sql = f"""
        WITH wanted(token,uid,pid,eid,feed,guid) AS (VALUES {values}),
        feeds AS (
            SELECT p.podcastid,p.userid,p.feedurl,w.feed
            FROM (SELECT DISTINCT uid,pid,feed FROM wanted) w
            JOIN public."Users" u ON u.userid=w.uid
            JOIN public."Podcasts" p ON p.podcastid=w.pid AND p.userid=u.userid
            WHERE encode(sha256(convert_to(CAST(to_json(u.username) AS text),'UTF8')),'hex')='{digest(pine_user)}'
              AND encode(sha256(convert_to(CAST(to_json(p.feedurl) AS text),'UTF8')),'hex')=w.feed
              AND NOT EXISTS (SELECT 1 FROM public."Podcasts" other WHERE other.userid=p.userid
                              AND other.feedurl=p.feedurl AND other.podcastid<>p.podcastid)
        ), catalog AS (
            SELECT p.userid,p.podcastid,p.feedurl,p.feed,e.episodeid,e.episodeurl,e.episodeguid,
                count(*) OVER (PARTITION BY p.podcastid,e.episodeguid) AS guid_count,
                count(*) OVER (PARTITION BY p.podcastid,e.episodeurl) AS url_count
            FROM feeds p JOIN public."Episodes" e ON e.podcastid=p.podcastid
        )
        SELECT json_build_array(w.token,c.episodeid,
            encode(sha256(convert_to('[' || CAST(to_json(c.feedurl) AS text) || ',' ||
                CAST(to_json(c.episodeurl) AS text) || ']','UTF8')),'hex'))
        FROM catalog c JOIN wanted w ON c.userid=w.uid AND c.podcastid=w.pid AND c.feed=w.feed
            AND encode(sha256(convert_to(CAST(to_json(c.episodeguid) AS text),'UTF8')),'hex')=w.guid
        WHERE (w.eid=0 OR w.eid=c.episodeid) AND c.guid_count=1 AND c.url_count=1
          AND c.episodeguid<>'' AND c.episodeurl<>''
          AND NOT EXISTS (SELECT 1 FROM public."DownloadedEpisodes" d
                          WHERE d.userid=c.userid AND d.episodeid=c.episodeid)"""
    proc = run(['docker', 'exec', '-i', '-e',
                'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=15000',
                container, 'sh', '-ec',
                'exec psql -X -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
               input=sql.encode(), capture_output=True, timeout=25, check=False)
    if proc.returncode or len(proc.stdout) > 1024 * 1024:
        raise ValueError('PinePods read-only query failed')
    result = {}
    for line in proc.stdout.splitlines():
        token, eid, source = json.loads(line)
        if (token not in wanted or token in result or not valid_id(eid)
                or wanted[token]['episode_id'] not in (None, eid) or not HASH.fullmatch(source)):
            raise ValueError('Inconsistent PinePods response')
        result[token] = dict(episode_id=eid, source=source, guid=wanted[token]['guid'])
    return result


def publish(output, data):
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix='.pine-moves-', delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(json.dumps(data, separators=(',', ':')).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(path, output)
        finally:
            path.unlink(missing_ok=True)


def refresh(relay_container, db_container, upstream, pine_user, output):
    scope = digest([upstream.rstrip('/'), pine_user])
    data = dict(schema=1, scope=scope, observed_at=int(time.time()), rows={})
    try:
        items = required_from_container(relay_container, scope)
        data['rows'] = query_db(db_container, items, upstream, pine_user)
    finally:
        # A failed export must not prolong the lifetime of an older proof.
        publish(Path(output), data)
    return len(data['rows'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('relay-container', 'db-container', 'upstream', 'pine-user', 'output'):
        parser.add_argument('--' + name, required=True)
    try:
        print('Bestätigte Audioadressen:', refresh(**vars(parser.parse_args())))
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError, TypeError, KeyError):
        parser.exit(1, 'Die Audioadressen konnten nicht bestätigt werden.\n')
