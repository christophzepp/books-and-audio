/* CardAndCalSyncer standard accounts in the Books & Audio shell. No browser storage. */
(() => {
  'use strict';
  let generation = 0, timer;
  const services = {calendar:'Kalender',contacts:'Kontakte'};
  const directions = {a_to_b:'A → B · Quelle A schützen',b_to_a:'B → A · Quelle B schützen',both:'Beide Richtungen'};
  const conflicts = {ask:'Zur Prüfung zurückstellen','a wins':'A nach Freigabe bevorzugen','b wins':'B nach Freigabe bevorzugen'};
  const schedules = {off:'Ausgeschaltet',check:'Nur Einträge zählen',append:'Nur neue Einträge ergänzen',sync:'Ergänzen und eindeutige Änderungen übertragen'};
  const ops = {count:'Bestandsprüfung',preview:'Vorschau',apply:'Abgleich',discover:'Sammlungen abrufen',create:'Sammlung anlegen',scheduled:'Zeitplan',exchange:'Google verbinden'};
  const fields = {drift:'Differenz',equal:'Übereinstimmend',missing:'Einseitig entfernt',conflict:'Konflikt',protected:'Schreibschutz',etag:'Unklare Version',manual:'Manuell prüfen',invitation:'Einladung prüfen',create_a:'Neu in A',create_b:'Neu in B',update_a:'Änderung in A',update_b:'Änderung in B'};
  function add(parent,tag,text='',cls='') {
    const n=document.createElement(tag);
    if(cls) n.className=cls;
    if(text) n.textContent=text;
    parent.append(n);
    return n;
  }
  function panel(root,title) {
    const box=add(root,'section','','panel service26');
    add(box,'h2',title);
    return box;
  }
  const help=(p,t)=>add(p,'p',t,'help');
  const buttons=p=>add(p,'div','','card-actions');
  const grid=p=>add(p,'div','','fields');
  function button(parent,title,fn,primary=false) {
    const b=add(parent,'button',title,primary?'primary':'secondary');
    b.type='button';
    b.onclick=fn;
    return b;
  }
  function input(parent,title,type='text',value='') {
    const label=add(parent,'label',title);
    const field=add(label,'input');
    field.type=type;
    field.autocomplete=type==='password'?'new-password':'off';
    field.value=value;
    return field;
  }
  function options(field,pairs) {
    field.replaceChildren();
    for(const [key,name] of Object.entries(pairs)) add(field,'option',name).value=key;
  }
  function choice(parent,title,pairs,selected) {
    const field=add(add(parent,'label',title),'select');
    options(field,pairs);
    if(selected!==undefined) field.value=selected;
    return field;
  }
  function fold(parent,title) {
    const item=add(parent,'details','','record');
    add(item,'summary',title);
    return item;
  }
  function accounts(root,d,send) {
    const section=panel(root,'DAV-Konten');
    help(section,'Ein Konto speichern, die Sammlungen abrufen und danach ein Paar zuordnen. Inaktive Paare starten keinen Abgleich.');
    for(const a of d.accounts) {
      const row=add(section,'div','','record');
      add(row,'h3',a.name);
      focus71(row,a.id);
      const actions=buttons(row);
      if(!a.connected) {
        button(actions,'Google-Anmeldung vorbereiten',()=>send('oauth',{id:a.id}));
        if(d.authorizeFor===a.id && d.authorize && d.authorize.startsWith('https://accounts.google.com/o/oauth2/v2/auth?')) {
          const link=add(actions,'a','Google-Anmeldung öffnen');
          link.href=d.authorize;
          link.target='_blank';
          link.rel='noopener noreferrer';
        }
        help(row,'Google-Desktop-Client verwenden. Nach Zustimmung die vollständige Rückleitungsadresse aus der Adressleiste kopieren. Der lokale Anschluss 53699 bleibt geschlossen. Die Seite selbst kann daher einen Verbindungsfehler anzeigen.');
        const callback=input(row,'Vollständige Rückleitungsadresse','password');
        button(buttons(row),'Antwort prüfen',()=>send('exchange',{id:a.id,redirect:callback.value}));
      } else {
        for(const s of a.services) {
          const list=Object.values(a.found[s]||{});
          button(actions,services[s]+' abrufen',()=>send('discover',{id:a.id,service:s}));
          if(a.found[s]) help(row,services[s]+' · '+list.length+' gefunden · '+list.join(' · '));
        }
        if(a.kind!=='google') {
          const box=fold(row,'Leere Sammlung beim Anbieter anlegen');
          const line=grid(box);
          const service=choice(line,'Art',Object.fromEntries(a.services.map(k=>[k,services[k]])));
          const name=input(line,'Name der neuen Sammlung');
          button(buttons(box),'Sammlung anlegen',()=>{
            if(name.value.trim() && confirm('Bei '+a.name+' die neue Sammlung „'+name.value.trim()+'“ anlegen?')) {
              send('create',{id:a.id,service:service.value,name:name.value.trim(),confirm:true});
            }
          });
        }
      }
      button(actions,'Lokal entfernen',()=>{
        if(confirm('Die Verbindung „'+a.name+'“ aus Books & Audio entfernen? Beim Anbieter bleiben alle Daten bestehen.'))
          send('remove',{type:'accounts',id:a.id,confirm:true});
      });
    }
    const form=fold(section,'Konto hinzufügen');
    if(!d.accounts.length) form.open=true;
    const line=grid(form);
    const name=input(line,'Kontoname');
    const kind=choice(line,'Anbieter',{caldav:'CalDAV / CardDAV · z. B. Nextcloud',icloud:'iCloud',google:'Google'});
    const values=add(form,'div');
    function change(){
      values.replaceChildren();
      const google=kind.value==='google';
      help(values,google?'Desktop-Client für Kalender und Kontakte einrichten. Ein vorhandenes Aktualisierungstoken ist optional.':'Ein eigenes App-Passwort verwenden. Der Betreiber gibt die zulässigen HTTPS-Hosts über BA_DAV26_HOSTS frei.');
      const line=grid(values), entries={};
      const labels=google?{client_id:'Client-ID',client_secret:'Client-Geheimnis',refresh_token:'Aktualisierungstoken (optional)'}:{username:'Benutzername',password:'App-Passwort'};
      if(kind.value==='caldav') Object.assign(labels,{cal_url:'CalDAV-Adresse',card_url:'CardDAV-Adresse'});
      for(const [k,v] of Object.entries(labels)) entries[k]=input(line,v,k==='username'?'text':k.endsWith('_url')?'url':'password');
      button(buttons(values),'Konto speichern',()=>{
        const fields=Object.fromEntries(Object.entries(entries).map(([k,v])=>[k,v.value]));
        send('account',{...fields,kind:kind.value,name:name.value.trim()});
      },true);
    }
    kind.onchange=change;
    change();
  }
  function focus71(row,id){
    if(!id||window.BAdavFocus71!==id)return;
    delete window.BAdavFocus71;
    row.tabIndex=-1;
    row.dataset.focus71='1';
    queueMicrotask(()=>{if(row.isConnected){row.focus();row.scrollIntoView?.({block:'center'});}});
  }
  function pairs(root,d,send) {
    const section=panel(root,'Kalender und Adressbücher verbinden');
    const account=id=>d.accounts.find(x=>x.id===id)?.name||'Konto fehlt';
    const pairForm=(node,p)=>{
      const line=grid(node);
      const title=input(line,'Name des Paars','text',p?.name||'');
      const collection=p?.collections[0];
      const service=choice(line,'Art',services,p?.service);
      const a=choice(line,'Sammlung A',{});
      const b=choice(line,'Sammlung B',{});
      function choices(){
        const entries=[];
        for(const x of d.accounts) for(const [id,title] of Object.entries(x.found[service.value]||{}))
          entries.push([x.id+'/'+id,x.name+' · '+title]);
        options(a,Object.fromEntries(entries));
        options(b,Object.fromEntries(entries));
        if(p) {
          a.value=p.a+'/'+collection[1];
          b.value=p.b+'/'+collection[2];
          a.disabled=b.disabled=service.disabled=true;
        } else if(entries.length>1) {
          const firstOther=entries.findIndex(([key])=>key.split('/')[0]!==entries[0][0].split('/')[0]);
          b.selectedIndex=firstOther<0?1:firstOther;
        }
      }
      service.onchange=choices;
      choices();
      const dir=choice(line,'Richtung',directions,collection?.[3]);
      const conflict=choice(line,'Bei zwei unterschiedlichen Fassungen',conflicts,collection?.[4]);
      help(node,'Bevorzugte Fassungen gelten nur für manuell bestätigte Übertragungen. Nach Änderungen ist der Zeitplan ausgeschaltet.');
      button(buttons(node),'Paar speichern',()=>{
        const [left,ca]=a.value.split('/'), [right,cb]=b.value.split('/');
        send('pair',{id:p?.id||'',name:title.value.trim(),a:left,b:right,ca,cb,service:service.value,direction:dir.value,conflict:conflict.value});
      });
    };
    for(const p of d.pairs) {
      const row=add(section,'div','','record');
      focus71(row,p.id);
      add(row,'h3',p.name+' · '+services[p.service]);
      help(row,'A · '+account(p.a)+' / '+p.labels[0]+'   ·   B · '+account(p.b)+' / '+p.labels[1]);
      help(row,directions[p.collections[0][3]]+' · '+conflicts[p.collections[0][4]]);
      const bar=buttons(row);
      button(bar,'Einträge zählen',()=>send('count',{id:p.id}));
      button(bar,'Vorschau prüfen',()=>send('preview',{id:p.id}),true);
      button(bar,'Paar entfernen',()=>{
        if(confirm('Lokale Zuordnung und Vergleichsbasis entfernen? Kalender und Adressbücher bleiben erhalten.')) send('remove',{id:p.id,type:'pairs',confirm:true});
      });
      const timing=fold(row,'Zeitplan · '+schedules[p.schedule]+(p.next?' · '+formatDate(p.next):''));
      const line=grid(timing);
      const schedule=choice(line,'Automatik',schedules,p.schedule);
      const seconds=input(line,'Abstand in Sekunden','number',p.interval);
      seconds.min='300';seconds.max='604800';
      if(!p.reviewed) help(timing,'Für automatische Übertragungen zuerst eine Vorschau prüfen und den ersten Abgleich bestätigen.');
      button(buttons(timing),'Zeitplan speichern',()=>{
        if(schedule.value==='off'||confirm('„'+p.name+'“ nach Zeitplan ausführen? '+schedules[schedule.value]+' alle '+seconds.value+' Sekunden.'))
          send('schedule',{id:p.id,schedule:schedule.value,interval:Number(seconds.value),confirm:true});
      });
      pairForm(fold(row,'Richtung und Konfliktregel ändern'),p);
    }
    if(d.accounts.length>=2) pairForm(fold(section,'Paar hinzufügen'));
    else help(section,'Mindestens zwei Konten mit abgerufenen Sammlungen erforderlich.');
  }
  function recent(parent,d,send) {
    const row=d.last;
    if(!row)return;
    const section=panel(parent,ops[row.action]+' · '+row.name);
    help(section,formatDate(row.at));
    if(!row.ok) add(section,'p',row.message,'notice error');
    if(row.discovered!=null) help(section,row.discovered+' Sammlungen gefunden.');
    if(row.count_only) help(section,'Es wurden nur Anzahl und Version der Einträge geprüft. Inhaltliche Änderungen zeigt die Vorschau.');
    if(row.counts) {
      add(section,'p','A · '+row.a+' Einträge   ·   B · '+row.b+' Einträge   ·   '+row.planned+' Änderungen ermittelt   ·   '+row.applied+' übertragen');
      help(section,Object.entries(row.counts).map(([k,v])=>(fields[k]||k)+' '+v).join(' · '));
      if(row.examples?.length) {
        const sample=fold(section,'Beispiele und Prüffälle (bis zu 50)');
        for(const ex of row.examples) help(sample,[fields[ex.action],ex.title,ex.date].filter(Boolean).join(' · '));
      }
      if(row.token) {
        help(section,'Gültig bis '+formatDate(row.expires)+'. Pro Freigabe höchstens 50 Änderungen. Unklare Konflikte und Einladungen bleiben offen.');
        const label=add(section,'label','','checkbox-label');
        const approved=add(label,'input');
        approved.type='checkbox';
        add(label,'span','Ich habe die Angaben und Sicherungen geprüft und bestätige diese Auswahl.');
        const go=button(buttons(section),row.planned?'Abgleich freigeben':'Vergleichsbasis bestätigen',()=>{if(approved.checked)send('apply',{id:row.pair,token:row.token,confirm:true});},true);
        go.disabled=true;
        approved.onchange=()=>{go.disabled=!approved.checked;};
      }
    }
  }
  function render(root,d,send){
    root.replaceChildren();
    const box=panel(root,'CardAndCalSyncer · Standardmodus');
    help(box,!d.available?'Für eigene Konten BA_DAV26=1 im gemeinsamen Stack setzen.':d.running?'Bereit. Fehlende Einträge werden weder gelöscht noch ungeprüft wiederhergestellt.':'Der Steuerprozess meldet sich noch nicht. Bitte den Stack prüfen.');
    button(buttons(box),'Status aktualisieren',()=>send('status'));
    if(!d.available)return;
    if(d.job){
      add(box,'p',ops[d.job.action]+' · '+(d.job.state==='queued'?'Wartet':'In Arbeit'),'notice');
      button(buttons(box),'Auftrag anhalten',()=>send('cancel',{id:d.job.id}));
      return;
    }
    recent(root,d,send);
    accounts(root,d,send);
    pairs(root,d,send);
    delete window.BAdavFocus71;
    if(d.history.length){
      const history=fold(panel(root,'Protokoll'),'Letzte Läufe');
      for(const row of d.history) help(history,[formatDate(row.at),row.name,ops[row.action],row.ok?'Erfolgreich':'Prüfung nötig',row.counts?row.applied+' übertragen':''].filter(Boolean).join(' · '));
    }
  }
  function reset(){
    generation++;
    clearTimeout(timer);
    document.getElementById('dav26')?.replaceChildren();
  }
  async function open(){
    reset();
    const run=generation,root=document.getElementById('dav26');
    if(!root)return;
    let busy=false,version=0;
    async function send(action,body={},expected=version){
      if(generation!==run||busy||expected!==version)return;
      busy=true;clearTimeout(timer);
      const current=++version;
      const submit=(act,data)=>send(act,data,current);
      root.replaceChildren();
      add(root,'p','DAV-Status wird geladen …','muted');
      try {
        const d=await api('/api/dav26/'+action,body);
        if(generation!==run)return;
        render(root,d,submit);
        if(d.job) timer=setTimeout(()=>submit('status'),2000);
      } catch(error) {
        if(generation!==run)return;
        root.replaceChildren();
        add(root,'p',error.message,'notice error');
        button(root,'Erneut laden',()=>submit('status'));
      } finally {busy=false;}
    }
    await send('status');
  }
  window.BAdav26={open,reset};
})();
