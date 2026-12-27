window.BAmaintenance22=async function(root,call){
  'use strict';
  let data,tab='tasks';
  const create=(p,tag,text='',cls='')=>{const el=document.createElement(tag);el.className=cls;el.textContent=text;p.append(el);return el;};
  const help=(p,t)=>create(p,'p',t,'help');
  const grid=p=>create(p,'div','','schedule-fields');
  const actions=p=>create(p,'div','','card-actions');
  const card=(p,t)=>{const a=create(p,'section','','panel');create(a,'h2',t);return a;};
  function button(p,t,fn,primary=false){
    const b=create(p,'button',t,primary?'primary':'secondary');
    b.type='button';
    b.onclick=async()=>{b.disabled=true;try{await fn();}catch(e){create(p,'p',e.message,'notice error').setAttribute('role','alert');}finally{b.disabled=false;}};
    return b;
  }
  function field(p,label,value,type='text',opts=[]){
    const l=create(p,'label',label);
    const input=create(l,type==='select'?'select':'input');
    if(type==='select')for(const [v,t] of opts)create(input,'option',t).value=v;
    else input.type=type;
    if(type==='checkbox'){input.checked=!!value;l.prepend(input);}
    else input.value=value??'';
    return input;
  }
  const split=v=>v.split(',').map(x=>x.trim()).filter(Boolean);
  const changes=(name,p={})=>call(name,{...p,revision:data.revision}).then(render);
  const date=v=>new Date(v*1000).toLocaleString('de-DE',{timeZone:data.config.zone,dateStyle:'short',timeStyle:'short'});
  function edit(p,t={}){
    p.replaceChildren();
    const box=card(p,t.id?'Aufgabe bearbeiten':'Aufgabe hinzufügen'), g=grid(box);
    const id=field(g,'Kennung',t.id);id.disabled=!!t.id;
    const kind=field(g,'Vorlage',t.kind||'app','select',[['app','App'],['program','Hostprogramm'],['container','Compose-Dienst']]);
    const target=field(g,'Ziel oder Projekt/Dienst',t.target);
    const options=create(g,'datalist');options.id='host-targets';
    for(const v of [...data.templates,...(data.host.containers||[])])create(options,'option',v).value=v;
    target.setAttribute('list',options.id);
    const action=field(g,'Aktion',t.action||'check','select',[['check','Prüfen'],['run','Ausführen'],['api','API-Auftrag'],['scan','Scan'],['import','Import'],['pause','Pausieren'],['resume','Fortsetzen'],['start','Starten'],['stop','Stoppen']]);
    const start=field(g,'Beginn',t.start||'22:00','time'),latest=field(g,'Spätester Start',t.latest||'03:15','time');
    const duration=field(g,'Maximale Minuten',t.duration??15,'number'),priority=field(g,'Priorität (0–100)',t.priority??50,'number');
    const retries=field(g,'Wiederholungen (0–5)',t.retries??0,'number'),delay=field(g,'Pause in Minuten',t.delay??10,'number');
    const resources=field(g,'Ressourcen',(t.resources||[]).join(', ')),deps=field(g,'Abhängigkeiten',(t.deps||[]).join(', '));
    const params=field(g,'Feste Parameter als JSON',JSON.stringify(t.params||{}));
    const enabled=field(g,'Einplanen',t.enabled,'checkbox'),after=field(g,'Erfolgreiches Backup abwarten',t.after_backup,'checkbox');
    help(box,'Ressourcen und Abhängigkeiten mit Komma trennen. „disks“ für Plattenarbeit, „gpu“ für Kodierung. Parameter enthalten keine Passwörter oder Befehle.');
    const d=actions(box);
    const days=['Mo','Di','Mi','Do','Fr','Sa','So'].map((name,i)=>field(d,name,!t.days||t.days.includes(i),'checkbox'));
    const a=actions(box);
    button(a,'Vorlage speichern',()=>changes('upsert',{task:{id:id.value,kind:kind.value,target:target.value,action:action.value,
      start:start.value,latest:latest.value,duration:Number(duration.value),priority:Number(priority.value),retries:Number(retries.value),
      delay:Number(delay.value),resources:split(resources.value),deps:split(deps.value),enabled:enabled.checked,after_backup:after.checked,
      days:days.flatMap((c,i)=>c.checked?[i]:[]),params:JSON.parse(params.value)}}),true);
    button(a,'Abbrechen',()=>p.replaceChildren());
    box.scrollIntoView({block:'nearest'});
  }
  function tasks(){
    const c=data.config;
    const pane=card(root,'Aufgaben und Freigaben');
    const area=create(pane,'div');
    button(pane,'Aufgabe hinzufügen',()=>edit(area),true);
    if(!c.tasks.length)help(pane,'Der Zeitplan ist leer. Lege die ersten Aufgaben für den Vergleich an. Die Ausführung bleibt bis zur Hostbestätigung gesperrt.');
    for(const t of c.tasks){
      const row=create(pane,'div','','record');
      create(row,'h3',t.id+' · '+t.start+' Uhr · '+t.duration+' Min.');
      create(row,'strong',data.decisions[t.id]);
      help(row,t.target+' · '+t.action+' · '+((data.host.approved_tasks ? data.host.approved_tasks[t.id]===data.fingerprints[t.id] : (data.host.approved||[]).includes(data.fingerprints[t.id]))?'Vorlage bestätigt':'Hostfreigabe offen'));
      const details=create(row,'details');create(details,'summary','Vorlage für die Hostprüfung');
      const {kind,target,action,params,resources}=t;
      create(details,'pre',JSON.stringify({id:t.id,template:{kind,target,action,params,resources},max_minutes:t.duration,after_backup:t.after_backup},null,2));
      help(details,'Fingerabdruck '+data.fingerprints[t.id]);
      const a=actions(row);
      button(a,'Bearbeiten',()=>edit(area,t));
      button(a,'Heute auslassen',()=>changes('skip',{id:t.id}));
      if(data.decisions[t.id]==='failed')button(a,'Erneut versuchen',()=>changes('retry',{id:t.id}));
      button(a,'Aus Plan entfernen',async()=>{if(await confirmation('Aufgabe entfernen?',t.id+' wird aus dem Zeitplan entfernt. Der Dienst und seine Daten bleiben erhalten.'))await changes('remove',{id:t.id});});
    }
    const list=card(root,'Dienste auf dem Host');
    const table=create(list,'table'),head=create(table,'tr');
    for(const text of ['Vorlage','Erkannt','Geplant'])create(head,'th',text);
    for(const key of data.templates){
      const r=create(table,'tr');create(r,'td',key);
      create(r,'td',data.host.containers?data.host.containers.filter(v=>v.includes(key)).join(', ')||'–':'Unbekannt');
      create(r,'td',c.tasks.filter(t=>t.enabled&&t.target.includes(key)).map(t=>t.start).join(', ')||'–');
    }
  }
  function times(){
    const box=card(root,'Zeitgrenzen und Ressourcen'),g=grid(box), fields={};
    const labels={start:'Medienstart',media_end:'Importende',heavy_end:'Ende schwerer Arbeit',latest:'Letzte Vergabe',end:'Ende des Nachtlaufs',tdarr_queue:'Tdarr · Aufnahmeschluss',tdarr_encode:'Tdarr · Kodierende',tdarr_end:'Tdarr · Fensterende',zone:'Zeitzone',interval:'Prüftakt in Sekunden',min_free:'NeutArr-Reserve in GiB'};
    for(const [k,label] of Object.entries(labels))fields[k]=field(g,label,data.config[k],k==='zone'?'text':['interval','min_free'].includes(k)?'number':'time');
    button(actions(box),'Zeitgrenzen speichern',()=>changes('configure',{settings:Object.fromEntries(Object.entries(fields).map(([k,f])=>[k,f.type==='number'?Number(f.value):f.value]))}),true);
    const plan=card(root,'Vorschau der nächsten sieben Nächte');
    help(plan,'Geschützte Zeitfenster · Stack-Sicherung 01:30 · SnapRAID 04:00 · Speicherwartung ab 04:15. Tatsächliche Sperren haben immer Vorrang.');
    for(const r of data.preview){
      const row=create(plan,'div','','record');
      create(row,'strong',date(r.start)+' – '+date(r.finish)+' · '+r.id);
      help(row,(!r.budget?'Budget zu kurz':r.margin+' Minuten Reserve')+(r.overlap.length?' · Überschneidung mit '+r.overlap.join(', '):''));
    }
    if(!data.preview.length)help(plan,'Keine Aufgaben eingeplant.');
  }
  function reports(){
    const cfg=data.config.reports, box=card(root,'Berichte und Kanäle'),g=grid(box);
    const daily=field(g,'Täglich',cfg.daily,'time'),weekly=field(g,'Wochenbericht (optional)',cfg.weekly,'time');
    const weekday=field(g,'Wochentag',cfg.day??0,'select',['Montag','Dienstag','Mittwoch','Donnerstag','Freitag','Samstag','Sonntag'].map((day,i)=>[i,day]));
    create(box,'h3','Musik im Bericht');
    const topics=grid(box), sections={};
    for (const [k,v] of Object.entries({imports:'Importe',artists:'Neue Künstler',playlists:'Neue Playlists',cleanup:'Bereinigungen'}))
      sections[k]=field(topics,v,!cfg.sections||cfg.sections.includes(k),'checkbox');
    create(box,'h3','Importe aus Benachrichtigungen prüfen');
    help(box,'Freigabelinks gelten sieben Tage. Öffne den Link, melde dich an und bestätige die aktuelle Vorschau. Ohne Kanal bleibt der Versand aus.');
    const links=grid(box),base=field(links,'HTTPS-Adresse von Books & Audio',cfg.action_base,'url'),
      names=field(links,'Kanal-IDs für ntfy oder Discord (kommagetrennt)',(cfg.action_channels||[]).join(', ')),
      limit=field(links,'Ab wie vielen Fällen nur zusammenfassen?',(cfg.action_limit??5)+1,'number');
    limit.min=2;limit.max=21;
    const direct=create(box,'details');
    create(direct,'summary','Direkt in ntfy oder Discord entscheiden (optional)');
    help(direct,'Trage nur private Kanäle aus der Liste oben ein. Alle Empfänger sehen Titel und Ziele. Bei ntfy kann jeder Leser des Themas fünf Minuten lang entscheiden. Für Discord wird die Benutzer-ID geprüft. Ohne vollständige Vorschau bleibt der Import gesperrt.');
    help(direct,'Nutze HTTPS mit sicherem Sitzungscookie und für ntfy ein geschütztes Thema mit Anmeldung. Discord benötigt einen Webhook der eigenen App und als Interaktionsadresse deine HTTPS-Adresse mit /api/import-decision/discord.');
    const extra=grid(direct);
    const ids=field(extra,'Kanal-IDs für Direktentscheidungen',(cfg.direct_channels||[]).join(', ')),
      discordApp=field(extra,'Discord-Anwendungs-ID',cfg.discord_app),
      discordChannel=field(extra,'Discord-Kanal-ID',cfg.discord_channel),
      discordUser=field(extra,'Erlaubte Discord-Benutzer-ID',cfg.discord_user),
      discordPublic=field(extra,'Öffentlicher Discord-Prüfschlüssel',cfg.discord_public);
    const consent=field(direct,'Titel und Zuordnungen an diese privaten Kanäle senden und dort Import oder Ablehnung erlauben',!!cfg.direct_channels?.length,'checkbox');
    for(const input of [ids,discordApp,discordChannel,discordUser,discordPublic,base,names])input.oninput=()=>{consent.checked=false;};
    help(box,'Leere Uhrzeiten deaktivieren den Bericht. Kritische Vorfälle und bestätigte Entwarnungen werden einmal je Vorfall versendet.');
    const channels=create(box,'div'), rows=new Set(), schema=cfg.schema||{};
    help(box,'Zielhosts müssen in BA22_NOTIFY_HOSTS freigegeben sein. Die Zugangsdaten bleiben verschlüsselt. Lasse gespeicherte Werte leer, um sie beizubehalten. Bei einem neuen Ziel gib alle Zugangsdaten noch einmal ein.');
    function add(ch={}){
      const row=create(channels,'div','','record'),gridRow=grid(row);
      const id=field(gridRow,'Kanalname',ch.id);id.disabled=!!ch.id;
      const kind=field(gridRow,'Typ',ch.kind||'ntfy','select',Object.entries(schema).map(([k,s])=>[k,s.name]));
      const enabled=field(gridRow,'Aktiv',ch.enabled??false,'checkbox');
      const reset=ch.id&&field(gridRow,'Gespeicherte Zugangsdaten und verborgene Werte ersetzen',false,'checkbox');
      const details=create(row,'div');
      let read;
      function options(){
        details.replaceChildren();
        const key=kind.value, spec=schema[key], saved=key===ch.kind;
        if(!spec)return;
        if(key==='apprise')help(details,'Im lokalen Modus nur Dienst-URLs eintragen. Unterstützt sind discord, tgram, ntfy, ntfys, gotifys, pover und Slack-Webhooks ohne Zusatzparameter. Alle Zielhosts vorher freigeben. Im API-Modus mit Dienst-URLs erhält die externe API auch die Zugangsdaten dieser Ziele.');
        if(key==='webhook')help(details,'Beispiel für einen JSON-Inhalt {"text":"{message}"}. Eine leere Vorlage sendet Titel und Text.');
        if(key==='email')help(details,'Für die Anmeldung ist STARTTLS oder TLS erforderlich. Bei Änderungen von Port, Transportschutz oder Benutzer das Passwort neu eingeben.');
        if(['pushover','telegram','notifiarr'].includes(key))help(details,'Freizugebender Host · '+{pushover:'api.pushover.net',telegram:'api.telegram.org',notifiarr:'notifiarr.com'}[key]);
        const group=grid(details), fields={};
        const privateField=(label,stored)=>{
          const input=field(group,label,'','password');
          input.autocomplete='new-password';
          if(stored)input.placeholder='Gespeichert';
          return input;
        };
        const target=spec.target&&privateField(key==='email'?'SMTP-Server':'Ziel-URL',saved);
        for(const [name,label,...limits] of spec.fields){
          const value=saved?ch.options?.[name]:undefined;
          if(!limits.length){
            const input=privateField(label,saved&&ch.saved?.includes(name));
            fields[name]=()=>input.value;
          }else if(limits.length===3){
            const input=field(group,label,value??limits[2],'number');
            input.min=limits[0];input.max=limits[1];
            fields[name]=()=>input.valueAsNumber;
          }else if(typeof limits[0]==='boolean'){
            const input=field(group,label,value??limits[0],'checkbox');
            fields[name]=()=>input.checked;
          }else{
            const input=field(group,label,value??spec.defaults[name],'select',Object.entries(limits[0]));
            fields[name]=()=>input.value;
          }
        }
        read=()=>({endpoint:target?target.value:'',options:Object.fromEntries(Object.entries(fields).map(([k,f])=>[k,f()]))});
      }
      kind.onchange=options;options();
      const flags=actions(row),items={};
      const titles={critical:'Kritisch',recovered:'Entwarnung',daily:'Täglich',weekly:'Wöchentlich',warning:'Warnung',info:'Info'};
      for(const [k,v] of Object.entries(titles))items[k]=field(flags,v,(ch.levels||['critical','recovered','daily','weekly']).includes(k),'checkbox');
      const collect=()=>({id:id.value,kind:kind.value,enabled:enabled.checked,reset:!!reset?.checked,...read(),levels:Object.keys(items).filter(k=>items[k].checked)});
      rows.add(collect);
      if(ch.id&&ch.enabled)button(flags,'Testnachricht senden',async()=>{
        if(!await confirmation('Testnachricht senden?', 'Einmalig über den zuletzt gespeicherten Kanal „'+ch.id+'“ senden? Ungespeicherte Änderungen bleiben unberücksichtigt.'))return;
        await call('reports.test',{id:ch.id,revision:data.revision,confirm:true});
        help(row,'Testnachricht vom Dienst angenommen.');
      });
      button(flags,'Entfernen',()=>{rows.delete(collect);row.remove();});
    }
    cfg.channels.forEach(add);
    const a=actions(box);
    button(a,'Kanal hinzufügen',()=>add());
    button(a,'Berichte speichern',()=>changes('reports',{settings:{daily:daily.value,weekly:weekly.value,day:Number(weekday.value),
      sections:Object.keys(sections).filter(k=>sections[k].checked),action_base:base.value.trim(),
      action_channels:names.value.split(',').map(s=>s.trim()).filter(Boolean),action_limit:Number(limit.value)-1,
      direct_channels:split(ids.value),direct_consent:consent.checked,
      discord_app:discordApp.value.trim(),discord_channel:discordChannel.value.trim(),
      discord_user:discordUser.value.trim(),discord_public:discordPublic.value.trim(),
      channels:[...rows].map(f=>f())}}),true);
    channels.oninput=()=>{consent.checked=false;};
  }
  function comparison(){
    const box=card(root,'Parallelvergleich und Übergabe');
    help(box,'Die bisherige Zeitsteuerung bleibt für die Ausführung zuständig. Für jede aktive Aufgabe ist ein übereinstimmender Start erforderlich. Die Übergabe erfolgt erst nach bestätigtem Abschluss und abgeschaltetem Medientimer.');
    help(box,'Plan '+data.plan);
    for(const r of data.comparison)create(box,'p',r.night+' · '+r.task+' · '+r.verdict+' / '+r.observed);
    if(!data.comparison.length)help(box,'Noch kein Vergleich für diese Planung.');
    const a=actions(box);
    if(data.config.mode==='compare')button(a,'Bestätigten Plan übernehmen',()=>changes('activate'));
    else button(a,'Zurück zum Vergleich',()=>changes('compare'));
    if(data.config.mode==='compare'&&data.config.paused&&data.comparison.length)
      button(a,'Vergleich neu beginnen',async()=>{if(await confirmation('Vergleich archivieren?','Für alle Aufgaben sind neue Beobachtungen nötig.'))await changes('recompare');});
    if(data.previous)button(a,'Vorherige Konfiguration laden',()=>changes('restore'));
    button(a,'KI-Hinweis',async()=>help(box,(await call('suggest')).reason));
    const logs=card(root,'Laufbericht');
    for(const r of data.runs)create(logs,'p',date(r.stamp)+' · '+r.task+' · '+r.state+' · '+r.reason+(r.state==='unknown'?' · Auf dem Host prüfen · '+r.id:''));
    if(!data.runs.length)help(logs,'Noch keine eigenen Ausführungen in dieser Nacht.');
  }
  function activity(){
    const box=card(root,'Importe und laufende Aufträge'),bar=grid(box);
    const range=field(bar,'Zeitraum',30,'select',[[7,'7 Tage'],[30,'30 Tage'],[90,'90 Tage']]);
    const delay=field(bar,'Aktualisieren',15,'select',[[0,'Manuell'],[5,'Alle 5 Sekunden'],[15,'Alle 15 Sekunden'],[60,'Jede Minute']]);
    const stamp=help(box,''),body=create(box,'div');
    let active=false,timer;
    function table(title,head,rows){
      create(body,'h3',title);
      if(!rows.length){help(body,'Noch keine Daten vorhanden.');return;}
      const el=create(create(body,'div','','table-scroll'),'table');
      const first=create(create(el,'thead'),'tr');
      head.forEach(label=>create(first,'th',label));
      const list=create(el,'tbody');
      for(const row of rows){
        const tr=create(list,'tr');
        row.forEach(value=>create(tr,'td',String(value??'–')));
      }
    }
    const short=stat=>Object.entries(stat).map(([k,v])=>k+' '+v).join(' · ');
    const mb=v=>v?Math.round(v/1048576)+' MiB':'–';
    const renderData=s=>{
      stamp.textContent='Aktualisiert am '+date(s.at)+' · Nur gespeicherte Beobachtungen. Die Aktualisierung startet keinen Scan.';
      body.replaceChildren();
      s.errors.forEach(x=>create(body,'p',x,'notice error'));
      create(body,'h3','Arbeitsstand');
      const running=s.jobs.running||0,queued=s.jobs.queued||0;
      help(body,running+' aktiv · '+queued+' warten · '+(s.jobs.unknown||0)+' ungeklärt · '+(s.jobs.error||0)+' fehlgeschlagen');
      help(body,'Arbeitsspeicher '+mb(s.memory.working)+' · Höchstwert '+mb(s.memory.peak)+' · Grenze '+mb(s.memory.limit));
      table('Abhängigkeiten',['Prüfung','Zustand','Dauer (ms)'],s.checks.map(x=>[x.text,x.state,x.ms]));
      table('Auftragsverlauf',['Bereich','Vorgang','Zustand','Zuletzt geändert'],s.activity.map(j=>[j.peer,j.action,j.state,date(j.updated)]));
      const planned=[...data.preview,...s.calendar].sort((a,b)=>(a.start||0)-(b.start||0));
      table('Scans und Importe',['Aufgabe','Termin','Läuft bis','Überschneidungen'],planned.map(x=>[x.id,x.start?date(x.start):x.start===0?'Sobald möglich':'Pausiert',x.finish?date(x.finish):'–',x.overlap?.join(', ')]));
      table('Bibliotheksprüfungen',['Dienst','Letzter Lauf','Geprüft','Auffällig'],Object.entries(s.libraries).map(([k,v])=>[k,date(v.day*86400),v.checked,v.flagged]));
      table('Warteschlangen',['Profil','Geprüft','Ergebnis'],s.queues.map(x=>[x.service,x.last?date(x.last):'–',x.error?'Fehler':short(x.counts)]));
      help(body,'Musikeingang · '+(short(s.imports)||'Keine Einträge'));
      table('Zuletzt bearbeitete Downloads',['Geändert','Dienst','Titel','Stand'],s.recent.map(x=>[date(x.at),x.service||'Lidarr',x.title,x.status]));
      const stats=Object.entries(s.byService);
      table('Von der Prüfung bis zur Bestätigung',['Dienst','Fälle','Vorschläge','Angenommen','Automatisch','Bestätigt','Fehlgeschlagen','Extern geschlossen'],
        stats.map(([k,v])=>[k,v.total,v.suggested,v.accepted,v.auto_resolved,v.verified,v.failed,v.closed_external]));
      for(const [k,v] of stats){
        const t=v.trend;
        const line=(list)=>list.slice().reverse().map((n,i)=>[t.labels[list.length-1-i],n,t.resolved[list.length-1-i]]);
        table(k+' · Verlauf in UTC',['Tag','Neue Fälle','Entschieden'],line(t.new).filter(([,n,m])=>n||m));
      }
    };
    async function update(){
      clearTimeout(timer);
      if(active||tab!=='activity'||!box.isConnected)return;
      active=true;
      try{
        if(!document.hidden){const current=await api('/api/activity25',{days:Number(range.value)}); if(box.isConnected)renderData(current);}
      }catch(e){stamp.textContent=e.message;}
      finally{
        active=false;
        if(tab==='activity'&&box.isConnected&&Number(delay.value))timer=setTimeout(update,Number(delay.value)*1000);
      }
    }
    let events;
    const live=field(bar,'Importereignisse live mitlesen',false,'checkbox');
    live.disabled=typeof EventSource==='undefined';
    function streaming(){
      events?.close();events=null;
      if(tab!=='activity'||!box.isConnected||!live.checked){
        document.removeEventListener('visibilitychange',streaming);
        return;
      }
      document.addEventListener('visibilitychange',streaming);
      if(document.hidden)return;
      events=new EventSource('/api/activity25/events');
      events.onmessage=()=>{if(box.isConnected&&tab==='activity')update();else streaming();};
      events.onerror=()=>{if(!box.isConnected||tab!=='activity')streaming();};
    }
    live.onchange=streaming;
    range.onchange=delay.onchange=update;
    button(bar,'Neu laden',update);
    update();
  }
  async function render(){
    data=await call('status');
    root.replaceChildren();
    const top=card(root,data.config.mode==='compare'?'Parallelvergleich':'Eigene Planung');
    help(top,data.host.timestamp?'Hostbericht vom '+date(data.host.timestamp)+' · '+data.host.free_gib+' GiB frei':'Hostbericht fehlt. Plattenarbeit und Serverbefehle bleiben gesperrt.');
    const a=actions(top);
    for(const [id,title] of [['tasks','Aufgaben'],['times','Zeiten & Vorschau'],['comparison','Vergleich & Laufbericht'],['activity','Betrieb & Importe'],['reports','Meldungen']]){
      button(a,title,()=>{tab=id;return render();},id===tab).setAttribute('aria-pressed',String(tab===id));
    }
    button(a,data.config.paused?'Planung fortsetzen':'Nach Auftrag pausieren',()=>changes(data.config.paused?'resume':'pause'));
    ({tasks,times,comparison,reports,activity})[tab]();
  }
  await render();
};
