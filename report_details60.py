"""Read-only explanations for the scheduled reports and the music alert.

Never forward raw reasons, notification texts, file names, or model output.
"""

from collections import Counter, defaultdict
import json
import re


def compact(lines):
    """Keep whole lines within both Operations.notify and the ntfy relay limits."""
    result = ''
    for line in filter(None, lines):
        candidate = result + ('\n' if result else '') + line
        if len(candidate) <= 1400 and len(candidate.encode('utf-8')) <= 3400:
            result = candidate
    return result


def _title(value):
    from music_advice43 import _public
    from music_audio import Review

    # Check the entire original tag before shortening. No path-derived fallback.
    try:
        text = _public(value)
    except Review:
        return ''
    if re.search(r'[/@=%<>\\`{}]|\.\.|\b(?:sk-|ntfy_|key\b|pwd\b|auth\b|www\.)|'
                 r'\.(?:m4b|opus|aac|wma|aiff?|nzb|torrent|7z|com|net|org|local|de)\b',
                 text, re.I):
        return ''
    return '„' + (text if len(text) <= 48 else text[:47] + '…') + '“'


def _reason(state, reason):
    if state == 'new' and 'abschluss gemeldet' in reason:
        return 'Download fertig, Dateiprüfung im Medienfenster vorgemerkt. Unter Wartung Zeitfenster und Sperren prüfen.'
    if state in ('review', 'held', 'retry'):
        for keys, label in (
            (('kein fortschritt',), 'Download ohne Fortschritt. Downloadclient und Lidarr prüfen.'),
            (('download fehlt',), 'Download fehlt. Quelle und offene Titel in Lidarr vergleichen.'),
            (('mehrfache download',), 'Doppelter Download. Zuordnung in Lidarr vergleichen.'),
            (('bereits belegt', 'bereits vorhanden'), 'Ziel belegt. In Musik vorhandene Ausgabe vergleichen.'),
            (('freigabe', 'zugriff', 'speicher'), 'In Musik Zugriffsrechte und Speicher prüfen.'),
            (('ausgabe', 'zuordnung', 'position', 'lücken'), 'Zuordnung offen. In Musik Ausgabe und Titelliste vergleichen.'),
            (('arbeitskopie',), 'Arbeitskopie unter Musik prüfen.'),
        ):
            if any(k in reason for k in keys):
                return label
    return {
        'new': 'Dateiprüfung offen. Unter Wartung Medienfenster und Sperren prüfen.',
        'approved': 'Freigabe erteilt. Medienfenster und offene Zielbelege prüfen.',
        'trial': 'Testimport vorgemerkt. Medienfenster und offene Zielbelege prüfen.',
        'review': 'Prüfung offen. Unter Musik den Importplan mit dem Download vergleichen.',
        'held': 'Import angehalten. Unter Musik den letzten Auftrag und die Arbeitskopie prüfen.',
        'ready': 'Vorschau bereit. Unter Musik die Zuordnung vor der Freigabe prüfen.',
        'quarantine': 'Quarantäne. In Musik Audioprüfung und Ersatzsuche prüfen.',
        'retry': 'Erneuter Versuch fällig. In Musik Quelle und letzten Fehler prüfen.',
        'preparing': 'Vorbereitung offen. In Musik die Arbeitskopie prüfen.',
        'due': 'Import im Ordnerwächter fällig. Eingang und Medienfenster prüfen.',
        'pending': 'Zielprüfung im Ordnerwächter offen. Lidarr-Verlauf prüfen.',
    }.get(state, 'Zielbeleg fehlt. In Lidarr den Verlauf prüfen, keinen zweiten Import starten.')


class Examples:
    def __init__(self):
        self.counts = Counter()
        self.titles = defaultdict(list)
        self.oldest = {}

    def add(self, state, reason, title, age):
        label = _reason(state, str(reason or '').casefold())
        self.counts[label] += 1
        self.oldest[label] = max(self.oldest.get(label, 0), age)
        examples = self.titles[label]
        if len(examples) < 2:
            text = _title(title)
            if text and text not in examples:
                examples.append(text)

    def lines(self, limit, *, late=True):
        for label, count in self.counts.most_common(limit):
            titles = ', '.join(self.titles[label])
            age = f" · bis zu {int(self.oldest[label] // 3600)} Std." if late else ''
            yield f'{count} × {label}' + (' ' + titles if titles else '') + age


