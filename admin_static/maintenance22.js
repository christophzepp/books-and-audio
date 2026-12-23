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
    const daily=field(g,'Täglich',cfg.daily,'time'),weekly=field(g,'Montags (optional)',cfg.weekly,'time');
    help(box,'Leere Uhrzeiten deaktivieren den Bericht. Kritische Vorfälle und bestätigte Entwarnungen werden einmal je Vorfall versendet.');
    const channels=create(box,'div'), rows=new Set();
    function add(ch={}){
      const row=create(channels,'div','','record'),gridRow=grid(row);
      const id=field(gridRow,'Kanalname',ch.id);id.disabled=!!ch.id;
      const kind=field(gridRow,'Typ',ch.kind||'ntfy','select',[['ntfy','ntfy'],['discord','Discord'],['apprise','Apprise']]);
      const endpoint=field(gridRow,'Ziel-URL',null,'password'),secret=field(gridRow,'Bearer-Token (optional)',null,'password');
      if(ch.id)endpoint.placeholder=secret.placeholder='Unverändert lassen';
      const flags=actions(row),items={};
      const titles={critical:'Kritisch',recovered:'Entwarnung',daily:'Täglich',weekly:'Wöchentlich',warning:'Warnung',info:'Info'};
      for(const [k,v] of Object.entries(titles))items[k]=field(flags,v,(ch.levels||['critical','recovered','daily','weekly']).includes(k),'checkbox');
      const collect=()=>({id:id.value,kind:kind.value,endpoint:endpoint.value,secret:secret.value,levels:Object.keys(items).filter(k=>items[k].checked)});
      rows.add(collect);
      button(flags,'Entfernen',()=>{rows.delete(collect);row.remove();});
    }
    cfg.channels.forEach(add);
    const a=actions(box);
    button(a,'Kanal hinzufügen',()=>add());
    button(a,'Berichte speichern',()=>changes('reports',{settings:{daily:daily.value,weekly:weekly.value,channels:[...rows].map(f=>f())}}),true);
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
  async function render(){
    data=await call('status');
    root.replaceChildren();
    const top=card(root,data.config.mode==='compare'?'Parallelvergleich':'Eigene Planung');
    help(top,data.host.timestamp?'Hostbericht vom '+date(data.host.timestamp)+' · '+data.host.free_gib+' GiB frei':'Hostbericht fehlt. Plattenarbeit und Serverbefehle bleiben gesperrt.');
    const a=actions(top);
    for(const [id,title] of [['tasks','Aufgaben'],['times','Zeiten & Vorschau'],['comparison','Vergleich & Laufbericht'],['reports','Meldungen']]){
      button(a,title,()=>{tab=id;return render();},id===tab).setAttribute('aria-pressed',String(tab===id));
    }
    button(a,data.config.paused?'Planung fortsetzen':'Nach Auftrag pausieren',()=>changes(data.config.paused?'resume':'pause'));
    ({tasks,times,comparison,reports})[tab]();
  }
  await render();
};
