/* Native LiveTV administration. Never load playlists, logos or upstream URLs here. */
(() => {
  'use strict';
  let epoch = 0;
  let busy = false;
  const root = () => document.getElementById('livetv26');
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, fn, primary = false) => {
    const item = el('button', text, primary ? 'primary' : 'secondary');
    item.type = 'button';
    item.onclick = fn;
    return item;
  };
  const check = (text, value, disabled = false) => {
    const label = el('label');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = value;
    input.disabled = disabled;
    label.append(input, document.createTextNode(text));
    return { label, input };
  };
  function reset() {
    epoch++;
    busy = false;
    root()?.removeAttribute('aria-busy');
    root()?.replaceChildren();
  }
  async function send(action, body = {}, consume = render) {
    if (busy || !root()) return;
    busy = true;
    const version = epoch;
    const shell = root();
    const old = shell.querySelector('[role=alert]');
    old?.remove();
    shell.setAttribute('aria-busy', 'true');
    const inactive = [...shell.querySelectorAll('button,input')].filter(e => !e.disabled);
    inactive.forEach(e => { e.disabled = true; });
    try {
      const result = await api('/api/livetv26/' + action, body);
      if (epoch === version) consume(result);
    } catch (e) {
      if (epoch !== version) return;
      const alert = el('p', e.message, 'notice error');
      alert.setAttribute('role','alert');
      shell.prepend(alert);
      alert.scrollIntoView({block:'nearest'});
    } finally {
      if (epoch === version) {
        shell.removeAttribute('aria-busy');
        inactive.forEach(e => { e.disabled = false; });
        busy = false;
      }
    }
  }
  function render(data) {
    const shell = root();
    const panel = el('section',undefined,'panel service26');
    const visit = epoch;
    const approved = data.approved;
    const preview = Boolean(data.ticket);
    const editable = preview || approved;
    const state = !data.hostEnabled ? 'Am Host deaktiviert' : !data.enabled ? 'Pausiert'
      : !approved ? 'Freigabe erforderlich' : data.online ? 'Im privaten Netz aktiv'
      : data.worker === 'blocked' ? 'Start gesperrt' : 'Warte auf den Dienst';
    const top = el('div',undefined,'panel-head');
    const title = el('div');
    title.append(el('p','LIVETV HD','eyebrow'),el('h2','Sender für Jellyfin'));
    top.append(title,badge(state,data.online && approved?'good':data.enabled?'warning':''));
    panel.append(top);
    if(data.streamFailures71) panel.append(el('p','Wiederholte Abruffehler bei '+data.streamFailures71+' Sendern. Der nächste erfolgreiche Abruf des betroffenen Senders bestätigt die Behebung.','notice error'));
    const actions = el('div',undefined,'card-actions');
    actions.append(button('Aktualisieren', () => send('status')));
    if (data.ready) actions.append(button('Senderliste prüfen', () => send('preview'), !editable));
    if (data.enabled) actions.append(button('Jetzt pausieren', async () => {
      if (await confirmation('LiveTV pausieren?', 'Die interne Senderliste und weitere HD-Abrufe werden angehalten. Die Auswahl bleibt gespeichert.', 'Pausieren') && epoch===visit) {
        return send('disable',{revision:data.revision});
      }
    }));
    if (!data.hostEnabled) {
      panel.append(el('p','Für den Betrieb muss der Host LiveTV im privaten Docker-Netz bereitstellen.','help'));
    }
    if (!data.ready) {
      panel.append(el('p','Die lokale Senderdatei fehlt oder ist ungültig. Bitte Einbindung, DNS-Namen und Port am Host prüfen.','notice'));
    } else {
      panel.append(el('p',data.rows.length+' Sender · '+data.count+' erlaubte Quellhosts. Die Liste stammt aus der schreibgeschützten Datei auf dem Host. Änderungen an den Quellen erfordern eine neue Freigabe.','help'));
      if (preview) panel.append(el('p','Die Datei ist gültig. Diese Vorschau hat keine Sender kontaktiert. Prüfe die Auswahl und bestätige anschließend die Freigabe.','notice'));
      else if (!approved) panel.append(el('p','Prüfe zuerst die aktuelle Senderliste. Bis zu deiner Freigabe bleiben die Quellen gesperrt.','notice'));
      if (data.online && approved) {
        panel.append(el('h3','Interne M3U-Adresse für Jellyfin'), el('code',data.playlist));
      }
    }
    panel.append(actions);
    shell.replaceChildren(panel);
    if (!data.ready) return;
    const settings = el('section',undefined,'panel service26');
    const fields = el('div',undefined,'fields');
    const enabled = check('HD-Auswahl im privaten Netz aktivieren',data.enabled && data.hostEnabled,!editable || !data.hostEnabled);
    const numeric = (title,key,min,max) => {
      const input = el('input');
      input.type='number'; input.min=min; input.max=max; input.step=1;
      input.value=data[key]; input.required=true; input.disabled=!editable;
      const label=el('label',title);
      label.append(input);
      fields.append(label);
      return input;
    };
    const cache = numeric('Cache in Sekunden (5–300)','cache',5,300);
    const stale = numeric('Max. Alter bei Ausfall (0–900 s)','stale',0,900);
    const timeout = numeric('Zeitlimit pro Abruf (2–30 s)','timeout',2,30);
    settings.append(el('h2','Abrufe'), fields, enabled.label,
      el('p','Bei einer Störung darf die letzte gültige Liste bis zum eingestellten Höchstalter verwendet werden. 0 schaltet diese Reserve aus. Die Wiedergabe ruft die Medien direkt beim Sender ab.','help'));
    const box = el('section',undefined,'panel service26');
    const rows = el('div');
    const inputs = new Map();
    const count = el('h2');
    const recount = () => { count.textContent='Sender · '+[...inputs.values()].filter(i=>i.checked).length+' von '+data.rows.length+' ausgewählt'; };
    const filter = el('input');
    filter.type = 'search';
    filter.placeholder='Sender, Nummer oder EPG-ID suchen';
    filter.setAttribute('aria-label', filter.placeholder);
    filter.oninput=() => [...rows.children].forEach(row => {
      row.hidden=!row.dataset.q.includes(filter.value.trim().toLowerCase());
    });
    const options = el('div',undefined,'card-actions');
    if (editable) for (const [label,selected] of [['Sichtbare auswählen',true],['Sichtbare abwählen',false]]) {
      options.append(button(label,()=> {
        for (const row of rows.children) if (!row.hidden) row.querySelector('input').checked=selected;
        recount();
      }));
    }
    box.append(count,filter,options,rows);
    for (const channel of data.rows) {
      const row = el('div',undefined,'record');
      row.dataset.q=[channel.name,channel.channel_number,channel.epg_id,channel.slug].join(' ').toLowerCase();
      const item=check(channel.channel_number+' · '+channel.name,channel.selected,!editable);
      item.input.onchange=recount;
      inputs.set(channel.slug,item.input);
      row.append(item.label,el('p',channel.expected_height+'p · EPG '+channel.epg_id+' · /channels/'+channel.slug+'.m3u8','help'));
      if (data.online && approved && channel.selected) {
        const result=el('span',undefined,'help');
        result.setAttribute('role','status');
        const controls=el('div',undefined,'card-actions');
        controls.append(button('HD-Quelle testen',async () => {
          result.textContent='Masterliste wird geprüft …';
          let ok=false;
          await send('check',{revision:data.revision,slug:channel.slug},r=>{
            ok=true;
            result.textContent=r.width+' × '+r.height+' · AVC · '+(r.matches?'wie erwartet':'abweichende Höhe');
          });
          if (!ok) result.textContent='Prüfung fehlgeschlagen';
        }),result);
        row.append(controls);
      }
      rows.append(row);
    }
    recount();
    if (editable) {
      const msg=el('p',undefined,'help');
      msg.setAttribute('role','status');
      const apply=button(preview?'Auswahl freigeben und übernehmen':'Einstellungen speichern',async ()=> {
        if (![cache,stale,timeout].every(input=>input.reportValidity())) return;
        const selected=[...inputs].filter(([,i])=>i.checked).map(([slug])=>slug);
        if (!selected.length) { msg.textContent='Wähle mindestens einen Sender aus.'; return; }
        if (+stale.value!==0 && +stale.value<+cache.value) { msg.textContent='Das maximale Alter muss mindestens der Cache-Dauer entsprechen oder 0 sein.'; return; }
        const action=enabled.input.checked?'aktivieren':'pausieren';
        if (!await confirmation('LiveTV '+action+'?', selected.length+' Sender übernehmen und LiveTV '+action+'. Die Senderdatei auf dem Host bleibt unverändert.', 'Übernehmen') || epoch!==visit) return;
        const payload={revision:data.revision,selected,enabled:enabled.input.checked,cache:+cache.value,stale:+stale.value,timeout:+timeout.value};
        if (preview) payload.ticket=data.ticket;
        return send(preview?'apply':'configure',payload);
      },true);
      settings.append(apply,msg);
    }
    shell.append(settings,box);
  }
  window.BAlivetv26 = {
    open(){ reset(); return send('status'); },
    reset
  };
})();