def _sab_monitor(db, monitor, profiles):
    """Only a currently confirmed SAB profile uses the Lidarr source namespace."""
    import music_watch45 as watch

    cfg = db.config
    source = cfg.get('source_profile') or {}
    return (any(p.get('kind') == 'sab' for p in profiles)
            and cfg.get('source') and cfg['source'] == cfg['client']
            and source.get('kind') == 'sabnzbd' and source.get('category') == cfg['category']
            and source == db.get('clients', {}).get(cfg['source'])
            and monitor.get('generation') and monitor.get('scope') == watch._environment(db))


def _lidarr_source(cfg, ident, raw):
    import music22
    from music_audio import Review, relative
    from music_clients import _SAB_ID

    if not isinstance(raw, str) or not raw.startswith('{'):
        return None
    try:
        row = json.loads(raw)
    except ValueError:
        return None
    source = row.get('downloadId')
    if (not isinstance(source, str) or not _SAB_ID.fullmatch(source)
            or not music22.ready(cfg, row) or ident != music22.identity(cfg, row)):
        return None
    try:
        return str(relative(row.get('outputPath'), cfg['inbox'])), source
    except Review:
        return None


class Music:
    """Age jobs from the last transition or a later due date, never from polling."""

    def __init__(self, db, now, *, alarm=False):
        import music_pipeline46 as pipeline
        import music_watch45 as watch
        from music_audio import digest

        self.hours = db.get('stalled50.hours', 24)
        threshold = now - self.hours * 3600
        self.late, self.current = Examples(), Examples()
        self.planned = 0
        self.first = {}
        scope = pipeline._scope(db) if pipeline.active(db) else None
        rules = db.get(pipeline.KEY + '.rules', {}) if scope else {}
        monitor = db.get(watch.KEY, {})
        profiles = [p for p in monitor.get('profiles', []) if p.get('enabled')]
        sab = _sab_monitor(db, monitor, profiles)
        config = digest(db.config) if sab else None
        late_sources = Counter()

        def add(state, changed, reason, title, due, case):
            if scope and case and case.get('scope') == scope:
                if case.get('state') == 'hold' and rules.get(case.get('binding'), {}).get('choice') == 'hold':
                    self.planned += 1
                    return
                due = max(due, int(case.get('next') or 0))
                title = title or case.get('title')
            if due > now:
                self.planned += 1
            elif max(changed, due) <= threshold:
                self.late.add(state, reason, title, now - max(changed, due))
                return True
            elif not alarm:
                self.current.add(state, reason, title, 0)

        jobs = db.db.execute("""
            SELECT j.status, coalesce(q.changed,j.updated), json_extract(j.data,'$.reason'),
                   coalesce(json_extract(j.data,'$.plan.album'),json_extract(j.data,'$.row.title')),
                   json_extract(j.data,'$.next'), m.v,
                   j.id, json_extract(j.data,'$.config'), json_extract(j.data,'$.row')
            FROM jobs j LEFT JOIN (SELECT id,max(at) AS changed FROM journal GROUP BY id) q ON q.id=j.id
            LEFT JOIN meta m ON m.k='pipeline46.case.'||j.id AND j.status IN ('review','quarantine')
            WHERE j.status IN ('uncertain','held','review','quarantine','ready','preparing',
                'sent','sending','retry','new','approved','trial')
            AND coalesce(q.changed,j.updated)<=?
            ORDER BY coalesce(q.changed,j.updated),j.id
        """, (threshold if alarm else now,))
        for state, changed, reason, title, due, case, ident, saved_config, row in jobs:
            # Old retry fields must never hide an unconfirmed transmission.
            late = add(state, changed, reason, title, int(due or 0) if state == 'retry' else 0,
                       json.loads(case) if scope and case else None)
            if late and sab and config == saved_config:
                source = _lidarr_source(db.config, ident, row)
                if source:
                    late_sources[source] += 1

        # A watcher entry with a saved job (even a finished one) is the same import.
        if not profiles:
            return
        previous = db.get('stalled50.first', {})
        saved = {r[0] for r in db.db.execute('SELECT id FROM jobs')}
        for profile in profiles:
            for key, item in watch._state(db, profile).get('items', {}).items():
                state, job = item.get('state'), item.get('job')
                if job in saved or state not in ('held', 'due', 'pending'):
                    continue
                if state == 'due' and not profile.get('auto', True):
                    continue
                name = digest([profile['name'], key, state])
                self.first[name] = previous.get(name, now)
                # Retain the watcher's age if the Lidarr job disappears. A held
                # package, missing receipt or independent error is a separate alert.
                rel, source = item.get('rel'), item.get('source')
                due = int(item.get('next') or 0)
                if (state == 'due' and job and max(self.first[name], due) <= threshold
                        and profile.get('kind') == 'sab'
                        and profile.get('folder') == db.config['inbox']
                        and item.get('reason') in (None, '', 'Lidarr verarbeitet das Album oder den Eingang noch')
                        and isinstance(source, str) and isinstance(rel, str)
                        and late_sources[rel, source] == 1 and key == digest([rel, source])):
                    continue
                case = db.get(pipeline.CASES + job) if scope and job and state == 'held' else None
                add(state, self.first[name], item.get('reason'), '', due, case)

    def alarm(self):
        return compact([
            f'Musik · {self.late.counts.total()} überfällig (ab {self.hours} Std.).',
            *self.late.lines(4),
            'Alle Fälle unter Handlungsbedarf → Musik.',
        ])

    def lines(self):
        count = self.late.counts.total()
        if count:
            yield f'Musik · {count} überfällig (ab {self.hours} Std.).'
            yield from self.late.lines(2)
        else:
            yield from self.current.lines(1, late=False)
        if self.planned:
            yield f'Musik · {self.planned} planmäßig zurückgestellt oder für einen späteren Versuch vorgemerkt.'


