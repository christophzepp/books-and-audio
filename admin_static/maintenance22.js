window.BAmaintenance22=async function(root,call){
  'use strict';
  let data,tab=window.BAreports70?'reports':'tasks';
  delete window.BAreports70;
  const create=(p,tag,text='',cls='')=>{const el=document.createElement(tag);el.className=cls;el.textContent=text;p.append(el);return el;};
  const help=(p,t)=>create(p,'p',t,'help');
  const grid=p=>create(p,'div','','schedule-fields');
  const actions=p=>create(p,'div','','card-actions');
  const card=(p,t)=>{const a=create(p,'section','','panel');create(a,'h2',t);return a;};
  function button(p,t,fn,primary=false){
    const b=create(p,'button',t,primary?'primary':'secondary');
    b.type='button';
    let problem;
    b.onclick=async()=>{
      b.disabled=true;
      problem?.remove();
      try{await fn();}
      catch(e){
        problem=create(p,'p',e.message,'notice error');
        problem.setAttribute('role','alert');
      }finally{b.disabled=false;}
    };
    return b;
  }
  function field(p,label,value,type='text',opts=[]){
    const l=create(p,'label',label);
    const multiline=type==='text'&&typeof value==='string'&&/[\r\n]/.test(value);
    const input=create(l,type==='select'?'select':multiline?'textarea':'input');
    if(type==='select')for(const [v,t] of opts)create(input,'option',t).value=v;
    else if(!multiline)input.type=type;
    if(type==='checkbox'){input.checked=!!value;l.prepend(input);}
    else input.value=value??'';
    return input;
  }
  const split=v=>v.split(',').map(x=>x.trim()).filter(Boolean);
  const changes=(name,p={})=>call(name,{...p,revision:data.revision}).then(render);
  const date=v=>new Date(v*1000).toLocaleString('de-DE',{timeZone:data.config.zone,dateStyle:'short',timeStyle:'short'});
  const weekdays=['Montag','Dienstag','Mittwoch','Donnerstag','Freitag','Samstag','Sonntag'].map((day,i)=>[i,day]);
  const limits={
    start:'Medienstart',media_end:'Importende',heavy_end:'Ende schwerer Arbeit',latest:'Letzte Vergabe',end:'Ende des Nachtlaufs',
    tdarr_queue:'Tdarr · Aufnahmeschluss',tdarr_encode:'Tdarr · Ende der Kodierung',tdarr_end:'Tdarr · Fensterende',
    zone:'Zeitzone',interval:'Prüftakt in Sekunden',min_free:'NeutArr-Reserve in GiB'
  };
  const locked=()=>data.config.mode==='active';
  const lockedHelp=p=>help(p,'Die eigene Planung ist aktiv. Für Änderungen zuerst pausieren und unter „Vergleich & Laufbericht“ zum Vergleich zurückkehren.');
  const targets=()=>[...new Set([...data.templates,...(data.night36?.preset?.tasks||[]).map(t=>t.target)])];
  function table(p,headers,rows){
    const el=create(create(p,'div','','table-scroll'),'table','','book-table');
    const first=create(create(el,'thead'),'tr');
    for(const text of headers)create(first,'th',text).scope='col';
    const body=create(el,'tbody');
    for(const values of rows){
      const tr=create(body,'tr');
      for(const value of values)create(tr,'td',String(value??'–'));
    }
    return body;
  }
  function integer(input,label,min=Number.MIN_SAFE_INTEGER,max=Number.MAX_SAFE_INTEGER){
    const n=input.valueAsNumber;
    if(!Number.isSafeInteger(n)||n<min||n>max){
      input.focus();
      throw new Error(label+' · '+(min===Number.MIN_SAFE_INTEGER?'Ganze Zahl eingeben.':'Wert von '+min+' bis '+max+' eingeben.'));
    }
    return n;
  }
  const parameterGroups={
    'Auftrag und Zeitgrenzen':{
      task:'Auftrag im Dienst',scope:'Bereich',phase:'Phase',filter:'Bestandsfilter',library_id:'Bibliotheks-ID',
      min_start_minutes:'Mindestreserve beim Start (Min.)',latest_dispatch:'Auftrag spätestens vergeben bis',
      finish_by:'Abschluss bis',encoder_end:'Kodierung beenden bis',finalization_minutes:'Zeit für den Abschluss (Min.)',
      min_publish_seconds:'Mindestrestdauer bei Übergabe (Sek.)',once_per_night:'Nur einmal pro Nacht',
      requires_backup_at_media_end:'Sicherung bis zum Medienende voraussetzen'
    },
    'Platz und Kodierung':{
      min_free_gib:'Freier Platz (GiB)',max_files:'Höchstens so viele Dateien',max_source_gib:'Quellgröße bis (GiB)',
      cache_limit_gib:'Cachegrenze (GiB)',cache_margin_gib:'Cachereserve (GiB)',min_age_hours:'Mindestalter (Std.)',
      min_saving_percent:'Mindestersparnis (%)',source_codec:'Quellcodec',dynamic_range:'Dynamikumfang'
    },
    'Wiedergabe und Leerlauf':{
      playback:'Wiedergabe berücksichtigen',jellyfin:'Jellyfin prüfen',audiobookshelf:'Audiobookshelf prüfen',
      unknown_busy:'Unbekannten Zustand als belegt werten',pause_minutes:'Pause (Min.)',
      idle_grace_seconds:'Wartezeit im Leerlauf (Sek.)',max_poll_gap_seconds:'Höchste Abfragelücke (Sek.)',
      unchanged_position:'Unveränderte Position voraussetzen',idle_before_deferral:'Leerlauf vor Aufschub prüfen',
      require_jellyfin_idle:'Freies Jellyfin voraussetzen',require_native_idle:'Leerlauf im Dienst voraussetzen',
      require_idle:'Leerlauf voraussetzen',wait_for_idle:'Leerlauf abwarten'
    },
    'Steuerung und Abschluss':{
      workers:'Parallele Prozesse',poll_seconds:'Prüftakt (Sek.)',idle_poll_seconds:'Leerlauf prüfen alle (Sek.)',
      cancel_timeout_seconds:'Abbruchfrist (Sek.)',same_instance:'Dieselbe Instanz voraussetzen',
      require_process_exit:'Prozessende prüfen',require_verified_publication:'Veröffentlichung prüfen',
      require_job_receipt:'Auftragsbestätigung verlangen',require_empty_reindex_queue:'Leere Indexwarteschlange verlangen',
      require_state_locks:'Zustandssperren voraussetzen',require_clear_journal:'Geklärtes Protokoll voraussetzen',
      reconcile_open_jobs:'Offene Aufträge prüfen',republish:'Erneut veröffentlichen'
    },
    'Suche und Abstimmung mit Lidarr':{
      search:'Suche starten',lease_seconds:'Reservierung (Sek.)',renew_seconds:'Erneuern alle (Sek.)',
      lidarr_sync:'Mit Lidarr abstimmen',sync_before_minutes:'Vorlauf (Min.)',sync_after_minutes:'Nachlauf (Min.)',
      sync_margin_seconds:'Zeitreserve (Sek.)',lidarr_idle_checks:'Leerlaufprüfungen in Lidarr',
      lidarr_check_gap_seconds:'Abstand der Prüfungen (Sek.)',require_undispatched_wait:'Auf noch nicht vergebene Aufträge warten'
    },
    'Unterbrochene Aufträge':{
      resume:'Fortsetzungsmodus',resume_observe_only:'Nur beobachten',resume_minutes:'Beobachtungsdauer (Min.)',
      resume_poll_seconds:'Prüftakt (Sek.)',resume_once:'Nur einmal fortsetzen',
      resume_original_window:'Ursprüngliches Zeitfenster beachten',resume_matching_history:'Passenden Verlauf voraussetzen',
      resume_reasons:'Zulässige Unterbrechungsgründe'
    },
    'Bibliothek und Importe':{
      native_interval_minutes:'Intervall im Dienst (Min.)',reanchor_current_night:'An dieser Nacht ausrichten',
      rescan_after_refresh:'Ordnerprüfung nach Aktualisierung',rename_books:'Bücher umbenennen',
      require_verified_layout:'Ordnerstruktur prüfen',require_verified_indexer:'Indexer prüfen',
      watch_library:'Bibliothek überwachen',automatic_import:'Automatisch importieren',
      initial_import:'Erstimport ausführen',auto_add_authors:'Autoren automatisch hinzufügen',
      autopulse:'Autopulse-Modus',autopulse_optional:'Autopulse optional',autopulse_timeout_seconds:'Autopulse-Frist (Sek.)',
      autopulse_margin_seconds:'Autopulse-Reserve (Sek.)'
    },
    'Untertitel und Anbieter':{
      require_manual_updates:'Manuelle Aktualisierung voraussetzen',upgrade_days:'Rückblick für Verbesserungen (Tage)',
      native_frequency:'Häufigkeit im Dienst',defer_on_confirmed_throttle:'Bei bestätigter Drosselung verschieben',
      skip_after_throttle:'Nach Drosselung auslassen',require_both_receipts:'Beide Bestätigungen voraussetzen'
    }
  };
  // Match media_adapter36.validate. A custom job may share an ID but use a different template.
  function nativeTemplate(task){
    const ref=data.night36?.preset?.tasks?.find(t=>t.id===task.id);
    if(!ref||!['kind','target','action'].every(k=>task[k]===ref[k]))return null;
    const keys=Object.keys(ref.params||{});
    return keys.length&&keys.length===Object.keys(task.params||{}).length&&
      keys.every(k=>typeof ref.params[k]===typeof task.params[k])?ref:null;
  }
  function nativeBounds(ref,key){
    const target=ref.target,v=ref.params[key];
    if(target==='neutarr'&&ref.action==='run')return null;
    if(['finish_by','latest_dispatch','encoder_end'].includes(key))return [ref.start,v];
    if(key==='min_start_minutes')return [v,720];
    if(['tdarr','jellyfin'].includes(target)&&key==='poll_seconds')return [1,v];
    if(target==='jellyfin'&&key==='min_publish_seconds')return [v,3600];
    if(target==='bookorbit'&&key==='library_id')return [1,2147483647];
    if(target==='tdarr'){
      if(['max_files','max_source_gib'].includes(key))return [1,v];
      if(key==='cache_limit_gib')return [11,v];
      const maxima={min_free_gib:100000,min_age_hours:87600,min_saving_percent:99,finalization_minutes:59};
      if(Object.hasOwn(maxima,key))return [v,maxima[key]];
    }
    return null;
  }
  function parameterFields(box,params,ref){
    const rows=new Set(),known=new Set();
    for(const [title,group] of Object.entries(parameterGroups)){
      const keys=Object.keys(group).filter(k=>Object.hasOwn(params,k));
      if(!keys.length)continue;
      create(box,'h4',title);
      const g=grid(box);
      for(const k of keys){
        known.add(k);
        const value=params[k],label=group[k];
        const clock=['latest_dispatch','encoder_end','finish_by'].includes(k)&&/^([01]\d|2[0-3]):[0-5]\d$/.test(value);
        const type=typeof value==='boolean'?'checkbox':typeof value==='number'?'number':clock?'time':'text';
        const bounds=ref&&nativeBounds(ref,k);
        const outer=ref?create(g,'div'):g;
        const input=field(outer,label,value,type);
        input.name='params.'+k;
        input.title=k;
        if(ref){
          if(!bounds){
            input.disabled=true;
            if(value!==ref.params[k])help(outer,'Abweichender Wert. Originalvorgabe · '+String(ref.params[k]));
          }else if(clock){
            help(outer,'Nach '+bounds[0]+' bis '+bounds[1]+' Uhr');
          }else{
            [input.min,input.max]=bounds;
            help(outer,bounds[0]+' bis '+bounds[1]);
          }
        }
        rows.add(()=>{
          if(ref&&!bounds)return [k,value];
          if(clock&&!input.value)throw new Error(label+' · Uhrzeit fehlt.');
          if(clock&&bounds&&!(offset(input.value)>offset(bounds[0])&&offset(input.value)<=offset(bounds[1])))
            throw new Error(label+' · Nach '+bounds[0]+' bis '+bounds[1]+' Uhr wählen.');
          return [k,type==='checkbox'?input.checked:type==='number'?integer(input,label,...(bounds||[])):input.value];
        });
      }
    }
    const list=create(box,'div');
    function add(key='',value=''){
      const row=grid(list),name=field(row,'Parameter',key);
      const type=field(row,'Datentyp',typeof value,'select',[['string','Text'],['number','Ganze Zahl'],['boolean','Ja / Nein']]);
      const slot=create(row,'div');
      let input;
      function draw(v){
        slot.replaceChildren();
        input=field(slot,type.value==='boolean'?'Aktiv':'Wert',v,{string:'text',number:'number',boolean:'checkbox'}[type.value]);
      }
      draw(value);
      type.onchange=()=>{
        const v=input.type==='checkbox'?String(input.checked):input.value;
        draw(type.value==='boolean'?['true','1'].includes(v):v);
      };
      const read=()=>[name.value.trim(),type.value==='boolean'?input.checked:
        type.value==='number'?integer(input,name.value):input.value];
      rows.add(read);
      button(actions(row),'Parameter entfernen',()=>{rows.delete(read);row.remove();});
      return name;
    }
    for(const [key,value] of Object.entries(params))if(!known.has(key))add(key,value);
    if(!ref)button(actions(box),'Parameter hinzufügen',()=>add().focus());
    return ()=>{
      const entries=[...rows].map(read=>read()),names=entries.map(([key])=>key);
      if(names.some(k=>!k)||new Set(names).size!==names.length)throw new Error('Jeder Parameter braucht einen eindeutigen Namen.');
      return Object.fromEntries(entries);
    };
  }
  function offset(time){
    const [hour,minute]=time.split(':').map(Number);
    return (hour*60+minute+720)%1440;
  }
  function parameters(box,params,ref){
    if(ref){
      create(box,'h3','Vorgaben des Originalmoduls');
      help(box,'Gesperrte Felder sind feste Prüfvorgaben. Anpassungen müssen innerhalb der angegebenen Grenzen liegen. Jede Änderung der Vorlage erfordert eine passende Hostfreigabe.');
      if(ref.target==='tdarr'){
        help(box,'Der Tdarr-Controller muss mindestens dieselben Grenzen für Anzahl, Größe, Alter und Ersparnis einhalten. Bei aktiver oder ungeklärter Wiedergabe wartet die Aufgabe.');
        help(box,'Der aktuelle Controller verwendet fest 150 GiB Cache und 200 GiB freien Platz. Bei abweichenden Werten im Entwurf bleibt die Ausführung gesperrt, bis der Server die strengeren Grenzen unterstützt.');
      }
      if(ref.target==='bookorbit')help(box,'Je Bibliotheks-ID ist nur ein Scan pro Nacht zulässig.');
      const read=parameterFields(box,params,ref);
      return ()=>{
        const result=read();
        if(result.encoder_end&&offset(result.encoder_end)<offset(result.latest_dispatch))
          throw new Error('Das Kodierende darf nicht vor dem Aufnahmeschluss liegen.');
        return result;
      };
    }
    create(box,'h3','Feste Parameter');
    help(box,'Werte und Datentypen gehören zur Hostfreigabe. Kennungen mit führenden Nullen als Text eintragen. Keine Passwörter oder Befehle hinterlegen.');
    const toggle=actions(box),editor=create(box,'div');
    let read=parameterFields(editor,params),raw;
    const valuesToSave=()=>{
      const values=raw?JSON.parse(raw.value):read();
      if(!values||Array.isArray(values)||typeof values!=='object'||
        !Object.values(values).every(v=>['string','boolean'].includes(typeof v)||Number.isSafeInteger(v)))
        throw new Error('Parameter brauchen einen Namen und als Wert Text, eine ganze Zahl oder einen Schalter.');
      return values;
    };
    const switcher=button(toggle,'Als JSON bearbeiten',()=>{
      const values=valuesToSave();
      editor.replaceChildren();
      if(raw){
        raw=null;
        read=parameterFields(editor,values);
        switcher.textContent='Als JSON bearbeiten';
      }else{
        raw=create(create(editor,'label','Feste Parameter als JSON'),'textarea');
        raw.value=JSON.stringify(values,null,2);
        raw.rows=12;
        switcher.textContent='Als Felder bearbeiten';
      }
    });
    return valuesToSave;
  }
  function edit(p,t={}){
    p.replaceChildren();
    const ref=nativeTemplate(t);
    const box=card(p,t.id?'Aufgabe bearbeiten':'Aufgabe hinzufügen'), g=grid(box);
    const id=field(g,'Kennung',t.id);id.disabled=!!t.id;
    const kind=field(g,'Vorlage',t.kind||'app','select',[['app','App'],['program','Hostprogramm'],['container','Compose-Dienst']]);
    const target=field(g,'Ziel oder Projekt/Dienst',t.target);
    const options=create(g,'datalist');options.id='host-targets';
    for(const v of [...targets(),...(data.host.containers||[])])create(options,'option',v).value=v;
    target.setAttribute('list',options.id);
    const action=field(g,'Aktion',t.action||'check','select',[['check','Prüfen'],['run','Ausführen'],['api','API-Auftrag'],['scan','Scan'],['import','Import'],['pause','Pausieren'],['resume','Fortsetzen'],['start','Starten'],['stop','Stoppen']]);
    const start=field(g,'Beginn',t.start||'22:00','time'),latest=field(g,'Spätester Start',t.latest||'03:15','time');
    const duration=field(g,'Maximale Minuten',t.duration??15,'number'),priority=field(g,'Priorität (0–100)',t.priority??50,'number');
    const retries=field(g,'Wiederholungen (0–5)',t.retries??0,'number'),delay=field(g,'Pause in Minuten',t.delay??10,'number');
    const resources=field(g,'Ressourcen',(t.resources||[]).join(', ')),deps=field(g,'Abhängigkeiten',(t.deps||[]).join(', '));
    const enabled=field(g,'Einplanen',t.enabled,'checkbox'),after=field(g,'Erfolgreiches Backup abwarten',t.after_backup,'checkbox');
    if(ref){
      for(const input of [kind,target,action,after])input.disabled=true;
      duration.min=1;duration.max=ref.duration;
      if(ref.target==='neutarr'&&ref.action==='run'){
        start.disabled=true;
        duration.disabled=true;
        help(box,'Start und Dauer der NeutArr-Suche sind an die Freigabe auf dem Server gebunden.');
      }
      help(box,'Frühester Start '+ref.start+' Uhr · höchstens '+ref.duration+' Minuten. Die Ressourcen und Abhängigkeiten der Originalvorlage müssen erhalten bleiben.');
    }
    help(box,'Ressourcen und Abhängigkeiten mit Komma trennen. „disks“ für Plattenarbeit, „gpu“ für Kodierung.');
    const d=actions(box);
    const days=['Mo','Di','Mi','Do','Fr','Sa','So'].map((name,i)=>field(d,name,!t.days||t.days.includes(i),'checkbox'));
    const readParams=parameters(box,t.params||{},ref);
    const a=actions(box);
    button(a,'Vorlage speichern',()=>{
      if(!t.id&&data.config.tasks.some(task=>task.id===id.value.trim()))throw new Error('Kennung ist bereits vergeben. Öffne die vorhandene Aufgabe zum Bearbeiten.');
      if(ref){
        if(!start.value||offset(start.value)<offset(ref.start))throw new Error('Start frühestens um '+ref.start+' Uhr wählen.');
        if(!ref.resources.every(key=>split(resources.value).includes(key))||!ref.deps.every(key=>split(deps.value).includes(key)))
          throw new Error('Die Originalvorlage benötigt alle vorgegebenen Ressourcen und Abhängigkeiten.');
      }
      return changes('upsert',{task:{id:t.id||id.value.trim(),kind:kind.value,target:target.value.trim(),action:action.value,
        start:start.value,latest:latest.value,duration:integer(duration,'Minuten',1,ref?.duration??720),priority:integer(priority,'Priorität',0,100),
        retries:integer(retries,'Wiederholungen',0,5),delay:integer(delay,'Pause',1,360),
        resources:split(resources.value),deps:split(deps.value),enabled:enabled.checked,after_backup:after.checked,
        days:days.flatMap((c,i)=>c.checked?[i]:[]),params:readParams()}});
    },true);
    button(a,'Abbrechen',()=>p.replaceChildren());
    box.scrollIntoView?.({block:'nearest'});
  }
  function tasks(){
    const c=data.config;
    const pane=card(root,'Aufgaben und Freigaben');
    const area=create(pane,'div');
    if(locked())lockedHelp(pane);
    else button(pane,'Aufgabe hinzufügen',()=>edit(area),true);
    if(!c.tasks.length)help(pane,'Der Zeitplan ist leer. Lege die ersten Aufgaben für den Vergleich an. Die Ausführung bleibt bis zur Hostbestätigung gesperrt.');
    const records=[];
    if(c.tasks.length>6){
      const filter=field(grid(pane),'Aufgaben durchsuchen','','search');
      const count=help(pane,c.tasks.length+' Aufgaben');
      count.setAttribute('role','status');
      filter.oninput=()=>{
        const term=filter.value.trim().toLowerCase();
        for(const [row,text] of records)row.hidden=!text.includes(term);
        count.textContent=records.filter(([row])=>!row.hidden).length+' von '+records.length+' Aufgaben';
      };
    }
    for(const t of c.tasks){
      const row=create(pane,'div','','record');
      create(row,'h3',t.id+' · '+t.start+' Uhr · '+t.duration+' Min.');
      const description=data.night36?.descriptions?.[t.id];
      records.push([row,[t.id,t.target,t.action,description].join(' ').toLowerCase()]);
      if(description)help(row,description);
      if(!t.enabled)create(row,'strong','Nicht eingeplant · ');
      create(row,'strong',data.decisions[t.id]);
      const signature=data.fingerprints[t.id];
      const approved=signature&&(data.host.approved_tasks?data.host.approved_tasks[t.id]===signature:(data.host.approved||[]).includes(signature));
      help(row,t.target+' · '+t.action+' · '+(approved?'Vorlage bestätigt':'Hostfreigabe offen'));
      const details=create(row,'details');create(details,'summary','Vorlage für die Hostprüfung');
      const {kind,target,action,params,resources}=t;
      create(details,'pre',JSON.stringify({id:t.id,...(nativeTemplate(t)?{adapter:'media36'}:{}),template:{kind,target,action,params,resources},max_minutes:t.duration,after_backup:t.after_backup},null,2));
      if(signature)help(details,'Fingerabdruck '+signature);
      const a=actions(row);
      if(!locked())button(a,'Bearbeiten',()=>edit(area,t));
      button(a,'Heute auslassen',()=>changes('skip',{id:t.id}));
      if(data.decisions[t.id]==='failed')button(a,'Erneut versuchen',()=>changes('retry',{id:t.id}));
      if(!locked())button(a,'Aus Plan entfernen',async()=>{if(await confirmation('Aufgabe entfernen?',t.id+' wird aus dem Zeitplan entfernt. Der Dienst und seine Daten bleiben erhalten.'))await changes('remove',{id:t.id});});
    }
    const list=card(root,'Dienste auf dem Host');
    table(list,['Vorlage','Erkannt','Geplant'],targets().map(key=>[key,
      data.host.containers?data.host.containers.filter(v=>v.includes(key)).join(', ')||'–':'Unbekannt',
      c.tasks.filter(t=>t.enabled&&(t.target===key||t.target.endsWith('/'+key))).map(t=>t.start).join(', ')||'–'
    ]));
  }
  function lastNight(parent,last){
    if(!last)return;
    const when=value=>{
      const ms=Date.parse(value);
      return Number.isFinite(ms)?new Date(ms).toLocaleString('de-DE',{timeZone:'Europe/Berlin',dateStyle:'medium',timeStyle:'medium'}):'–';
    };
    const labels={blocked:'Blockiert',blocked_inflight:'Blockiert bei ungeklärtem Auftrag',running:'Läuft',
      completed:'Abgeschlossen',completed_with_deferrals:'Mit Rückstellungen abgeschlossen',failed:'Fehlgeschlagen'};
    create(parent,'h3','Letzter Nachtlauf auf dem Server');
    const label=Object.hasOwn(labels,last.status)?labels[last.status]:last.status||'Unbekannt';
    create(parent,'strong',label);
    help(parent,'Start '+when(last.started)+' · Ende '+when(last.finished)+' · Berliner Zeit');
    if(last.phase||last.reason)create(parent,'p',[last.phase&&'Phase '+last.phase,last.reason&&'Grund '+last.reason].filter(Boolean).join(' · '));
    if(last.phase==='readarr_files'&&last.reason==='deadline_no_safe_cancel'){
      help(parent,'Readarr hat das Zeitlimit überschritten. Der Scan ließ sich nicht sicher abbrechen.');
      if(last.status==='blocked'&&last.inflight===false){
        help(parent,'Der Server meldet keinen offenen Auftrag mehr. Der letzte Nachtlauf bleibt als fehlgeschlagen vermerkt.');
      }
    }
    if(last.inflight)create(parent,'p','Ein Auftrag ist möglicherweise noch aktiv. Prüfe den Dienst vor einem erneuten Start.','notice');
  }
  function followUp62(parent,report){
    if(!report?.started)return;
    const b=report.budget,items=report.items||{};
    const names={tdarr_video:'Tdarr',neutarr_evening:'NeutArr vorab',neutarr_tail:'NeutArr Nachsuche',
      lidarr_files:'Lidarr',readarr_files:'Readarr',chaptarr_files:'Chaptarr',bookshelf_files:'Bookshelf',
      jellyfin_library:'Jellyfin-Bibliothek'};
    const labels={caught_up:'Nachgeholt',native_success:'Eigener Dienstplan erfolgreich',
      native_end_only:'Dienst meldet Ende, Erfolg offen',next_slot:'Im nächsten regulären Fenster erneut prüfen',
      review:'Freigabe oder Rückmeldung prüfen'};
    const rows=Object.entries(items).filter(([k,v])=>Object.hasOwn(names,k)&&Object.hasOwn(labels,v));
    if(!b&&!rows.length)return;
    create(parent,'h3','Laufzeit und Nachholung');
    help(parent,'Medienlauf vom '+date(report.started));
    if(b){
      const info={fixed:'Volles Zeitfenster bereits eingeplant.',watching:'Fortschritt wird berücksichtigt.',
        no_progress:'Kein neuer Fortschritt für eine Verlängerung.',locked:'Verlängerung gesperrt.',
        extended:'Zeit bei bestätigtem Fortschritt verlängert.'};
      create(parent,'p','Jellyfin-Bibliothek · '+b.steps+' Verlängerungen · Frist '+date(b.deadline)+' · Grenze '+date(b.limit));
      help(parent,(info[b.reason]||'')+(b.pressure?' MusicBrainz begrenzt die Abfragen.':''));
    }
    if(rows.length)table(parent,['Aufgabe','Nachweis oder nächster Schritt'],rows.map(([k,v])=>[names[k],labels[v]]));
  }
  function mediaReport62(parent,report){
    if(!report)return;
    const box=create(parent,'section','','record');
    const title=create(box,'h3','Jellyfin und MusicBrainz');
    title.id='media62-report';
    box.setAttribute('aria-labelledby',title.id);
    const zone=data.config.zone;
    const formatter=new Intl.DateTimeFormat('de-DE',{timeZone:zone,dateStyle:'medium',timeStyle:'medium'});
    const validTime=t=>Number.isSafeInteger(t)&&t>0&&t<=8640000000000;
    const format=t=>validTime(t)?formatter.format(t*1000):'Unbekannt';
    const count=value=>Number.isSafeInteger(value)&&value>=0?value.toLocaleString('de-DE'):'–';
    const pause=report.pause;
    if(pause===0||validTime(pause)&&pause<=Date.now()/1000){
      help(box,'Keine Abfragepause für MusicBrainz aktiv.');
    }else if(validTime(pause)){
      create(box,'p','Books & Audio pausiert MusicBrainz-Abfragen bis '+format(pause)+' ('+zone+').','notice');
    }else{
      create(box,'p','Abfragepause für MusicBrainz unbekannt.','notice');
    }
    if(!validTime(report.at)){
      help(box,'Noch kein Protokollbericht von Jellyfin verfügbar.');
      return;
    }
    help(box,'Jellyfin-Protokoll bis '+format(report.at)+' ('+zone+')');
    if(report.stale)create(box,'p','Der Bericht ist veraltet. Die Werte beziehen sich auf den letzten erfassten Stand.','notice');
    if(report.partial)create(box,'p','Das Protokoll ist unvollständig. Die tatsächlichen Zahlen können höher liegen.','notice');
    create(box,'p','MusicBrainz-Überlastungen · '+count(report.limits)+' in 24 Stunden · '+count(report.recent)+' in den letzten 5 Minuten');
    if(validTime(report.last))help(box,'Letzte Überlastung am '+format(report.last));
    const files=Array.isArray(report.files)?report.files.slice(0,100).filter(f=>
      typeof f?.name==='string'&&f.name.length>0&&f.name.length<=160&&!/[\/\\]/.test(f.name)):[];
    if(!files.length){
      help(box,report.total===0?'Im erfassten Zeitraum sind keine auffälligen Dateien verzeichnet.':'Dateihinweise nicht verfügbar.');
      return;
    }
    const reasons={probe:'Keine Streams erkannt',invalid:'Ungültige Daten',truncated:'Unvollständige Datei'};
    const group=create(box,'details');
    create(group,'summary','Auffällige Dateien · '+files.length+' von '+count(report.total));
    help(group,'Die Hinweise allein belegen keinen Defekt. Diese Prüfung verändert oder löscht keine Dateien.');
    table(group,['Dateiname','Letzter Hinweis','Meldungen','Zuletzt gemeldet'],files.map(f=>[
      f.name,Object.hasOwn(reasons,f.reason)?reasons[f.reason]:'Unbekannter Hinweis',count(f.count),format(f.at)
    ]));
  }
  function tdarrExchange(parent,report){
    const box=create(parent,'section','','record');
    const title=create(box,'h3','Tdarr-Sammelaustausch');
    title.id='tdarr39-report';
    box.setAttribute('aria-labelledby',title.id);
    const labels={ready:'Bereit',collecting:'Dateien werden vorbereitet',publishing:'Austausch läuft',
      completed:'Austausch abgeschlossen',deferred:'Austausch verschoben',failed:'Austausch fehlgeschlagen',unknown:'Status unbekannt'};
    const services={sonarr:'Sonarr',radarr:'Radarr',whisparr:'Whisparr','whisparr-v3':'Whisparr v3'};
    if(report==null){
      create(box,'strong','Die Installation auf dem Server ist noch nicht bestätigt.');
    }else{
      const {state,at,prepared,published,stops}=report;
      const stamp=new Date(Number.isFinite(at)?at*1000:NaN);
      const valid=typeof state==='string'&&Object.hasOwn(labels,state)&&Number.isFinite(at)&&at>0&&Number.isFinite(stamp.getTime())&&
        [prepared,published].every(v=>Number.isSafeInteger(v)&&v>=0)&&
        Object.keys(services).every(key=>[0,1].includes(stops?.[key]));
      if(valid){
        const style=state==='completed'?'badge good':['failed','deferred','unknown'].includes(state)?'badge warning':'badge';
        create(box,'span',labels[state],style);
        const when=stamp.toLocaleString('de-DE',{timeZone:'Europe/Berlin',dateStyle:'medium',timeStyle:'medium'});
        const details=create(box,'dl','','case-facts');
        create(details,'dt','Serverbeleg');
        create(create(details,'dd'),'time',when+' · Berliner Zeit').dateTime=stamp.toISOString();
        create(details,'dt','Dateien');
        create(details,'dd',prepared+' vorbereitet · '+published+' ausgetauscht');
        create(details,'dt','Stopps');
        create(details,'dd',Object.entries(services).map(([key,name])=>name+' '+stops[key]).join(' · '));
      }else create(box,'strong','Status unbekannt. Der Serverbeleg ist unvollständig oder ungültig.');
    }
    help(box,'Tdarr bereitet die Dateien einzeln vor. Für den gemeinsamen Austausch muss der Server jeden betroffenen Dienst höchstens einmal stoppen.');
  }
  function protectedValues(info,comparison,display){
    const box=card(root,'Geschützte Servereinstellungen');
    const source=info.source==='collector'?'Lokaler Prüfbericht':info.source==='direct'?'Direkt vom Server':'Messwerte fehlen';
    help(box,source+(Number.isFinite(info.timestamp)?' · '+date(info.timestamp)+' · '+data.config.zone:''));
    if(data.managed40)help(box,'Die geschützten Grenzwerte werden direkt vom Server gemeldet.');
    else help(box,'Die Freigaben unter „Zeiten & Vorschau“ beschreiben den erwarteten Zustand. Die Übernahme ändert weder Serverrechte noch die Einplanung von „tdarr_video“. Die Tdarr-Grenzen bearbeitest du unter „Aufgaben“.');
    const rows=info.rows||[],different=rows.filter(r=>r.state==='different');
    comparison(box,rows,['Einstellung','Sollwert','Serverwert','Vergleich']);
    if(data.managed40)return;
    if(info.reason)create(box,'p',info.reason,'notice');
    const complete=rows.length===10&&new Set(rows.map(r=>r.id)).size===10&&rows.every(r=>['match','different'].includes(r.state));
    if(data.config.mode!=='compare'||!complete||!different.length||different.length!==info.changes||
        typeof info.fingerprint!=='string'||!/^[a-f0-9]{64}$/.test(info.fingerprint))return;
    const summary=different.map(r=>(r.label||r.id)+' '+display(r.expected,r.id)+' → '+display(r.actual,r.id)).join(' · ');
    button(actions(box),'Serverwerte in Entwurf übernehmen',async()=>{
      if(!await confirmation('Serverwerte in den Entwurf übernehmen?',summary+'. Die Servereinstellungen und die Ausführung bleiben unverändert.','Entwurf speichern'))return;
      if(!box.isConnected||data.night36?.protected37!==info)return;
      await changes('protected37',{confirm:true,fingerprint:info.fingerprint});
      if(tab==='night'){
        const notice=create(root,'p','Serverwerte im Entwurf gespeichert. Der Zeitplan auf dem Server bleibt unverändert.','notice success');
        notice.setAttribute('role','status');
        root.prepend(notice);
        notice.scrollIntoView?.({block:'nearest'});
      }
    },true);
  }
  function execution(parent){
    const host=data.execution38;
    if(!host)return;
    const article=create(parent,'section','','record');
    create(article,'h3','Ausführung auf dem Server');
    const diagnostic=host.mode==='check'||data.host?.compare_only40===true;
    const title=!host.connected?'Keine Verbindung':diagnostic?'Prüfbetrieb':host.ready?'Ausführung bereit':'Ausführung gesperrt';
    create(article,'span',title,host.connected&&host.ready&&!diagnostic?'badge good':'badge warning');
    help(article,'Vorlagen am Server freigegeben · '+host.approved+' von '+host.required+' · davon geprüft '+host.verified);
    if(diagnostic)help(article,'Diese Verbindung kann nur eine Testquittung erstellen. Sie kann keine Wartung starten.');
    if(data.config.mode==='compare')help(article,'Im Parallelvergleich bleibt der bisherige Zeitplan zuständig.');
    if(data.host?.downloads40){
      for(const [key,label] of [['sabnzbd','SABnzbd'],['tidarr','Tidarr']]){
        const status=data.host.downloads40[key];
        help(article,label+' · '+(status==='idle'?'Keine aktiven Downloads':status==='busy'?'Belegt oder pausiert':'Aktivität ungeklärt'));
      }
    }
    for(const reason of host.gaps||[])help(article,reason);
    const proof=host.test;
    if(proof?.verified){
      create(article,'p','Testauftrag quittiert · '+date(proof.at)+' · '+(proof.mode==='host'&&!diagnostic?'Ausführungsdienst':'Prüfdienst'));
      help(article,'Auftrag '+proof.id+' · Bisheriger Timer '+(proof.timer_active===true?'aktiv':proof.timer_active===false?'inaktiv':'unbekannt'));
    }else help(article,'Für diese Verbindung fehlt eine bestätigte Testquittung.');
    if(host.connected)button(actions(article),'Ausführung testen',async()=>{
      if(!await confirmation('Testauftrag senden?','Der Server erstellt eine Quittung. Zeitplan, Timer und Medien bleiben unverändert.','Verbindung testen'))return;
      const result=await call('probe38',{revision:data.revision,confirm:true});
      if(!result?.ok||!result.test?.verified)throw Error('Keine gültige Testquittung erhalten.');
      await render();
    });
  }
  function managed(top){
    const status=data.managed40;
    const label={'media-nightly':'NeutArr und Mediennacht','stacks-backup':'Kopia-Sicherung','snapraid-guard':'SnapRAID und Speicherwartung','storage-maintenance-retry':'Nachholprüfung'};
    const states={idle:'Eingeplant',pending:'Start vorgemerkt',started:'Übergeben',failed:'Fehlgeschlagen',skipped:'Übersprungen',running:'Läuft',done:'Aufruf beendet'};
    create(top,'p',status.ready?(data.config.paused?'Medien pausiert · Sicherungen und Speicherwartung aktiv':'Zeitplan aktiv'):(status.connected?'Planänderung oder Sperre prüfen':'Kein aktueller Zeitplanbeleg vom Server'),status.ready?'badge good':'notice error');
    if(status.connected){
      help(top,'Rückmeldung vom '+date(status.updated)+' · Europe/Berlin');
      table(top,['Auftrag','Nächster Start','Letzter Termin','Status'],Object.entries(label).map(([k,name])=>{
        const row=status.jobs[k];
        const text=states[row.status];
        return [name,row.next?date(row.next):'–',row.last_slot?.replace('T',' ')||'–',row.enabled?text:'Pausiert oder gesperrt'];
      }));
      const proof=status.receipt59||status.completion71,snap=proof?.snapraid,follow=proof?.lidarr;
      const historical=proof?.historical===true;
      if(Number.isFinite(proof?.checked)){
        const seconds=data.night69?.facts?.receipt_age_seconds??Math.max(0,status.updated-proof.checked);
        help(top,(historical?'Früherer Abschluss für diesen Termin · keine aktuelle Messung':'Letzte Messung')+
          ' · '+date(proof.checked)+(Number.isFinite(seconds)?' · '+seconds+' s alt':''));
      }
      if(snap){
        const result=snap.status==='synchronized'?'Abgleich bestätigt':'Bestand unverändert';
        create(top,'p','SnapRAID · '+result+' · '+date(snap.finished),historical?'badge':'badge good');
        help(top,snap.equal.toLocaleString('de-DE')+' gleiche Dateien · Keine offenen Differenzen bei Abschluss · '+snap.restarted+' Dienste wieder gestartet');
      }else if(status.jobs['snapraid-guard'].status==='done'){
        help(top,'Für diesen Termin fehlt ein bestätigter SnapRAID-Abschluss. Der Zeitplan allein belegt keinen Abgleich.');
      }
      if(follow){
        const results={failed:'Fehlgeschlagen',running:'Läuft',exited:'Beendet, Ergebnis offen',verified:'Beide Prüfschritte bestätigt',deferred:'Zurückgestellt'};
        create(top,'p','Lidarr-Dublettenprüfung · '+(historical?'Letzter Stand · ':'')+results[follow.status]+' · '+date(follow.finished||follow.started),
               follow.status==='failed'&&!historical?'notice error':'notice');
        if(follow.status==='deferred'){
          const reasons={busy:'Dienst belegt',clients_unavailable:'Download-Dienste nicht erreichbar',storage:'Speicher gesperrt',
            backup:'Sicherung läuft',playback:'Wiedergabe aktiv',timeout:'Zeitfenster abgelaufen',snapraid:'SnapRAID aktiv',downloads:'Downloads aktiv'};
          help(top,'Rückstellung · '+(reasons[follow.cause]||'Grund vom Dienst nicht gemeldet'));
        }
      }else if(snap&&!historical&&proof.lidarr_expected===false){
        help(top,'Lidarr-Nachlauf ist nicht eingerichtet oder gesperrt.');
      }else if(snap&&!historical&&data.night69?.facts?.lidarr_tail==='unverified'){
        create(top,'p','Nach 15 Minuten fehlt der erwartete Beleg für den Lidarr-Nachlauf.','notice');
      }
    }
    help(top,'Die Serverkomponente von Books & Audio übernimmt die Zeitsteuerung. Ein laufender Auftrag wird durch Pausieren nicht abgebrochen. Sicherung, Speicherprüfung und Nachholversuche bleiben geschützt.');
    const bar=actions(top);
    button(bar,data.config.paused?'Medienlauf fortsetzen':'Medienlauf pausieren',async()=>{
      await changes(data.config.paused?'resume':'pause');
    });
    button(bar,'Aktualisieren',render);
  }
  function advice69(parent){
    const report=data.night69;
    if(!report)return;
    const box=create(parent,'section','','record');
    create(box,'h3','Planprüfung und Tagesüberblick');
    if(report.error){create(box,'p',report.error,'notice');return;}
    const facts=report.facts||{}, daily=report.daily||{};
    const status={verified:'bestätigt',synchronized:'synchronisiert',unchanged:'unverändert',
      unverified:'Beleg fehlt',expired:'Nachweisfenster beendet',disabled:'pausiert',pending:'Termin offen',idle:'eingeplant',
      started:'übergeben',running:'läuft',failed:'Fehler',skipped:'übersprungen',archived:'früherer Abschluss belegt',deferred:'zurückgestellt',
      blocked:'blockiert',not_run:'planmäßig entfallen'};
    const parts=[];
    if(Number.isFinite(facts.verified))parts.push(facts.verified+' Phasen bestätigt');
    if(Number.isFinite(facts.unresolved))parts.push(facts.unresolved+' ungeklärt');
    if(Number.isFinite(facts.deferred))parts.push(facts.deferred+' zurückgestellt');
    if(Number.isFinite(facts.risks))parts.push(facts.risks+' Risiken im Plan');
    if(facts.backup)parts.push('Kopia '+(status[facts.backup]||'offen'));
    if(facts.snapraid)parts.push('SnapRAID '+(status[facts.snapraid]||'offen'));
    if(facts.storage)parts.push('Speicherwartung '+(status[facts.storage]||'offen'));
    if(facts.lidarr_tail)parts.push('Lidarr-Nachlauf '+(status[facts.lidarr_tail]||'offen'));
    if(facts.neutarr_tail)parts.push('NeutArr-Nachlauf '+(status[facts.neutarr_tail]||'offen'));
    if(parts.length)create(box,'p',parts.join(' · '));
    if(facts.receipts&&facts.receipts!=='current')help(box,'Der aktuelle Phasenbericht fehlt oder ist unvollständig.');
    function show(target,name,result){
      target.replaceChildren();
      create(target,'strong',name+(result?.ok&&result.model?' · '+result.model:''));
      create(target,'p',result?.text||'Keine Bewertung verfügbar.',result?.ok?'':'notice');
    }
    if(daily.at)show(create(box,'div'),'Letzte automatische Auswertung vom '+date(daily.at),daily);
    if(!report.enabled){
      help(box,'Für KI-Hinweise unter „Probleme und Reparaturen“ den Nachtlauf aktivieren und „KI-Bewertung“ auf „Auf Anfrage“ oder „Automatisch“ stellen.');
      return;
    }
    help(box,'Die Anfrage sendet freigegebene Zähler und Belege an das für die Aufgabe gewählte KI-Modell. Hinweise ändern weder Zeitplan noch Sperren.');
    if(report.auto&&data.config.reports?.daily)help(box,'Automatische Auswertung ab '+data.config.reports.daily+' Uhr beim nächsten Prüflauf.');
    const bar=actions(box), result=create(box,'div');
    result.setAttribute('role','status');
    const inputs=[];
    for(const [action,title] of [['suggest','Zeitplan prüfen'],['summary69','Letzte 24 Stunden zusammenfassen']]){
      inputs.push(button(bar,title,async()=>{
        inputs.forEach(b=>b.disabled=true);
        result.textContent='Belege werden ausgewertet …';
        try{
          const response=await call(action,{revision:data.revision});
          show(result,action==='suggest'?'KI-Hinweis zum Zeitplan':'KI-Tagesüberblick',response);
        }catch(e){result.textContent='';throw e;}
        finally{inputs.forEach(b=>b.disabled=false);}
      }));
    }
  }
  function night(){
    const n=data.night36,c=data.config;
    const overview=card(root,data.managed40?'Nachtlauf und letzte Ergebnisse':'Nachtlauf im Vergleich');
    help(overview,'Medienplan in '+c.zone+' · Geschützte Termine in Berliner Ortszeit. Sicherung, SnapRAID und Speicherwartung bleiben auf dem Host gesteuert.');
    const states={match:'Stimmt überein',different:'Abweichung',unavailable:'Nicht prüfbar',missing:'Fehlt',extra:'Zusätzlich',disabled:'Pausiert'};
    function display(value,id){
      if(id==='maintenance.weekly_scrub_day'&&Number.isInteger(value)&&weekdays[value])return weekdays[value][1];
      return value===true?'Ja':value===false?'Nein':Array.isArray(value)?value.join(', '):value===''?'–':value;
    }
    function comparison(group,entries,head=['Vorgang','Erwartet','Festgestellt','Vergleich']){
      const body=table(group,head,entries.map(r=>[
        r.label||r.id,display(r.expected,r.id),display(r.actual,r.id),''
      ]));
      entries.forEach((entry,i)=>{
        const status=body.rows[i].cells[3];
        create(status,'span',states[entry.state]||entry.state,entry.state==='match'?'badge good':'badge warning');
      });
    }
    if(!data.managed40)execution(overview);
    advice69(overview);
    lastNight(overview,n.protected37?.last);
    followUp62(overview,data.host?.night62);
    mediaReport62(overview,data.media62);
    tdarrExchange(overview,n.tdarr39);
    for(const gap of n.gaps||[])create(overview,'p',gap,'notice');
    const protectedIds=new Set(n.protected37?.rows?.map(row=>row.id));
    const actual=n.actual?.filter(row=>!protectedIds.has(row.id));
    for(const [title,entries] of [['Geschützte Hosttermine',actual],['Medienaufgaben',n.media]]){
      if(!entries?.length)continue;
      const group=create(overview,'details','','record');
      group.open=entries.length<=6;
      const count=entries.filter(item=>item.state==='match').length;
      create(group,'summary',title+' · '+count+' von '+entries.length+' stimmen überein');
      comparison(group,entries);
    }
    if(n.calendar?.length){
      const calendar=create(overview,'details','','record');
      create(calendar,'summary','Geplante Reihenfolge · Berliner Ortszeit');
      table(calendar,['Uhrzeit','Vorgang'],n.calendar.map(row=>[row.time,row.label||row.id]));
    }
    if(n.policies&&Object.keys(n.policies).length){
      const rules=create(overview,'details','','record');
      create(rules,'summary','Wie der Host die Wartung absichert');
      for(const [title,description] of Object.entries(n.policies)){
        create(rules,'h3',title);
        help(rules,description);
      }
    }
    if(n.protected37)protectedValues(n.protected37,comparison,display);
    if(window.BAnight65&&data.night65)window.BAnight65(root,data,call,render);
    if(data.managed40)return;
    const preset=n.preset;
    if(!preset)return;
    const box=card(root,'Vorlage für den Nachtlauf');
    help(box,'Vorschau der Zeitgrenzen und Aufgaben. Die Übernahme speichert einen Entwurf für den Parallelvergleich. Dabei startet kein Auftrag.');
    const keys=Object.keys(limits).filter(k=>k in preset),changeCount=keys.filter(k=>c[k]!==preset[k]).length;
    const times=create(box,'details','','record');
    times.open=changeCount>0;
    create(times,'summary','Zeitgrenzen und Platzreserve · '+(changeCount===1?'1 Änderung':changeCount?changeCount+' Änderungen':'unverändert'));
    table(times,['Einstellung','Gespeichert','Vorlage'],keys.map(k=>[limits[k],c[k],preset[k]]));
    const tasksById=new Map(c.tasks.map(t=>[t.id,t]));
    const additions=preset.tasks.filter(t=>!tasksById.has(t.id)).length;
    create(box,'h3','Aufgaben der Vorlage');
    help(box,additions+' neu · '+c.tasks.length+' bereits im Plan. Bei gleicher Kennung bleibt die gespeicherte Aufgabe erhalten, bis du „Ersetzen“ auswählst.');
    const list=create(box,'details','','record');
    create(list,'summary',preset.tasks.length+' Aufgaben prüfen'+(c.mode==='compare'&&additions<preset.tasks.length?' und Ersetzungen auswählen':''));
    list.open=preset.tasks.length<=6;
    const body=table(list,['Aufgabe','Startfenster · Dauer','In der Vorlage','Übernahme'],[]);
    const replacements=[];
    for(const t of preset.tasks){
      const current=tasksById.get(t.id),row=create(body,'tr'),cell=create(row,'td');
      create(cell,'strong',t.id);
      if(n.descriptions?.[t.id])help(cell,n.descriptions[t.id]);
      const details=create(cell,'details');
      create(details,'summary','Aufgabendetails');
      if(current){
        create(details,'strong','Gespeichert');
        create(details,'pre',JSON.stringify(current,null,2));
      }
      create(details,'strong','Vorlage');
      create(details,'pre',JSON.stringify(t,null,2));
      create(row,'td',t.start+' – '+t.latest+' · '+t.duration+' Min.');
      create(row,'td',t.enabled?'Eingeplant':'Nicht eingeplant');
      const use=create(row,'td');
      if(!current)use.textContent='Neu';
      else if(c.mode==='compare'){
        const replace=field(use,'Ersetzen',false,'checkbox');
        replace.setAttribute('aria-label',t.id+' ersetzen');
        replacements.push([t.id,replace]);
      }else use.textContent='Vorhanden';
    }
    if(c.mode!=='compare'){lockedHelp(box);return;}
    help(box,'Alle übrigen Aufgaben, Meldungen, Schutztermine, die Zeitzone und der Prüftakt bleiben erhalten. Die Vorlage setzt die oben gezeigten Zeitgrenzen und die Platzreserve.');
    button(actions(box),'Vorlage in Entwurf übernehmen',async()=>{
      const replace_ids=replacements.filter(([,input])=>input.checked).map(([id])=>id);
      const summary=replace_ids.length?'Ausgewählte Aufgaben ersetzen · '+replace_ids.join(', ')+'.':'Alle vorhandenen Aufgaben bleiben erhalten.';
      const added=additions===1?'Eine neue Aufgabe':additions+' neue Aufgaben';
      if(await confirmation('Entwurf für den Vergleich speichern?',added+', Zeitgrenzen und Platzreserve übernehmen. '+summary+' Die Hosttermine bleiben unverändert.','Entwurf speichern')){
        await changes('preset36',{confirm:true,replace_ids});
        if(tab==='night'){
          const notice=create(root,'p','Entwurf gespeichert. Du kannst die Vorlage unter „Aufgaben“ anpassen.','notice success');
          notice.setAttribute('role','status');
          root.prepend(notice);
          notice.scrollIntoView?.({block:'nearest'});
        }
      }
    },true);
  }
  function times(){
    const box=card(root,'Zeitgrenzen und Ressourcen'),n=data.night36;
    if(locked())lockedHelp(box);
    const bounds={interval:[10,3600],min_free:[200,100000],retry_interval:[15,165],retry_limit:[1,8],
      conflict_delay:[30,165],conflict_limit:[1,2],weekly_scrub_day:[0,6]};
    function settings(parent,labels,values,protection=false){
      const g=grid(parent),reads=[];
      for(const [k,label] of Object.entries(labels)){
        const value=values[k];
        const type=k==='weekly_scrub_day'?'select':k==='full_scrub_date'?'date':typeof value==='boolean'?'checkbox':
          typeof value==='number'?'number':/^\d\d:\d\d$/.test(value)?'time':'text';
        const group=create(g,'div');
        const input=field(group,label,value,type,weekdays);
        input.name=(protection?'protection36.':'')+k;
        input.disabled=locked();
        input.required=!['checkbox','date'].includes(type);
        if(protection&&type==='number'&&!bounds[k])bounds[k]=[1,86400];
        if(bounds[k]&&type==='number')[input.min,input.max]=bounds[k];
        if(k==='retry_interval')input.step=15;
        if(['retry_start','retry_end'].includes(k)){input.min='04:15';input.max='07:00';input.step=900;}
        if(protection&&n.help?.[k])help(group,n.help[k]);
        reads.push(()=>{
          if(!input.checkValidity()){input.focus();throw new Error(label+' · '+input.validationMessage);}
          const v=type==='checkbox'?input.checked:type==='select'?Number(input.value):
            type==='number'?integer(input,label,...(bounds[k]||[])):input.value.trim();
          return [k,v];
        });
      }
      return ()=>Object.fromEntries(reads.map(read=>read()));
    }
    help(box,'Strengere Grenzen der einzelnen Aufgaben und des Hosts gelten weiter. Änderungen hier lassen die festen Aufgabenparameter unverändert.');
    const readTimes=settings(box,limits,data.config);
    let readProtection;
    if(n?.protection){
      create(box,'h3','Sicherung, SnapRAID und Speicherwartung');
      help(box,'Diese Angaben dienen der Vorschau und dem Vergleich. Die Timer auf dem Host bleiben unverändert. Laufende Wartung sperrt betroffene Aufgaben weiterhin.');
      const expected=['expect_storage_enabled','expect_sync_enabled','expect_tdarr_enabled'];
      const labels=keys=>Object.fromEntries(keys.map(key=>[key,n.fields?.[key]||key]));
      const schedule=settings(box,labels(Object.keys(n.protection).filter(key=>!expected.includes(key))),n.protection,true);
      const switches=expected.filter(key=>typeof n.protection[key]==='boolean');
      readProtection=schedule;
      if(switches.length){
        create(box,'h3','Erwartete Freigaben auf dem Server');
        help(box,'Die Schalter ändern den Sollvergleich. Ob eine Aufgabe ausgeführt werden darf, entscheidet der Server.');
        const permissions=settings(box,labels(switches),n.protection,true);
        readProtection=()=>({...schedule(),...permissions()});
      }
    }
    if(!locked())button(actions(box),'Zeitgrenzen speichern',()=>{
      const settings=readTimes();
      if(readProtection)settings.protection36=readProtection();
      return changes('configure',{settings});
    },true);
    const plan=card(root,'Vorschau der nächsten sieben Nächte');
    if(n?.calendar?.length)help(plan,'Unter „Nachtlauf & Vorlage“ stehen die geschützten Termine in Berliner Ortszeit und der Vergleich mit den Hostzeiten.');
    else if(data.protected)help(plan,'Geschützte Zeitfenster · Stack-Sicherung '+data.protected.backup+' · SnapRAID '+data.protected.snapraid+' · Speicherwartung ab '+data.protected.storage);
    if(!data.preview.length){help(plan,'Keine Aufgaben eingeplant.');return;}
    help(plan,'Die Vorschau rechnet mit einem Start zum frühesten Termin. Bei gemeinsamen Ressourcen oder Abhängigkeiten warten Aufgaben aufeinander.');
    const nights=new Map();
    for(const row of data.preview){
      const key=row.night||date(row.start).split(',')[0];
      if(!nights.has(key))nights.set(key,[]);
      nights.get(key).push(row);
    }
    for(const [day,rows] of nights){
      const group=create(plan,'details','','record');
      const short=rows.filter(r=>!r.budget).length;
      group.open=nights.size===1;
      create(group,'summary',day+' · '+rows.length+' Aufgaben'+(short?' · zu wenig Zeit für '+short:''));
      const body=table(group,['Aufgabe','Frühester Start','Spätester Start','Ende bei frühem Start','Reserve'],[]);
      for(const r of rows.sort((a,b)=>a.start-b.start)){
        const row=create(body,'tr'),item=create(row,'td',r.id);
        if(r.overlap?.length){
          const overlaps=create(item,'details');
          create(overlaps,'summary','Überschneidungen · '+r.overlap.length);
          help(overlaps,r.overlap.join(', '));
        }
        create(row,'td',date(r.start));
        create(row,'td',r.latest&&r.budget?date(r.latest):'–');
        create(row,'td',date(r.finish));
        create(row,'td',r.budget?r.margin+' Min.':'Budget zu kurz');
      }
    }
  }
  function reports(){
    const cfg=data.config.reports, box=card(root,'Berichte und Kanäle'),g=grid(box);
    const daily=field(g,'Täglich',cfg.daily,'time'),weekly=field(g,'Wochenbericht (optional)',cfg.weekly,'time');
    const weekday=field(g,'Wochentag',cfg.day??0,'select',weekdays);
    if(data.channels70?.length){
      create(box,'h3','Letzte Zustellung je Berichtskanal');
      help(box,'Die Annahme durch den Dienst bestätigt noch keinen Empfang auf dem Gerät. Ältere Versuche bleiben im Verlauf erhalten.');
      const labels={sent:'Angenommen',done:'Angenommen',failed:'Abgelehnt',error:'Fehler',unknown:'Unbestätigt',timeout:'Keine Antwort'};
      for(const row of data.channels70){
        create(box,'p',[row.channel,row.kind,'#'+row.seq,date(row.stamp),labels[row.state]||'Offen'].filter(Boolean).join(' · '),
               ['sent','done'].includes(row.state)?'help':'notice error');
      }
    }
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
    if(!data.night36&&data.execution38)execution(card(root,'Hostverbindung'));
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
    if(data.previous)button(a,'Vorherige Konfiguration laden',async()=>{
      if(await confirmation('Vorherigen Stand wiederherstellen?','Der gespeicherte Plan einschließlich Aufgaben und Meldungen wird ersetzt. Die Planung pausiert.','Wiederherstellen'))await changes('restore');
    });
    advice69(box);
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
    if(data.managed40){
      if(!['night','reports','activity'].includes(tab))tab='night';
      const box=card(root,'Wartung mit Books & Audio');
      managed(box);
      const nav=actions(box);
      for(const [id,title] of [['night','Nachtlauf'],['activity','Betrieb & Importe'],['reports','Meldungen']])
        button(nav,title,()=>{tab=id;return render();},id===tab).setAttribute('aria-pressed',String(tab===id));
      ({night,activity,reports})[tab]();
      return;
    }
    const top=card(root,data.config.mode==='compare'?'Parallelvergleich':'Eigene Planung');
    help(top,data.host.timestamp?'Hostbericht vom '+date(data.host.timestamp)+' · '+data.host.free_gib+' GiB frei':'Hostbericht fehlt. Plattenarbeit und Serverbefehle bleiben gesperrt.');
    const a=actions(top);
    const tabs=[['tasks','Aufgaben'],['times','Zeiten & Vorschau'],['comparison','Vergleich & Laufbericht'],['activity','Betrieb & Importe'],['reports','Meldungen']];
    if(data.night36)tabs.splice(1,0,['night','Nachtlauf & Vorlage']);
    else if(tab==='night')tab='tasks';
    for(const [id,title] of tabs){
      button(a,title,()=>{tab=id;return render();},id===tab).setAttribute('aria-pressed',String(tab===id));
    }
    button(a,data.config.paused?'Planung fortsetzen':'Nach Auftrag pausieren',()=>changes(data.config.paused?'resume':'pause'));
    ({tasks,night,times,comparison,reports,activity})[tab]();
  }
  await render();
};
