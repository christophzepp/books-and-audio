/* Build bounded projections from the UI snapshot only. No raw messages, paths or account data. */
(() => {
  'use strict';
  const list = value => Array.isArray(value) ? value.filter(row => row && typeof row === 'object') : [];
  const valid = value => Number.isSafeInteger(value) && value >= 0;
  const number = value => valid(value) ? value : 'unbekannt';
  const yesNo = value => value === true ? 'ja' : value === false ? 'nein' : 'unbekannt';
  const join = parts => parts.filter(Boolean).join(' · ');
  const known = (labels, key, fallback) => typeof key === 'string' && Object.hasOwn(labels, key) ? labels[key] : fallback;

  function overview({status: s,overview70: plan}) {
    if (!s?.summary) return;
    const c=plan?.counts;
    const maintenance=c?join([plan.host?'Serverzeitplan':'Lokaler Zeitplan',
      plan.current?'aktueller Stand':'Stand fehlt oder ist veraltet',
      'Befunde '+number(c.problems_open),'offene Wartungsaufgaben '+number(c.maintenance_open),
      'Prognosehinweise '+number(c.forecasts),'unbestätigt '+number(c.unverified),
      'Berichtskanäle mit Fehler '+number(c.delivery_open),'wartende Schritte '+number(plan.waiting)]):'Wartungsstand unbekannt';
    const p = s.podcasts, summary = s.summary, restore = s.restore_drill;
    const checks = {passed:'bestanden',failed:'fehlgeschlagen',unreadable:'unlesbar',missing:'kein Bericht'};
    return {
      status:join([s.stale ? 'Veraltete Rückmeldung' : '', 'Fortschrittsabgleich erfolgreich '+yesNo(summary.healthy), maintenance,
        'Pause '+yesNo(s.admin?.paused ?? s.paused), 'Abbruch oder Sperre im Buchabgleich '+
          (s.admin?.reason || s.last_run?.fatal || s.fatal ? 'gemeldet' : 'nicht gemeldet'),
        'Wiederherstellungsprobe '+known(checks,restore?.state,'unbekannt'),
        restore?.schedule?.state==='not_running' && 'Geplante Probe überfällig']),
      evidence:join(['Meldungen zum Buchabgleich '+number(summary.blocked), 'Wartende Bücher '+number(summary.waiting),
        'Gesperrte Importe '+number(s.ebook_imports?.blocked?.length), 'Konflikte bei Serien '+number(s.series_organizer?.conflicts)]),
      issue:p?.enabled ? join(['Folgenabgleich abgebrochen '+yesNo(Boolean(p.fatal)),
        'Gesperrte Folgen '+number(summary.podcasts_blocked ?? p.blocked?.length),
        'Offene Zuordnungen '+number(p.pine_waiting), 'Vorgemerkte Dateiprüfungen '+number(p.file_checks_pending),
        'Zählungen können sich überschneiden']) : 'Folgenabgleich aktiv '+yesNo(p?.enabled),
    };
  }

  function events({events: rows}) {
    if (!Array.isArray(rows) || !rows.length) return;
    // The administration view has already de-duplicated the command and its audit event.
    const groups = new Map(), operations = new Map();
    const increment = (map, key) => map.set(key, (map.get(key)||0)+1);
    const names = {connection:'Verbindung',folder:'Ordner',episode:'Folge',podcast:'Podcast',
      sync:'Abgleich',review:'Freigabe',bookstart:'Anfangsstand',library:'Bibliothek',command:'Verwaltung',
      schedule:'Zeitplan',provider:'Zuordnungsdienst',ebook:'E-Book',bookorbit:'Bibliothekswechsel'};
    const sample = list(rows.slice(0,100));
    let failures = 0, warnings = 0;
    for (const row of sample) {
      const flags = [row.level,row.status,row.event,row.kind].filter(v=>typeof v==='string').join(' ').toLowerCase();
      if (/error|fail|fehler/.test(flags) || row.error || row.detail?.error) failures++;
      else if (/warn|block|pending_review|needs_review/.test(flags) || row.status==='review') warnings++;
      else continue;
      const text = [row.reason,row.error,row.detail?.reason,row.detail?.error].filter(v=>typeof v==='string').join(' ').slice(0,1200);
      // Only fixed categories leave the browser. Text matches are hints, not established causes.
      const category = [
        [/timeout|zeitüberschreitung|zeitlimit|timed out/i,'Zeitlimit'],
        [/transport|network|netzwerk|dns|unreachable|nicht erreichbar/i,'Erreichbarkeit'],
        [/credential|unauthorized|anmeld|zugang|forbidden|berechtigung/i,'Zugriff'],
        [/mount|folder|ordner|einbindung|pfad/i,'Einbindung'],
        [/identit|zuordnung|eindeutig/i,'Zuordnung'],
        [/version|deployment/i,'Bereitstellung'],
        [/duration|laufzeit|audiodauer/i,'Laufzeit'],
        [/conflict|konflikt|widerspr/i,'Widerspruch'],
      ].find(([re])=>re.test(text));
      increment(groups, category?.[1] || 'Nicht zugeordnet');
      increment(operations, known(names,typeof row.kind==='string' ? row.kind.split('.')[0] : '', 'Sonstige'));
    }
    const frequencies = map => [...map].sort((a,b)=>b[1]-a[1]).map(([key,n])=>key+' '+n).join(', ');
    return {count:sample.length, errors:failures, warnings, evidence:frequencies(groups) || 'Keine erkannten Fehler oder Warnungen',
      reason:'Letzte geladene Einträge, nach Hinweisen gruppiert. Gleiche Kategorie belegt keine gemeinsame Ursache.',
      ...(operations.size ? {operation:frequencies(operations)} : {})};
  }

  function diskSamples(rows) {
    // Missing minutes interrupt an idle interval. Repeated samples cannot extend it.
    const minutes = new Map();
    for (const m of list(rows)) {
      if (![m.at,m.reads,m.writes].every(valid)) continue;
      const at = Math.floor(m.at/60);
      minutes.set(at, minutes.get(at) || m.reads>0 || m.writes>0);
    }
    if (!minutes.size) return 'keine Messdaten';
    let active=0, longest=0, run=0, previous;
    for (const at of [...minutes.keys()].sort((a,b)=>a-b)) {
      if (previous+1!==at) run=0;
      if (minutes.get(at)) {active++;run=0;}
      else longest=Math.max(longest,++run);
      previous=at;
    }
    return minutes.size+' erfasste Minuten, davon '+active+' aktiv, längste Folge ohne gemessene Zugriffe '+longest+' min';
  }

  function activity({activity: a}) {
    if (!a || ![1,7].includes(a.days)) return;
    const totals = a.totals || {};
    const count = key => number(totals[key] ?? (valid(a.first_cycle) ? 0 : null));
    return {
      status:join([a.days===7 ? 'Letzte 7 Tage' : 'Letzte 24 Stunden', 'Abgleichläufe '+count('cycles'),
        'Medienprüfungen und Importe '+count('checks'), 'API-Abfragen '+count('api'),
        'Wiederverwendete Nachweise '+count('proofs'), 'Gelesene EPUB-Bytes für Index '+count('epub_bytes')]),
      evidence:join(['Serverwächter '+diskSamples(a.watcher), 'Kernel '+diskSamples(a.kernel_watcher)]),
      reason:'Beide Messreihen umfassen alle Dienste. Nicht addieren. Fehlende Minuten sind unbekannt. Weder API-Abfragen noch Dateiprüfungen belegen physische Zugriffe. Ruhe belegt keinen Standby.',
    };
  }

  function connections({connections:c,status:s}) {
    if (!Array.isArray(c?.profiles)) return;
    if (!c.profiles.length && !c.mapping_provider && !Object.keys(c.schemas||{}).length) return;
    const profiles = list(c.profiles);
    const labels = {audiobookshelf:'Audiobookshelf',bookorbit:'BookOrbit',bookbridge:'BookBridge',jellyfin:'Jellyfin',pinepods:'PinePods',ntfy:'ntfy'};
    const required = new Set(['audiobookshelf']);
    if (['bookorbit','bookbridge'].includes(c.mapping_provider)) required.add(c.mapping_provider);
    const podcasts = c.podcasts || s?.podcasts;
    if (podcasts?.enabled) {
      required.add('jellyfin');
      if (podcasts.pinepods_enabled) required.add('pinepods');
    }
    let missing=0, unhealthy=0;
    const services=[];
    for (const [kind,label] of Object.entries(labels)) {
      const saved = profiles.filter(p=>p.kind===kind);
      const active = saved.some(p=>p.active===true);
      const failed = active && s?.services?.[kind]?.healthy===false;
      if (failed) unhealthy++;
      if (required.has(kind) && !active) missing++;
      services.push(label+' ('+(required.has(kind)?'benötigt':'optional')+') '+
        (failed?'Prüfung nötig':active?'aktiv':saved.length?'inaktiv':'fehlt'));
    }
    return {count:profiles.length, status:'Profile aktiv '+profiles.filter(p=>p.active===true).length,
      evidence:join(['Benötigte Verbindungen ohne aktives Profil '+missing,'Auffällige aktive Verbindungen '+unhealthy,
        'Profilstatus belegt keine Erreichbarkeit']), service:join(services)};
  }

  function folders({folders:f}) {
    if (f?.unavailable) return {status:'Ordnerverwaltung noch nicht verfügbar'};
    if (!Array.isArray(f?.rows)) return;
    if (!f.rows.length && !f.kinds && !f.access_roots?.length) return;
    const rows = list(f.rows), active = rows.filter(r=>r.active===true);
    const labels = {audiobooks:'Hörbücher',ebooks:'E-Books',podcasts:'Podcasts'};
    const codes = {folder_check_pending:'Prüfung ausstehend',folder_not_in_allowed_mount:'Keine eindeutige Freigabe',
      folder_unavailable:'Ordner nicht erreichbar',folder_symlink_or_not_directory:'Verknüpfung oder kein Ordner',
      folder_mount_unavailable:'Einbindung nicht bestätigt'};
    const state = row => row.check?.ok===true?'bestätigt':known(codes,row.check?.code,'ungeprüft oder unbestätigt');
    return {count:rows.length, status:join(['Aktive Ordnerprofile '+active.length,
      'Davon unbestätigt '+active.filter(r=>r.check?.ok!==true).length,
      'Freigegebene Basisordner '+number(f.access_roots?.length)]),
      evidence:join(active.slice(0,3).map(state)) || 'Kein aktives Profil',
      resource:join(Object.entries(labels).map(([kind,label])=>{
        const row=active.find(r=>r.kind===kind);
        return label+' '+(row ? state(row) : rows.some(r=>r.kind===kind)?'inaktiv':'kein Profil');
      }))};
  }

  const hour = n => valid(n) && n<24;
  const clock = n => String(n).padStart(2,'0')+':00';
  const inWindow = (h,a,b) => a<b ? a<=h && h<b : a<=h || h<b;
  function zone(name) {
    if (typeof name !== 'string' || name.length>100) return null;
    try {
      return new Intl.DateTimeFormat('en-GB',{timeZone:name,hour:'2-digit',hourCycle:'h23'});
    } catch {return null;}
  }
  const zoneLabel = formatter => formatter?.resolvedOptions().timeZone.replaceAll('/',' – ') || 'Zeitzone unbekannt';

  function schedule({status:s}) {
    const v=s?.schedule?.values;
    if (!v || !valid(v.interval_seconds)) return;
    const a=v.podcast_start_hour,b=v.podcast_end_hour, tz=zone(v.podcast_timezone);
    const podcastWindow=hour(a)&&hour(b)&&a!==b;
    const w=v.integrity_window_utc, epub=valid(v.ebook_verify_interval_seconds)&&v.ebook_verify_interval_seconds>0;
    const epubWindow=hour(w?.start_hour)&&hour(w?.end_hour)&&w.start_hour!==w.end_hour;
    const checks=[];
    if (epub && !w) checks.push('Zusätzliche EPUB-Prüfung ohne Zeitbegrenzung');
    if (s.podcasts?.enabled && epub && epubWindow && podcastWindow && tz &&
        Number.isFinite(s.published_at) && s.published_at>0 && s.published_at<8640000000000) {
      // Evaluate a fixed UTC day with the actual zone rules, including overnight windows and DST.
      const midnight=Math.floor(s.published_at/86400)*86400000;
      let minutes=0;
      for(let i=0;i<1440;i+=15){
        const local=Number(tz.format(midnight+i*60000));
        if(inWindow(local,a,b) && inWindow(Math.floor(i/60),w.start_hour,w.end_hour)) minutes+=15;
      }
      checks.push('Mögliche Überlappung beider Prüffenster am '+new Date(midnight).toISOString().slice(0,10)+' (UTC) '+minutes+' min');
    }
    return {
      status:join(['Folgenabgleich aktiv '+yesNo(s.podcasts?.enabled), 'Zusätzliche EPUB-Prüfung '+yesNo(valid(v.ebook_verify_interval_seconds) ? epub : null),
        'Einsortierung '+yesNo(v.series_enabled), 'Wiederherstellungsprobe '+yesNo(v.restore_enabled)]),
      evidence:join(['Vorgemerkte Dateiprüfungen '+number(s.podcasts?.file_checks_pending),
        'Ein Zeitfenster belegt keinen tatsächlichen Zugriff. Fortschritt und Dateiprüfung werden getrennt geplant.']),
      schedule:join(['Abgleichabstand '+v.interval_seconds+' s','Wartezeit '+number(v.settle_seconds)+' s',
        podcastWindow && 'Podcast-Prüfung '+clock(a)+' bis '+clock(b)+' '+zoneLabel(tz),
        epub && 'EPUB alle '+v.ebook_verify_interval_seconds+' s',
        epub && epubWindow && 'EPUB-Fenster '+clock(w.start_hour)+' bis '+clock(w.end_hour)+' UTC',
        valid(v.folder_validation_interval_seconds) && (v.folder_validation_interval_seconds ?
          'Zusätzliche Ordnerprüfung alle '+v.folder_validation_interval_seconds+' s' : 'Weitere Ordnerprüfung aus'),
        v.series_enabled && 'Serienprüfung alle '+number(v.series_interval_seconds)+' s',
        v.restore_enabled && hour(v.restore_hour) && 'Wiederherstellungstest alle '+number(v.restore_interval_days)+' Tage um '+clock(v.restore_hour)+' '+zoneLabel(zone(v.restore_timezone)),
        ...checks]),
    };
  }

  const pages={
    overview:['Betriebszustand und nächste Schritte','admin.overview',overview],
    events:['Wiederkehrende Fehlermuster','admin.diagnose',events],
    activity:['Festplattenaktivität und Ruhezeiten','admin.activity',activity],
    connections:['Verbindungsprofile und Abhängigkeiten','admin.connections',connections],
    folders:['Ordnerfreigaben und Einbindung','admin.folders',folders],
    schedule:['Gespeicherte Zeitfenster und Prüftakte','admin.schedule',schedule],
  };
  window.BAadminCases=(page,input={})=>{
    if (!Object.hasOwn(pages,page)) return [];
    const [label,task,project]=pages[page];
    const data=project(input);
    return data ? [{key:page,label,task,data}] : [];
  };
})();