class MusicSnapshot:
    """Read only the configuration needed for watcher and pipeline decisions."""

    def __init__(self, connection):
        import music22

        self.db = connection
        self.config = music22.DEFAULT | self.get('config', {})

    def get(self, key, default=None):
        row = self.db.execute('SELECT v FROM meta WHERE k=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default


def _conflict(reason):
    text = str(reason or '').casefold()
    if 'abweichender benutzerdefinierter serienpfad' in text:
        return 'Serienpfad weicht ab'
    if 'folgenposition' in text:
        return 'Folgenposition ungeklärt'
    if 'sonderfolge' in text:
        return 'Sonderfolge manuell prüfen'
    if 'pfad' in text and 'geändert' in text:
        return 'Pfad geändert'
    if 'vorlage' in text:
        return 'Pfad weicht von der Vorlage ab'
    if any(s in text for s in ('mehrfach', 'belegt', 'beanspruch', 'überschneid', 'zielkonflikt')):
        return 'Ziel oder Quelle mehrfach belegt'
    if 'reihe' in text or 'serie' in text:
        return 'Reihe nicht eindeutig'
    if 'kapitel' in text or 'datei' in text:
        return 'Kapitel oder Dateien prüfen'
    if 'geändert' in text:
        return 'Stand seit der Vorschau geändert'
    return 'sonstige Zuordnung offen'


def series(db):
    reasons = Counter()
    previews = 0
    for state, reason, count in db.execute("""
        SELECT json_extract(value,'$.state'),json_extract(value,'$.reason'),count(*)
        FROM episodes WHERE json_extract(value,'$.state') IN ('conflict','preview')
        GROUP BY 1,2
    """):
        if state == 'preview':
            previews += count
        else:
            reasons[_conflict(reason)] += count
    conflicts = reasons.total()
    if conflicts:
        labels = ', '.join(f'{n} × {reason}' for reason, n in reasons.most_common(2))
        return (f'Hörspiele {conflicts + previews} · {conflicts} Konflikte ({labels}), {previews} Vorschauen. '
                'Unter „Ausnahmen und Restdateien“ Quelle und Ziel vergleichen.')
    if previews:
        return f'Hörspiele {previews} · Ziele in der Sammelvorschau prüfen.'
    return 'Hörspiele 0 zur Prüfung.'


def ai(db, since, until):
    from ai22 import ERRORS

    reasons = []
    guide = 'Unter „Verbrauch und Fehler“ den letzten Versuch prüfen.'
    for status, n in db.execute("""
        SELECT status,count(*) AS n FROM ledger WHERE status NOT IN ('ok','cache','running')
        AND at>=? AND at<? GROUP BY status ORDER BY n DESC,status LIMIT 2
    """, (int(since), int(until))):
        if not reasons:
            guide = {
                'budget': 'Unter „Verbrauch und Fehler“ die Tages- und Monatsgrenzen prüfen.',
                'key': 'Unter „KI-Anbieter“ den Zugang prüfen.',
                'busy': 'Freie Ressourcen abwarten.',
                'timeout': 'Unter „KI-Anbieter“ die Verbindung testen und das Zeitlimit prüfen.',
                'http_429': 'Das Anfragelimit des Anbieters abwarten.',
            }.get(status, guide)
        message = ERRORS.get(status, ERRORS['failed'])
        if status == 'budget':
            message = 'Kostenlimit erreicht'
        if re.fullmatch(r'http_[0-9]{3}', str(status)):
            message = 'HTTP ' + status[-3:]
        reasons.append(f'{n} × {message.rstrip(".")}')
    if reasons:
        return 'KI · ' + ', '.join(reasons) + '. ' + guide
