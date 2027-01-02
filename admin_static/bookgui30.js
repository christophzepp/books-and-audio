/* A single saved profile drives both the connection check and the search preview. */
window.BAbookgui30 = function(root, current) {
  'use strict';
  const base = '/api/book-sources30';
  const names = {listenarr:'Listenarr', chaptarr:'Chaptarr', readarr:'Readarr',
    bookshelf:'Bookshelf', prowlarr:'Prowlarr', shelfmark:'Shelfmark',
    readmeabook:'ReadMeABook', bookorbit:'BookOrbit'};
  const qualities = {best:'Beste verfügbare Qualität (Lossless)', lossless:'Lossless'};
  const modes = {off:'Ausgeschaltet', preview:'Nur Vorschau', live:'Livebetrieb'};
  const mode = p => !p.enabled ? 'off' : p.live ? 'live' : 'preview';
  const add = (parent, tag, label='', cls='') => {
    const node = document.createElement(tag);
    node.textContent = label;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  };
  const hint = (parent, label) => add(parent, 'p', label, 'help');
  const grid = parent => add(parent, 'div', '', 'schedule-fields');
  const button = (parent, label, submit=false) => {
    const node = add(parent, 'button', label, submit ? 'primary' : 'secondary');
    node.type = submit ? 'submit' : 'button';
    return node;
  };
  const field = (parent, label, value, attrs={}) => Object.assign(
    add(add(parent, 'label', label), 'input'), {type:'text', autocomplete:'off', value, ...attrs});
  function choices(parent, label, options, value) {
    const input = add(add(parent, 'label', label), 'select');
    for (const [k,v] of Object.entries(options)) add(input, 'option', v).value = k;
    input.value = value;
    input.required = true;
    return input;
  }
  function toggle(parent, label, checked) {
    const row = add(parent, 'label');
    const box = add(row, 'input');
    box.type = 'checkbox';
    box.checked = !!checked;
    add(row, 'span', label);
    return box;
  }
  const panel = add(root, 'details', '', 'panel podcast-settings service26');
  add(panel, 'summary', 'Quellen & Indexer');
  const body = add(panel, 'div');
  const message = add(panel, 'p');
  message.setAttribute('role','status');
  const retry = button(panel, 'Erneut laden');
  retry.hidden = true;
  let data, service, busy=false, dirty=false;
  function notice(text='', error=false) {
    message.textContent = text;
    message.className = error ? 'notice error' : 'help';
    message.hidden = !text;
  }

  async function send(action='', extra={}) {
    if (busy || !current()) return;
    busy = true;
    const active = [...panel.querySelectorAll('input,button,select,textarea')].filter(el=>!el.disabled);
    active.forEach(el=>{el.disabled=true;});
    notice(action==='search' ? 'Tidarr wird durchsucht …' : 'Bitte warten …');
    try {
      const result = await api(base + (action ? '/' + action : ''),
        action ? {revision:data.revision, service, ...extra} : undefined);
      if (!current()) return;
      if (action==='test') {
        notice(result.message || (result.ok ? 'Verbindung geprüft.' : 'Verbindung fehlgeschlagen.'), !result.ok);
      } else if (action==='search') {
        notice();
        return result.results;
      } else {
        data = result;
        retry.hidden = true;
        render();
        notice(action==='save' ? 'Profil für '+names[service]+' gespeichert.' : '');
      }
    } catch (e) {
      if (!current()) return;
      retry.hidden = !!data;
      notice(e.message || 'Anfrage fehlgeschlagen.', true);
    } finally {
      busy = false;
      active.forEach(el=>{el.disabled=false;});
    }
  }

  function render() {
    body.replaceChildren();
    dirty = false;
    notice();
    const {profiles, endpoints, credentials, available, live_allowed} = data;
    const options = {};
    for (const [id,label] of Object.entries(names)) {
      if (!profiles[id]) continue;
      const tag = mode(profiles[id]);
      const pending = tag==='live' && (!available || !live_allowed);
      options[id] = label+' · '+(pending ? 'Livebetrieb vorgemerkt' : modes[tag])
        +(data.search72?.[id]?.failures ? ' · Suchfehler' : '');
    }
    if (!options[service]) service = Object.keys(options)[0];
    const p = profiles[service], lookupStatus = data.search72?.[service];
    if (p.enabled && available && data.healthy72===false) add(body,'p','Buchquellen · Lebenszeichen fehlt.','warning');
    if (lookupStatus?.last) add(body,'p', 'Letzte Suche · '+new Date(lookupStatus.last*1000).toLocaleString('de-DE')+
      (lookupStatus.failures ? ' · HTTP '+lookupStatus.code+' · '+lookupStatus.failures+' Fehlversuche in Folge' : ' · erfolgreich')+
      (lookupStatus.failures && lookupStatus.last_ok?' · Zuletzt erfolgreich '+new Date(lookupStatus.last_ok*1000).toLocaleString('de-DE'):'')+
      (lookupStatus.retry_at*1000>Date.now()?' · Erneut ab '+new Date(lookupStatus.retry_at*1000).toLocaleString('de-DE'):''),
      lookupStatus.failures?'warning':'help');
    const top = add(body, 'div', '', 'card-actions');
    const pick = choices(top, 'Buchdienst', options, service);
    const refresh = button(top, 'Profile neu laden');
    const discard = () => !dirty || confirmation('Änderungen verwerfen?',
      'Die ungespeicherten Eingaben für '+names[service]+' gehen verloren.', 'Verwerfen');
    pick.onchange = async () => {
      const next = pick.value;
      pick.value = service;
      if (busy || !await discard() || !current()) return;
      service = next;
      render();
    };
    refresh.onclick = async () => { if (!busy && await discard()) return send(); };
    if (!available) hint(body, 'Die Quellen sind auf dem Server nicht verfügbar. Du kannst die Profile vorbereiten.');
    else if (!live_allowed) hint(body, 'Der Server erlaubt bisher nur die Vorschau. Einstellungen für den Livebetrieb kannst du vormerken.');
    if (!p) return hint(body, 'Der Server hat keine Dienstprofile geliefert.');
    const urls = endpoints[service];
    const bookorbit = service==='bookorbit';
    const sabUrl = bookorbit ? urls.sab?.replace(/\/api\/?$/, '') : urls.sab;
    const info = add(body, 'dl', '', 'service26-values');
    for (const [label,url] of [['Newznab-Indexer',urls.indexer],[bookorbit ? 'SABnzbd-Basisadresse' : 'SABnzbd-Schnittstelle',sabUrl]]) {
      if (!url) continue;
      const cell = add(info, 'div');
      add(cell, 'dt', label);
      add(add(cell, 'dd'), 'code', url);
    }
    hint(body, 'Tidarr liefert Hörbücher und Hörspiele. Verwende für jeden Dienst einen eigenen API-Schlüssel. Die Zugänge zu Tidarr und SABnzbd verwaltest du unter Musik → Lidarr-Quellen.');
    if (bookorbit) {
      hint(body, 'BookOrbit 3.13 ordnet einem Indexer keinen festen Download-Client zu. Bei mehreren NZB-Clients nur die Vorschau verwenden, solange die automatische Übernahme aktiv ist. Sonst kann ein Tidarr-Auftrag beim falschen Client landen.');
      const help = add(body, 'details', '', 'podcast-settings');
      add(help, 'summary', 'In BookOrbit einrichten');
      const steps = add(help, 'ol');
      add(steps, 'li', 'Unter Server → Anfragen eine Newznab-Quelle anlegen. Nur Hörbücher mit Kategorie 3030 auswählen und die ISBN-Suche ausschalten.');
      const category = p.sab_enabled ? p.sab_category : p.category;
      add(steps, 'li', 'Die SABnzbd-Basisadresse ohne abschließendes /api eintragen. Verwende für die Kategorie und die Hörbuchkategorie „'+category+'“.');
      add(steps, 'li', 'Für beide Verbindungen denselben BookOrbit-Profilschlüssel hinterlegen. Private Adressen nur für die internen Ziele erlauben.');
      add(steps, 'li', 'Den Tidarr-Pfad im Container als Pfadzuordnung hinterlegen. Automatisches Löschen ausgeschaltet lassen und beide Verbindungen testen.');
      add(steps, 'li', 'Bei jedem Tidarr-Auftrag den Books & Audio-Client manuell auswählen. Ist die Auswahl nicht möglich, den Auftrag abbrechen.');
    }
    const settings = add(body, 'details', '', 'podcast-settings');
    add(settings, 'summary', 'Profil für '+names[service]+' bearbeiten');
    settings.open = !p.enabled;
    const form = add(settings, 'form');
    form.method = 'post';
    form.autocomplete = 'off';
    const access = grid(form);
    const operation = choices(access, 'Betrieb', modes, mode(p));
    const key = field(access, 'API-Schlüssel für '+names[service], '', {
      type:'password', autocomplete:'new-password', pattern:'[A-Za-z0-9_\\-]{20,128}',
      minLength:20, maxLength:128, spellcheck:false,
      placeholder:credentials[service] ? 'Zum Behalten leer lassen' : 'Noch kein Schlüssel gespeichert'
    });
    hint(form, 'Verwende 20 bis 128 Zeichen aus Buchstaben, Ziffern, Bindestrich und Unterstrich.');
    const filters = grid(form);
    const books = toggle(filters, 'Hörbücher', p.audiobooks);
    const dramas = toggle(filters, 'Hörspiele', p.dramas);
    const unabridged = toggle(filters, 'Ungekürzte Fassungen bevorzugen', p.unabridged);
    const rules = grid(form);
    const language = field(rules, 'Sprache (leer für alle)', p.language, {
      pattern:'[A-Za-z]{2}', maxLength:2, placeholder:'de'
    });
    const quality = choices(rules, 'Audioqualität', qualities, p.quality);
    const series = add(add(form, 'label', 'Freigegebene Hörspielreihen (eine pro Zeile, leer für alle)'), 'textarea');
    series.rows = 3;
    series.value = p.approved_series.join('\n');
    const timing = grid(form);
    const number = {type:'number', min:0, step:1, required:true};
    const interval = field(timing, 'Suchergebnisse zwischenspeichern (Sekunden)', p.interval, {...number,max:86400});
    const cooldown = field(timing, 'Wiederholungssperre (Stunden)', p.cooldown_hours, {...number,max:168});
    const routing = grid(form);
    const slug = {required:true,maxLength:48,pattern:'[a-z0-9_\\-]{1,48}'};
    const category = field(routing, 'Tidarr-Kategorie', p.category, slug);
    const path = field(routing, 'Tidarr-Pfad im Buchdienst', p.tidarr_path, {required:true,maxLength:256,placeholder:'/downloads'});
    const sabCategory = field(routing, 'SABnzbd-Kategorie', p.sab_category ?? service, slug);
    const sab = toggle(form, 'Reguläre SABnzbd-Aufträge weiterleiten', p.sab_enabled);
    button(add(form, 'div', '', 'card-actions'), 'Profil speichern', true);

    const search = add(body, 'form', '', 'record');
    search.method = 'post';
    add(search, 'h3', 'Suchvorschau');
    hint(search, 'Die Vorschau nutzt das gespeicherte Profil und startet keinen Download.');
    const query = field(search, 'Titel, Autor, Reihe oder TIDAL-Albumadresse', '', {type:'search', required:true, maxLength:256});
    const controls = add(search, 'div', '', 'card-actions');
    const preview = button(controls, 'Treffer prüfen', true);
    const test = button(controls, 'Verbindung prüfen');
    const results = add(search, 'div');
    results.setAttribute('aria-live','polite');
    test.disabled = preview.disabled = !available;
    test.onclick = () => {
      if (!test.disabled && !dirty) return send('test');
    };
    query.oninput = () => results.replaceChildren();
    search.onsubmit = async event => {
      event.preventDefault();
      if (busy || dirty || preview.disabled || !search.reportValidity()) return;
      results.replaceChildren();
      if (!query.value.trim()) return notice('Bitte gib einen Suchbegriff ein.', true);
      const rows = await send('search', {query:query.value.trim()});
      if (!current() || !rows) return;
      if (!rows.length) return hint(results, 'Keine Treffer für diese Suche.');
      add(results, 'h3', rows.length+' Treffer · '+rows.filter(row=>row.accepted).length+' passend');
      const list = add(results, 'ul', '', 'service26-review');
      for (const row of rows) {
        const item = add(list, 'li');
        add(item, 'strong', row.title+' ');
        add(item, 'span', row.accepted ? 'Passend' : 'Zur Prüfung', row.accepted ? 'badge good' : 'badge warning');
        if (row.artist) add(item, 'div', row.artist);
        if (row.reason) add(item, 'div', row.reason);
      }
    };

    form.oninput = () => {
      dirty = true;
      results.replaceChildren();
      preview.disabled = test.disabled = true;
      notice('Speichere die Änderungen vor der nächsten Prüfung.');
    };
    form.onsubmit = async event => {
      event.preventDefault();
      if (busy || !current() || !form.reportValidity()) return;
      const enabled = operation.value!=='off';
      const live = operation.value==='live';
      if (enabled && !credentials[service] && !key.value) return notice('Gib zum Aktivieren einen API-Schlüssel ein.', true);
      if (!books.checked && !dramas.checked) return notice('Wähle mindestens eine Art von Hörmedien.', true);
      const titles = series.value.split('\n').map(s=>s.trim()).filter(Boolean);
      if (titles.length>128 || titles.some(s=>s.length>128)) return notice('Maximal 128 Reihen mit jeweils bis zu 128 Zeichen sind möglich.', true);
      const folder = path.value.trim();
      if (!/^\/[A-Za-z0-9_./-]+$/.test(folder) || folder.endsWith('/') || folder.includes('//') || /\/\.{1,2}(\/|$)/.test(folder)) {
        return notice('Gib einen absoluten Pfad wie /downloads ohne abschließenden Schrägstrich ein.', true);
      }
      const profile = {enabled, live, language:language.value.trim().toLowerCase(), quality:quality.value,
        unabridged:unabridged.checked, audiobooks:books.checked, dramas:dramas.checked, approved_series:titles,
        interval:Number(interval.value), cooldown_hours:Number(cooldown.value), category:category.value,
        tidarr_path:folder, sab_enabled:sab.checked, sab_category:sabCategory.value};
      if ((live || p.live) && !await confirmation('Profil für '+names[service]+' ändern?',
        'Die Einstellungen bestimmen, welche Aufträge Books & Audio für diesen Dienst annimmt. Im Livebetrieb können Änderungen die laufende Vermittlung beeinflussen.',
        'Profil speichern')) return;
      return send('save', {profile,key:key.value});
    };
  }
  retry.onclick = () => send();
  panel.ontoggle = () => { if (panel.open && !data) return send(); };
};
