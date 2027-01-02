/* Keep credentials, previews and their approvals scoped to a single visit. */
(() => {
  'use strict';
  const names={minuspod:'MinusPod',rpodder:'rPodder'};
  const endpoint='/api/podcast27/';
  let visit=0;
  const current=id=>id===visit && state.authenticated && state.page==='podcasts';
  function reset() {
    visit++;
    $('podcast27')?.replaceChildren();
  }
  function add(parent,tag,text,cls) {
    const node=element(tag,cls,text);
    parent.append(node);
    return node;
  }
  function action(parent,label,fn,primary=false) {
    const node=add(parent,'button',label,primary?'primary':'secondary');
    node.type='button';
    node.onclick=fn;
    return node;
  }
  function tick(parent,label) {
    const row=add(parent,'label','','checkbox-label');
    const input=add(row,'input');
    input.type='checkbox';
    add(row,'span',label);
    return input;
  }
  function field(form,key,label,type,value='') {
    const input=add(add(form,'label',label),'input');
    Object.assign(input,{name:key,type,required:true,value,spellcheck:false,
      autocomplete:type==='password'?'new-password':'off'});
    return input;
  }
  function stats(parent,provider,data) {
    if(!data) return;
    const rows=provider==='minuspod'?
      [['Feeds',data.feeds],['Passende Feeds',data.matched],['Freigegeben',data.approved],['Konflikte',data.conflicts]]:
      [['Geräte',data.devices],['Abos',data.subscriptions],['Auch in PinePods',data.matched],
        ['Neue Höraktionen',data.changes],['Zugeordnet',data.identified],['Konflikte',data.conflicts],
        ['PinePods → rPodder',data.sent],['rPodder → PinePods',data.received],['Erfasst bis',data.cursor?formatDate(data.cursor):null]];
    const list=add(parent,'dl','','service26-values');
    for(const [key,value] of rows) {
      if(value==null) continue;
      const cell=add(list,'div');
      add(cell,'dt',key);
      add(cell,'dd',value);
    }
  }
  function differences(box,data) {
    const rows=data.differences;
    if(!Array.isArray(rows)) return;
    if(!rows.length) {
      if(data.uncertain71 || data.stats?.conflicts) return;
      add(box,'p',data.stats?.identified>0?'Keine Abweichungen bei den zugeordneten Höraktionen.':
        'Wartet auf eine neue, eindeutig zugeordnete Höraktion.','help');
      return;
    }
    const details=add(box,'details','','podcast-settings');
    add(details,'summary','Abweichende Hörstände ('+rows.length+')');
    const list=add(details,'ul','','service26-review');
    for(const row of rows) {
      const item=add(list,'li');
      add(item,'strong',row.title);
      add(item,'div','Books & Audio · '+row.local);
      add(item,'div','rPodder · '+row.remote);
    }
  }
  function proposals(box,preview,send) {
    const {candidates,conflicts,token}=preview;
    const panel=add(box,'div','','service26-approval');
    add(panel,'h3','Originalfeeds prüfen');
    add(panel,'p','Die Auswahl verbindet Feeds mit ihren Originalquellen in PinePods. Die Vorschau gilt zehn Minuten. Bestehende Freigaben bleiben erhalten.','help');
    if(conflicts.length) {
      const details=add(panel,'details','','podcast-settings');
      add(details,'summary','Nicht eindeutig ('+conflicts.length+')');
      const list=add(details,'ul','','service26-review');
      for(const row of conflicts) add(list,'li',row.title+' · '+row.reason);
    }
    if(!candidates.length || !token) {
      add(panel,'p','Keine neuen eindeutigen Zuordnungen verfügbar.','muted');
      return;
    }
    const all=tick(panel,'Alle eindeutigen Vorschläge auswählen');
    const list=add(panel,'ul','','service26-review');
    const inputs=candidates.map(row=>tick(add(list,'li'),row.title+' → '+row.host+(row.renew?' · Erneut bestätigen':'')));
    const selected=()=>candidates.filter((_,index)=>inputs[index].checked).map(row=>row.id);
    const submit=action(panel,'Auswahl freigeben',async()=>{
      const ids=selected();
      if(!ids.length || !panel.isConnected) return;
      if(await confirmation('Feed-Zuordnungen freigeben?',
        'Du übernimmst '+ids.length+' von '+candidates.length+' Zuordnungen für den Podcast-Abgleich. Prüfe bei jeder Serie die angezeigte Quelle.','Freigeben')){
        await send('approve',{token,ids,confirm:true});
      }
    },true);
    function count() {
      const total=selected().length;
      all.checked=total===inputs.length;
      all.indeterminate=total>0 && !all.checked;
      submit.disabled=!total;
      submit.textContent='Auswahl freigeben ('+total+')';
    }
    all.onchange=()=>{ for(const input of inputs) input.checked=all.checked; count(); };
    for(const input of inputs) input.onchange=count;
    count();
  }
  function settings(parent,provider,data,send) {
    const details=add(parent,'details','','podcast-settings');
    add(details,'summary',data.configured?'Verbindung bearbeiten':'Verbindung einrichten');
    const form=add(details,'form');
    form.autocomplete='off';
    const minus=provider==='minuspod';
    const url=field(form,'url','Server-URL','url',data.url||'');
    const extra=minus?field(form,'proxy_base','Öffentliche Basis-URL für RSS-Feeds','url',data.proxy_base||''):
      field(form,'username','Benutzername','text',data.username||'');
    const secret=field(form,'secret',minus?'API-Token':'rPodder-Passwort','password');
    const hint=add(form,'p','','help');
    const interval=field(form,'interval','Abrufintervall in Sekunden','number',data.interval??900);
    Object.assign(interval,{min:300,max:86400,step:1});
    let both;
    if(!minus) {
      both=tick(form,'Hörstände in beide Richtungen mit PinePods abgleichen');
      both.name='bidirectional';
      both.checked=data.bidirectional===true;
      add(form,'p','Beide Seiten beginnen mit ihrem aktuellen Stand. Bei der ersten Übertragung kann in rPodder das Gerät „books-audio“ entstehen. Ohne Häkchen prüft Books & Audio nur die Hörstände.','help');
    }
    const result=add(form,'div','','podcast27-test');
    result.setAttribute('role','status');
    const controls=add(form,'div','','card-actions');
    function edit() {
      result.className='podcast27-test';
      result.replaceChildren();
      const same=url.value.trim()===data.url && extra.value.trim()===data[extra.name];
      secret.required=!data.has_secret||!same;
      hint.textContent=!data.has_secret?'':same?'Leer lassen, um den gespeicherten Zugang weiterzuverwenden.':
        'Bitte den Zugang für das neue Ziel erneut eingeben.';
      hint.hidden=!hint.textContent;
    }
    async function submit(mode) {
      if(!form.isConnected || !form.reportValidity()) return;
      const body={url:url.value.trim(),[extra.name]:extra.value.trim(),secret:secret.value,interval:+interval.value};
      if(!minus) {
        body.bidirectional=both.checked;
        const newTarget=!data.enabled||!data.bidirectional||body.url!==data.url||body.username!==data.username||body.secret!=='';
        if(mode==='save' && both.checked && newTarget) {
          const resume=!data.enabled||!data.bidirectional||body.url!==data.url||body.username!==data.username;
          const preview=resume?
            'Der nächste Abruf erfasst beide Seiten als neuen Ausgangsstand. Frühere Beobachtungen ('+(data.observations72||0)+') und Änderungen aus der Pause werden nicht übertragen. Offene Schreibbestätigungen ('+(data.uncertain71||0)+') werden separat geprüft. ':
            'Der bestehende Vergleichsstand bleibt erhalten. ';
          if(!await confirmation('Beidseitigen Abgleich aktivieren?',preview+
            'Künftige Hörstände werden zwischen rPodder und PinePods in beide Richtungen übertragen. Über PinePods können diese Änderungen auch in anderen verbundenen Apps ankommen.',
            resume?'Mit neuem Ausgangsstand starten':'Beidseitig abgleichen')) return;
        }
      }
      return send(mode,body,result);
    }
    action(controls,'Verbindung testen',()=>submit('test'));
    const save=add(controls,'button',data.enabled?'Prüfen und speichern':'Prüfen und aktivieren','primary');
    save.type='submit';
    form.onsubmit=event=>{event.preventDefault();return submit('save');};
    form.oninput=edit;
    edit();
    if(!data.configured||window.BAhub74?.wants?.('companion'))queueMicrotask(()=>{
      if(!form.isConnected || !state.authenticated || state.page!=='podcasts')return;
      const draft=window.BAhub74?.take('companion',form,provider);
      if(data.configured||!draft?.url)return;
      url.value=draft.url;
      details.open=true;
      edit();
      url.focus();
    });
    return details;
  }
  function render(box,provider,data,id,notice='') {
    const name=names[provider],minus=provider==='minuspod';
    const both=!minus && data.enabled && data.bidirectional;
    const live=()=>current(id) && box.isConnected;
    box.replaceChildren();
    const head=add(box,'div','','panel-head');
    const title=add(head,'div');
    add(title,'p',minus?'ORIGINALFEEDS':'gPodder','eyebrow');
    add(title,'h2',name);
    const probe=!data.configured && !!data.url;
    const failed=data.error || (data.configured && data.healthy===false) || data.reachable74===false ||
      (data.enabled && data.authenticated74===false) ||
      (minus && (data.review72 || data.stats?.conflicts || data.stats?.matched===0));
    const flag=probe?(data.reachable74||data.healthy?'Erreichbar · Zugang fehlt':'Zugang fehlt'):
      failed?'Prüfung nötig':data.enabled?(minus?'Aktiv':data.bidirectional?'Beidseitig':'Nur lesen'):data.configured?'Inaktiv':'Nicht eingerichtet';
    head.append(badge(flag,failed||probe?'warning':data.enabled&&data.configured?'good':''));
    if(probe) add(box,'p','Die öffentliche Erreichbarkeitsprüfung bestätigt keine Anmeldung. Zugang einrichten und testen.','help');
    if(minus && data.stats?.matched===0) add(box,'p','Kein passender Feed. RSS-Basis, Podcastbibliothek und persönliche PinePods-Abos prüfen.','warning');
    add(box,'p',minus?'Gefilterte Feeds in Audiobookshelf ihren Originalen in PinePods zuordnen.':
      both?'Neue Hörstände zwischen PinePods und rPodder abgleichen. Gleichzeitige Änderungen und unklare Zuordnungen warten auf Prüfung.':
      'Abos mit PinePods vergleichen und neue Höraktionen prüfen. In den Einstellungen kannst du den beidseitigen Abgleich aktivieren.','muted');
    if(data.error) add(box,'p',data.error,'notice error').setAttribute('role','alert');
    if(minus && (data.review72||data.stats?.conflicts)) add(box,'p','Unter „Feeds zuordnen“ die aktuelle Kontozuordnung prüfen. Frühere Freigaben ohne Kontonachweis bleiben bis zur Bestätigung gesperrt.','help');
    if(data.checked) add(box,'p','Erreichbarkeit geprüft · '+formatDate(data.checked),'help');
    if(data.last) add(box,'p','Letzter Abruf · '+formatDate(data.last),'help');
    if(!minus && data.enabled && data.baseline72) add(box,'p','Neuer Ausgangsstand ausstehend. Bis zum vollständigen Vergleich bleiben Übertragungen gesperrt.','help');
    if(!minus && data.observations72) add(box,'p','Nur beobachtete Höraktionen · '+data.observations72+'. Bei einem Wechsel auf beidseitigen Abgleich gilt der dann aktuelle Stand.','help');
    if(!minus && (data.uncertain71 || data.stats?.conflicts)) add(box,'p',data.uncertain71?
      'Unbestätigte Übertragungen · '+data.uncertain71:'Offene Hörstandskonflikte · '+data.stats.conflicts,'notice error').setAttribute('role','alert');
    stats(box,provider,data.stats);
    if(!minus && data.enabled) differences(box,data);
    const message=add(box,'p',notice,'help');
    message.hidden=!notice;
    message.setAttribute('role','status');
    let sending=false;
    async function send(op,body={},testResult) {
      if(!live() || sending || !box.contains(head)) return;
      sending=true;
      const controls=[...box.querySelectorAll('input:enabled,button:enabled')];
      for(const control of controls) control.disabled=true;
      if(testResult) {
        testResult.className='podcast27-test';
        testResult.replaceChildren();
      }
      message.hidden=false;
      message.className='help';
      message.textContent='Anfrage läuft …';
      box.setAttribute('aria-busy','true');
      try {
        const response=await api(endpoint+op,{provider,...body});
        if(!live()) return;
        const result=response[provider];
        if(op==='test') {
          if(!result.tested||result.error) throw new Error(result.error||'Verbindung konnte nicht bestätigt werden.');
          message.hidden=true;
          add(testResult,'p',minus && result.stats?.matched===0?
            'Anmeldung bestätigt, aber kein passender Feed. Eingaben noch nicht gespeichert.':
            'Verbindung bestätigt. Die Eingaben sind noch nicht gespeichert.','help');
          stats(testResult,provider,result.stats);
          return;
        }
        const notices={approve:'Freigabe übernommen.',save:'Verbindung gespeichert.',disable:'Verbindung deaktiviert.'};
        if(!minus && data.enabled) notices.refresh=both?'Abgleich für den nächsten Durchlauf vorgemerkt.':
          'Prüfung für den nächsten Durchlauf vorgemerkt.';
        render(box,provider,result,id,notices[op]);
      } catch(error) {
        if(!live()) return;
        const target=testResult||message;
        if(testResult) message.hidden=true;
        target.className='notice error';
        target.textContent=error.message;
      } finally {
        sending=false;
        box.removeAttribute('aria-busy');
        for(const control of controls) control.disabled=false;
      }
    }
    const edit=settings(box,provider,data,send);
    if(data.enabled || probe) {
      const actions=add(box,'div','','card-actions');
      const label=probe?'Erreichbarkeit prüfen':minus?'Jetzt prüfen':both?'Abgleich vormerken':'Prüfung vormerken';
      action(actions,label,()=>send('refresh'));
      if(minus && data.enabled) action(actions,'Feeds zuordnen',()=>send('preview'),true);
      if(data.enabled) action(actions,'Deaktivieren',async()=>{
        if(await confirmation(name+' deaktivieren?',
          'Der automatische Abruf endet. Gespeicherte Einstellungen und vorhandene Zuordnungen bleiben erhalten.','Deaktivieren')){
          await send('disable',{confirm:true});
        }
      });
      if(minus && data.enabled && data.preview) proposals(box,data.preview,send);
      edit.ontoggle=()=>{
        actions.hidden=edit.open;
        const preview=box.querySelector('.service26-approval');
        if(preview) preview.hidden=edit.open;
      };
    }
  }
  async function open() {
    const id=++visit;
    if(!current(id)) return;
    const root=$('podcast27');
    root.replaceChildren();
    add(root,'p','Podcast-Verbindungen werden geladen …','muted').setAttribute('role','status');
    try {
      const result=await api(endpoint+'state',{});
      if(!current(id)) return;
      root.replaceChildren();
      const bo=result.bookorbit;
      const status=$('bookorbit66');
      if(status)status.textContent=(bo?'Server '+bo.version+' · '+(bo.native?'Native Podcastfunktion vorgesehen. Der Zugriff auf Episoden und Hörstände ist noch nicht bestätigt.':'Podcasts erfordern BookOrbit ab Version 4.0.0.'):'Kein aktueller Versionsnachweis. Podcasts erfordern BookOrbit ab Version 4.0.0.')+' Der Podcast-Abgleich mit BookOrbit bleibt deaktiviert.';
      for(const provider of Object.keys(names)) {
        const box=add(root,'section','','panel service26');
        box.setAttribute('aria-label',names[provider]);
        render(box,provider,result[provider],id);
      }
    } catch(error) {
      if(!current(id)) return;
      root.replaceChildren();
      const panel=add(root,'section','','panel');
      add(panel,'h2','MinusPod und rPodder');
      add(panel,'p',error.message,'notice error').setAttribute('role','alert');
      action(panel,'Erneut laden',()=>current(id)&&open());
    }
  }
  window.BApodcast27={reset,open};
})();
