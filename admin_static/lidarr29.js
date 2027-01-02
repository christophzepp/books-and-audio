/* Live profile changes are limited to tuning for the next restart. */
window.BAlidarr29 = function(root) {
  'use strict';
  const add = (parent, tag, text='', cls='') => {
    const el = document.createElement(tag);
    el.textContent = text;
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  };
  const note = (parent, text) => add(parent, 'p', text, 'help');
  const panel = add(root, 'details', '', 'panel podcast-settings');
  add(panel, 'summary', 'Lidarr-Quellen');
  const report = add(panel, 'div');
  const controls = add(panel, 'div', '', 'card-actions');
  const refresh = add(controls, 'button', 'Status aktualisieren', 'secondary');
  const compare = add(controls, 'button', 'Parallelvergleich starten', 'secondary');
  refresh.type = compare.type = 'button';
  compare.disabled = true;
  const settings = add(panel, 'details', '', 'podcast-settings');
  settings.hidden = true;
  const message = add(panel, 'p');
  message.setAttribute('role', 'status');
  let current, pending = false, edited = false;

  function status(text, error=false) {
    message.textContent = text;
    message.className = error ? 'notice error' : 'help';
    message.hidden = !text;
  }
  function values(rows) {
    const list = add(report, 'dl', '', 'service26-values');
    for (const [label, value] of rows) {
      const metric = add(list, 'div');
      add(metric, 'dt', label);
      add(metric, 'dd', String(value ?? '–'));
    }
  }
  function showTuning(heading, settings) {
    add(report, 'h3', heading);
    values([['Tidarr-Ländercode', settings.country], ['Parallele Audioprüfungen', settings.workers],
      ['Wiederholungssperre in Stunden', settings.cooldown_hours]]);
  }
  function render(data) {
    const {mode, available, healthy, comparison, ports, counts} = data;
    const modes = {off:'Ausgeschaltet', shadow:'Parallelbetrieb', live:'Livebetrieb'};
    const states = {queued:'Vorgemerkt', running:'Läuft', match:'Übereinstimmung',
      different:'Abweichungen', incomplete:'Unvollständig', error:'Fehlgeschlagen'};
    const busy = ['queued','running'].includes(comparison?.state);
    current = data;
    edited = false;
    report.replaceChildren();
    const search = data.search72;
    if (search?.last) add(report,'p','Letzte Quellensuche · '+new Date(search.last*1000).toLocaleString('de-DE')+
      (search.failures ? ' · HTTP '+search.code+' · '+search.failures+' Fehlversuche in Folge' : ' · erfolgreich')+
      (search.failures && search.last_ok?' · Zuletzt erfolgreich '+new Date(search.last_ok*1000).toLocaleString('de-DE'):'')+
      (search.retry_at*1000>Date.now()?' · Erneut ab '+new Date(search.retry_at*1000).toLocaleString('de-DE'):''),
      search.failures?'warning':'help');
    if (mode !== 'live') note(report, 'Vergleiche die Albumsuche in Tidarr und die Audioprüfung für Tidarr und SABnzbd mit den bisherigen Diensten.');
    values([
      ['Betrieb', modes[mode] || 'Unbekannt'],
      ['Modul', !available ? 'Fehlt auf dem Server' : mode === 'off' ? 'Installiert' : healthy && !search?.failures ? 'Bereit' : 'Bitte prüfen'],
      ['Parallelvergleich', comparison ? states[comparison.state] || 'Unbekannt' : 'Noch kein Vergleich']
    ]);
    if (!available) {
      note(report, 'Das Profil lässt sich vorbereiten. Zum Aktivieren muss der Server das Modul bereitstellen.');
    } else if (mode === 'live' && data.tuning) {
      showTuning('Aktive Einstellungen', data.config);
      if (data.tuning.pending) showTuning('Für den nächsten Neustart vorgemerkt', data.tuning);
      else note(report, 'Für den nächsten Neustart sind keine Änderungen vorgemerkt.');
      note(report, 'Für Änderungen an Adressen und Schlüsseln muss der Server in den Parallelbetrieb zurückkehren.');
    } else if (mode === 'live') {
      note(report, 'Der Server hat die Quellen freigegeben. Für Änderungen zuerst am Server in den Parallelbetrieb zurückkehren.');
    } else {
      note(report, 'Der Vergleich liest die Ergebnisse beider Lösungen, ohne Downloads auszulösen. Die bisherigen Container bleiben in Betrieb. Den Wechsel gibst du am Server frei.');
    }
    if (ports) note(report, 'Interne Ports · Indexer ' + ports.indexer + ' · SABnzbd ' + ports.sab + ' · Tidarr ' + ports.tidarr);
    if (counts && Object.keys(counts).length) {
      add(report, 'h3', 'Audioprüfungen');
      values([['In Ordnung', counts.ok ?? 0], ['Defekt', counts.defekt ?? 0], ['Unklar', counts.unklar ?? 0], ['Während der Prüfung geändert', counts.changed ?? 0]]);
    }
    if (comparison?.at) note(report, 'Vergleich vom ' + new Date(comparison.at * 1000).toLocaleString('de-DE'));
    for (const check of comparison?.checks || []) {
      const row = add(report, 'div', '', 'record');
      const title = add(row, 'strong', check.name + ' ');
      add(title, 'span', check.passed ? 'Bestanden' : 'Prüfung nötig', check.passed ? 'badge good' : 'badge warning');
      if (check.detail) note(row, check.detail);
    }
    if (busy) note(report, 'Mit „Status aktualisieren“ kannst du das Ergebnis abrufen.');
    if (mode !== 'live' && comparison?.state === 'match') {
      note(report, 'Die geprüften Ergebnisse stimmen überein. Für die Umstellung ist zusätzlich ein unabhängiger Vergleich auf dem Server erforderlich.');
    }
    compare.disabled = !available || mode !== 'shadow' || !data.config.enabled || busy;
    settings.hidden = false;
    settings.replaceChildren();
    add(settings, 'summary', mode === 'live' ? (data.tuning ? 'Einstellungen für den nächsten Neustart' : 'Quellen anzeigen') : 'Quellen und Vergleich einstellen');
    profile(data);
  }

  function profile({config, credentials, revision, mode, available, tuning}) {
    const form = add(settings, 'form');
    form.method = 'post';
    const locked = mode === 'live';
    const canTune = locked && available && !!tuning;
    function field(parent, key, label, type, attrs={}) {
      const caption = add(parent, 'label', label);
      const input = add(caption, 'input');
      input.type = type;
      input.disabled = locked;
      if (type === 'password') {
        input.autocomplete = 'new-password';
        input.placeholder = credentials[key] ? 'Gespeichert, zum Behalten leer lassen' : 'Noch nicht hinterlegt';
        input.minLength = 8;
        input.maxLength = 512;
      } else {
        input.value = config[key];
        input.required = true;
      }
      Object.assign(input, attrs);
      return input;
    }
    const toggle = add(form, 'label');
    const active = add(toggle, 'input');
    active.type = 'checkbox';
    active.checked = available && config.enabled;
    active.disabled = !available || locked;
    toggle.append(document.createTextNode(locked ? 'Lidarr-Quellen aktiv' : 'Quellenvergleich aktivieren'));
    if (!locked) note(form, 'Verwende die am Server freigegebenen Adressen mit Port, ohne Pfad oder Zugangsdaten.');
    const urls = add(form, 'div', '', 'schedule-fields');
    const lidarr = field(urls, 'lidarr_url', 'Lidarr-URL', 'url');
    const tidarr = field(urls, 'tidarr_url', 'Tidarr-URL', 'url');
    const sab = field(urls, 'sab_url', 'SABnzbd-URL', 'url');
    const keys = add(form, 'div', '', 'schedule-fields');
    const lidarrKey = field(keys, 'lidarr_key', 'Lidarr-API-Schlüssel', 'password');
    const tidarrKey = field(keys, 'tidarr_key', 'Tidarr-API-Schlüssel', 'password');
    const sabKey = field(keys, 'sab_key', 'SABnzbd-API-Schlüssel (optional)', 'password');
    note(form, 'Der SABnzbd-Schlüssel wird nur für den Vergleich mit SABnzbd benötigt.');
    if (!locked) note(form, 'Lass gespeicherte Schlüssel leer. Wenn du eine Zieladresse änderst, gib den zugehörigen Schlüssel erneut ein.');
    if (canTune) note(form, 'Änderungen werden erst beim nächsten Neustart wirksam. Das Vormerken startet den Dienst nicht neu.');
    const limits = add(form, 'div', '', 'schedule-fields');
    const country = field(limits, 'country', 'Tidarr-Ländercode', 'text', {maxLength:2, pattern:'[A-Za-z]{2}', placeholder:'DE'});
    const workers = field(limits, 'workers', 'Parallele Audioprüfungen', 'number', {min:1, max:4});
    const cooldown = field(limits, 'cooldown_hours', 'Wiederholungssperre in Stunden', 'number', {min:0, max:168});
    const interval = field(limits, 'interval', 'Vergleichsintervall in Sekunden', 'number', {min:0, max:86400});
    if (canTune) {
      for (const [input, name] of [[country,'country'], [workers,'workers'], [cooldown,'cooldown_hours']]) {
        input.disabled = false;
        input.value = tuning[name];
      }
      const apply = add(add(form, 'div', '', 'card-actions'), 'button', 'Für nächsten Neustart vormerken', 'primary');
      apply.type = 'submit';
      form.oninput = () => {
        edited = true;
        status('Die Änderungen sind noch nicht vorgemerkt.');
      };
      form.onsubmit = event => {
        event.preventDefault();
        if (pending || !form.reportValidity()) return;
        return send('tune', {revision, tuning:{
          revision:tuning.revision, country:country.value.trim().toUpperCase(),
          workers:Number(workers.value), cooldown_hours:Number(cooldown.value)
        }});
      };
      return;
    }
    if (locked) return;
    note(form, 'Für automatische Vergleiche sind 300 bis 86.400 Sekunden möglich. Ein Intervall von 0 erlaubt nur manuelle Vergleiche.');
    const save = add(add(form, 'div', '', 'card-actions'), 'button', 'Quellenprofil speichern', 'primary');
    save.type = 'submit';
    form.oninput = () => {
      edited = true;
      compare.disabled = true;
      status('Speichere die Änderungen vor dem nächsten Vergleich.');
    };
    form.onsubmit = event => {
      event.preventDefault();
      if (pending || !form.reportValidity()) return;
      const seconds = Number(interval.value);
      if (seconds > 0 && seconds < 300) return status('Wähle 0 oder mindestens 300 Sekunden.', true);
      const secrets = {lidarr_key:lidarrKey.value.trim(), tidarr_key:tidarrKey.value.trim(), sab_key:sabKey.value.trim()};
      const next = {
        enabled:active.checked, lidarr_url:lidarr.value.trim(), tidarr_url:tidarr.value.trim(), sab_url:sab.value.trim(),
        country:country.value.trim().toUpperCase(), workers:Number(workers.value), cooldown_hours:Number(cooldown.value), interval:seconds
      };
      for (const [target, label] of [['lidarr','Lidarr'], ['tidarr','Tidarr'], ['sab','SABnzbd']]) {
        const key = target + '_key', url = target + '_url';
        const changed = credentials[key] && next[url] !== config[url];
        const missing = !credentials[key] && next.enabled && target !== 'sab';
        if (!secrets[key] && (changed || missing)) {
          return status('Bitte gib den API-Schlüssel für ' + label + ' ein.', true);
        }
      }
      return send('save', {revision, config:next, secrets});
    };
  }

  async function send(action, payload={}) {
    if (pending) return;
    pending = true;
    const inputs = [...panel.querySelectorAll('input,button')].filter(el => !el.disabled);
    inputs.forEach(el => { el.disabled = true; });
    status('Bitte warten …');
    try {
      const result = await api('/api/lidarr29/' + action, payload);
      if (!panel.isConnected) return;
      render(result);
      if (action === 'tune') {
        status(result.tuning?.pending ? 'Änderungen für den nächsten Neustart vorgemerkt.' : 'Die Einstellungen entsprechen dem aktiven Stand.');
      } else status(action === 'save' ? 'Quellenprofil gespeichert.' : '');
    } catch (e) {
      status(e.message || 'Die Anfrage ist fehlgeschlagen.', true);
      inputs.forEach(el => { el.disabled = false; });
    } finally {
      refresh.disabled = false;
      pending = false;
    }
  }
  refresh.onclick = async () => {
    if (edited && !await confirmation('Änderungen verwerfen?', 'Der neue Status ersetzt deine ungespeicherten Eingaben.', 'Verwerfen')) return;
    return send('state');
  };
  compare.onclick = () => {
    if (!compare.disabled && !edited) return send('compare', {revision:current.revision});
  };
  panel.ontoggle = () => { if (panel.open && !current) return send('state'); };
};
