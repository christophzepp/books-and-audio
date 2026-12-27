/* No network requests to helper services when this section is opened. */
window.BAhelpers23 = async function(host,call,focus,refresh,compare) {
  'use strict';
  function el(root,tag,text='',cls='') {
    const n=document.createElement(tag); n.textContent=text; n.className=cls; root.append(n); return n;
  }
  const note=(root,text)=>el(root,'p',text,'help');
  const box=root=>el(root,'div','','schedule-fields');
  const output=(root,value)=>{
    const text=el(root,'pre',typeof value==='string'?value:JSON.stringify(value,null,2),'case-evidence');
    text.style.whiteSpace='pre-wrap';text.style.overflowWrap='anywhere';text.style.maxHeight='22rem';text.style.overflow='auto';
  };
  function field(root,label,value,type='text'){
    const n=el(el(root,'label',label),'input');n.type=type;
    if(type==='checkbox')n.checked=!!value;else n.value=value??'';
    return n;
  }
  function button(root,label,fn) {
    const b=el(root,'button',label,'secondary');b.type='button';
    b.onclick=async()=>{
      b.disabled=true;error.replaceChildren();
      try{await fn()}catch(e){error.textContent=e.message||'Anfrage fehlgeschlagen.'}
      finally{b.disabled=false}
    };
    return b;
  }
  const send=(a,p={})=>call('helpers.'+a,p);
  let error;
  function paint(cfg) {
    host.replaceChildren();
    const ask=(a,p={})=>send(a,{revision:cfg.revision,...p});
    el(host,'h4','Fehlgeschlagene Importe untersuchen');
    note(host,'Prüft die aktuelle Lidarr-Warteschlange und die gemeldeten Titel. Die KI-Aufgabe „Importarr“ schlägt eine Ausgabe vor. Du kannst einzelne Titel auf Arbeitskopien korrigieren. Den Import gibst du separat frei.');
    let choose;
    if (cfg.jobs.some(j=>j.checkable)) {
      const row=box(host), job=el(el(row,'label','Download'),'select');
      for(const j of cfg.jobs.filter(j=>j.checkable)) el(job,'option',j.title).value=j.id;
      const result=el(host,'div');
      let compareButton;
      job.onchange=()=>{
        result.replaceChildren();
        if(compareButton)compareButton.hidden=!cfg.jobs.find(r=>r.id===job.value)?.correctable;
      };
      const check=async ai=>{
        const id=job.value;
        result.replaceChildren();
        const r=await ask('agent',{id,ai});
        if(job.value!==id)return;
        el(result,'strong',({timing:'Noch keine Titel',mapping:'Zuordnung prüfen',env:'Speicher und Zugriffsrechte prüfen',clean:'Keine Ablehnung gemeldet'})[r.classification]||'Manuell prüfen');
        note(result,r.count+' Titel · '+r.reason);
        if(r.advice)note(result,r.advice);
        for(const [index,turn] of (r.rounds||[]).entries())note(result,[index+1+'. '+turn.label,turn.reason].filter(Boolean).join(' · '));
        if(r.suggestion)el(result,'p','Vorschlag für das Album „'+r.suggestion+'“');
        if(r.manual)note(result,r.manual);
        if(r.removal){
          const x=r.removal;
          note(result,x.artist+' · '+x.album+' · '+x.indexer+' · '+x.title);
          note(result,'Vorschlag fünf Minuten gültig. Entfernt die Veröffentlichung aus der Lidarr-Warteschlange und sperrt sie. Die Clientdateien bleiben erhalten.');
          button(result,'Veröffentlichung sperren und aus der Liste entfernen',async()=>{
            if(job.value!==id||!confirm('„'+x.title+'“ von '+x.indexer+' in Lidarr sperren und aus der Warteschlange entfernen?'))return;
            const done=await ask('agent',{id,ticket:x.ticket,handoff:'remove_release',confirm:true});
            result.replaceChildren();note(result,'Sperre '+done.blocked+' bestätigt. Dateien erhalten.');
          });
        }
        if(r.proposal)note(result,r.proposal.tracks+' Titel · Ausgabe '+r.proposal.edition+' · Keine Änderungen gesendet');
        if(r.proposal?.ticket){
          const ticket=r.proposal.ticket;
          const handoff=el(result,'div');
          button(handoff,'Empfehlung zur Titelprüfung übernehmen',async()=>{
            const data=await ask('agent',{id,ticket,handoff:'tracks'});
            if(job.value!==id)return;
            handoff.replaceChildren();
            el(handoff,'strong',data.artist+' · '+data.album+' · Ausgabe '+data.edition);
            note(handoff,'Für 30 Minuten verfügbar. Wähle die Datei und die passende freie Titelposition selbst aus. Die Arbeitskopie wird vor der Korrektur geprüft.');
            const pair=box(handoff), file=el(el(pair,'label','Datei im Download'),'select'), track=el(el(pair,'label','Freie Titelposition'),'select');
            data.files.forEach((name,index)=>el(file,'option',name).value=String(index));
            el(track,'option','Titel wählen').value='';
            for(const t of data.tracks)el(track,'option',[t.disc,t.number,t.title].join(' · ')).value=String(t.id);
            const controls=box(handoff),review=el(handoff,'div');
            file.onchange=track.onchange=()=>review.replaceChildren();
            button(controls,'Arbeitskopie vormerken',async()=>{
              const index=Number(file.value);
              if(!confirm('„'+data.files[index]+'“ auf die NVMe kopieren und prüfen?'))return;
              review.replaceChildren();
              const status=await call('imports.stage',{job:id,index,confirm:true});
              if(Number(file.value)===index)note(review,status.added?'Vorgemerkt. Nach der Audioprüfung die Metadaten vergleichen.':'Bereits erfasst. Nach der Audioprüfung die Metadaten vergleichen.');
            });
            button(controls,'Metadaten vergleichen',async()=>{
              if(!track.value)throw new Error('Zuerst eine freie Titelposition wählen.');
              review.replaceChildren();
              const index=Number(file.value),target=Number(track.value);
              const {preview,body}=await ask('agent',{id,ticket,handoff:'preview',index,track:target});
              if(job.value!==id||index!==Number(file.value)||target!==Number(track.value))return;
              for(const item of preview.changes){
                el(review,'strong',item.name);
                for(const [key,value] of Object.entries(item.after))note(review,key+' · '+(item.before[key]||'–')+' → '+value);
              }
              button(review,'Korrektur vormerken',async()=>{
                if(!confirm('Diese Metadaten auf einer neuen Arbeitskopie ändern und das Original erhalten?'))return;
                await call('batch_apply',{...body,revision:preview.revision});
                review.replaceChildren();
                note(review,'Korrektur vorgemerkt. Nach der Prüfung die neue Arbeitskopie unter „Importregeln“ für den Import auswählen.');
              });
            });
          });
        }
        if(r.albums)output(result,r.albums.join('\n'));
      };
      choose=id=>{job.value=id;job.onchange();job.focus();};
      if(focus && cfg.jobs.some(j=>j.id===focus&&j.checkable))choose(focus);
      button(row,'Ursache prüfen',()=>check(false));
      button(row,'Mit KI vergleichen',()=>check(true));
      if(compare)compareButton=button(row,'Einzeltitel mit Diskografie abgleichen',()=>compare(job.value));
      job.onchange();
    } else note(host,'Keine offenen Importe für das aktuelle Musikprofil.');
    button(host,'Aufträge neu laden',async()=>paint(await send('state')));
    const legacy=el(host,'details','','podcast-settings');
    el(legacy,'summary','Frühere Zuordnungslisten fortsetzen');
    note(legacy,'Zuerst die Mapper-Vorschau unter „Importregeln“ erstellen. Lade hier die bisherigen Listen als Textdateien mit insgesamt bis zu 60 KiB. Nur noch offene Einträge aus der aktuellen Vorschau lassen sich vorziehen.');
    const picks=box(legacy),files={},summary=el(legacy,'div');
    for(const k of ['todo','done','failed']){
      const file=files[k]=field(picks,'beets_'+k+'.log','','file');
      file.onchange=()=>summary.replaceChildren();
    }
    button(legacy,'Einträge vergleichen',async()=>{
      const data={};
      for(const [k,f] of Object.entries(files)){
        if(f.files.length&&f.files[0].size>61440)throw Error('Die Liste ist zu groß.');
        data[k]=f.files.length?await f.files[0].text():'';
      }
      if(new Blob([JSON.stringify(data)]).size>61440)throw Error('Die Listen sind zusammen zu groß.');
      const result=await ask('legacy',data);
      summary.replaceChildren();
      note(summary,result.total+' Einträge · '+result.remaining.length+' offen · '+result.failed+' fehlgeschlagen · '+result.matched+' in der Vorschau');
      output(summary,result.queued.join('\n'));
      if(result.matched)button(summary,'Diese Einträge vorziehen',async()=>{
        await ask('legacy',{...data,signature:result.signature,confirm:true});
        summary.replaceChildren();note(summary,'Sortiert. Vor dem Import die Mapper-Vorschau neu laden.');
      });
    });
    const review=el(host,'section');
    el(review,'h4','Zurückgestellte Importe');
    const config=cfg.settings,options=el(review,'details','','podcast-settings');
    el(options,'summary','Wiederholung und Fristen');
    note(options,'Automatische Versuche starten erst nach erfolgreichem Testimport, bei aktiver Automatik und im Medienfenster. Abgelaufene Einträge bleiben zur manuellen Prüfung erhalten.');
    const form=box(options),automatic=field(form,'Erneut prüfen',config.auto,'checkbox');
    const numbers={};
    for (const [k,name] of Object.entries({days:'Abstand in Tagen',expire:'Manuelle Prüfung nach Tagen',attempts:'Maximale Wiederholungen'})){
      const f=numbers[k]=field(form,name,config[k],'number'); f.min=1; f.max=k==='attempts'?10:365;
    }
    button(options,'Fristen speichern',async()=>{
      const values=Object.fromEntries(Object.entries(numbers).map(([k,f])=>[k,f.valueAsNumber]));
      paint(await ask('configure',{settings:{...values,auto:automatic.checked}}));
    });
    const candidate=cfg.jobs.filter(j=>j.timer);
    const migration=el(review,'details','','podcast-settings');
    el(migration,'summary','Zurückstellungen aus held_items.json übernehmen');
    note(migration,'Nur geprüfte, abgeschlossene Downloads mit identischen Dateinamen und Größen werden übernommen und bleiben pausiert. Bereits gesetzte Fristen bleiben erhalten.');
    const source=field(migration,'Datei wählen','','file'),confirmation=el(migration,'div');
    source.accept='.json';
    source.onchange=()=>confirmation.replaceChildren();
    button(migration,'Altbestand prüfen',async()=>{
      const file=source.files[0];
      confirmation.replaceChildren();
      if(!file||file.size>5242880)throw Error('Eine JSON-Datei bis 5 MiB auswählen.');
      const raw=JSON.parse(await file.text());
      const items=Object.fromEntries(Object.entries(raw.items||{}).map(([k,v])=>[k,{
        folder:v.folder,retries:v.retries,bytes:v.bytes,first_held:v.first_held,last_checked:v.last_checked,signature:v.signature
      }]));
      if(new Blob([JSON.stringify(items)]).size>61440)throw Error('Bitte die Datei in kleinere Gruppen aufteilen.');
      const preview=await ask('held',{items});
      if(source.files[0]!==file)return;
      note(confirmation,preview.titles.length+' identische Ordner · '+preview.unmatched+' ohne Treffer oder bereits bearbeitet');
      if(!preview.titles.length)return;
      output(confirmation,preview.titles.join('\n'));
      button(confirmation,'Als pausiert übernehmen',async()=>{
        if(source.files[0]!==file)return;
        paint(await ask('held',{items,ticket:preview.ticket,confirm:true}));
      });
    });
    const available={pause:'Zurückstellen',resume:'Frist neu starten',retry:'Erneut prüfen',scheduled:'Automatisch vorgemerkt',held:'Alte Zurückstellungen importiert'};
    note(review,'Nur fehlgeschlagene, abgeschlossene Downloads lassen sich vormerken. Bereits übermittelte und isolierte Aufträge bleiben gesperrt.');
    const labels={paused:'Zurückgestellt',due:'Fällig',expired:'Manuell prüfen',waiting:'Wartet'};
    const stamp=t=>new Date(t*1000).toLocaleString('de-DE');
    if(candidate.length){
      const reason=el(el(review,'label','Grund'),'select');
      el(reason,'option','Alle Gründe').value='';
      for(const [key,label] of new Map(candidate.map(j=>[j.group,j.label])))el(reason,'option',label).value=key;
      const state=el(el(review,'label','Wiedervorlage'),'select');
      el(state,'option','Alle Fristen').value='';
      for(const [key,label] of Object.entries(labels))el(state,'option',label).value=key;
      const totals=el(review,'div');
      const rows=el(review,'div'),actions=el(review,'div','','card-actions'),verify=el(review,'div');
      function draw(){
        rows.replaceChildren();actions.replaceChildren();verify.replaceChildren();
        const choices=[];
        totals.replaceChildren();
        const filtered=candidate.filter(j=>(!reason.value||j.group===reason.value)&&(!state.value||state.value===j.timer.state));
        for(const label of new Set(filtered.map(j=>j.label))){
          const group=filtered.filter(j=>j.label===label);
          const bytes=group.reduce((sum,j)=>sum+(j.bytes||0),0);
          note(totals,[label,group.length+' auf dieser Seite',(bytes/1048576).toFixed(1)+' MiB laut Client',
               group.some(j=>j.bytes==null)?'Größen teilweise unbekannt':''].filter(Boolean).join(' · '));
        }
        for (const j of filtered){
          const line=el(rows,'article','','record');
          const selected=field(line,j.title,j.id===focus,'checkbox');
          selected.onchange=()=>verify.replaceChildren();
          choices.push([j,selected]);
          note(line,[j.reason,...j.warnings].join(' · '));
          const t=j.timer;
          note(line,[labels[t.state],t.count+' Versuche','seit '+stamp(t.first),
            (config.auto&&['waiting','due'].includes(t.state))?'frühestens '+stamp(t.when):''].filter(Boolean).join(' · '));
          if(j.checkable)button(line,'Zuordnung untersuchen',()=>choose(j.id));
          if(compare&&j.correctable)button(line,'Titel und Ausgaben vergleichen',()=>compare(j.id));
          if(j.alerts?.length)note(line,'Warteschlange · '+j.alerts.join(' · '));
        }
        button(actions,'Alle angezeigten wählen',()=>{verify.replaceChildren();for(const [,f] of choices)f.checked=true;});
        for (const op of ['retry','pause','resume'])button(actions,available[op],async()=>{
          const selection=Object.fromEntries(choices.filter(([,f])=>f.checked).map(([j])=>[j.id,j.snapshot]));
          verify.replaceChildren();
          const preview=await ask('preview',{op,selection});
          el(verify,'strong',available[op]+' · '+preview.titles.length+' Aufträge');
          output(verify,preview.titles.join('\n'));
          note(verify,'Die Änderung gilt für die lokale Prüfliste. Ein erneuter Versuch durchläuft die normalen Importregeln einschließlich der aktiven Automatik.');
          button(verify,'Auswahl bestätigen',async()=>{
            const updated=await ask('apply',{op,selection,ticket:preview.ticket,agree:true});
            if(refresh)await refresh();else paint(updated);
          });
        });
      }
      reason.onchange=state.onchange=draw;draw();
    }else note(review,'Keine offenen Wiederholungen auf dieser Seite.');
    const pages=box(review);
    for(const [delta,text] of [[-100,'Vorherige'],[100,'Weitere']]){
      if(delta<0?cfg.offset>0:cfg.more)button(pages,text,async()=>paint(await send('state',{offset:cfg.offset+delta})));
    }
    const hist=el(review,'details','','podcast-settings');
    el(hist,'summary','Letzte Änderungen');
    if(!cfg.history.length)note(hist,'Noch keine Änderungen.');
    for(const item of cfg.history)note(hist,[stamp(item.at),available[item.op],item.count+' Aufträge'].join(' · '));
    error=el(host,'p','','notice error');error.setAttribute('role','alert');
  }
  paint(await send('state',{focus}));
};


window.BAoriginals23=async function(host,call,destinations) {
  'use strict';
  destinations ||= new Map();
  function el(root,tag,text='',cls=''){
    const n=document.createElement(tag);n.textContent=text;n.className=cls;root.append(n);return n;
  }
  const steps={
    'lidarr-cleaner':['Importregeln','Fehlimporte'],
    importarr:['Fehlimporte','Importregeln'],
    'lidarr-ai-import':['Importregeln'],
    powarr:['Bibliothek','Empfehlungen'],
    'beets-flask':['Eingänge'],
    'beets-lidarr-mapper':['Importregeln','Eingänge'],
    Tubifarry:['Empfehlungen','Bibliothek'],
    Cleanuparr:['Warteschlange','Eingänge']
  };
  el(host,'p','Die Prüfung vergleicht die mitgelieferten Dateien mit den hinterlegten Prüfsummen. Die Dateizahlen enthalten auch Lizenzen und Filterlisten. Die funktionalen Grenzen stehen im Projektbericht. Dienstverbindungen und Medien bleiben bei der Prüfung unberührt.','help');
  const reload=el(host,'button','Dateien erneut prüfen','secondary'),out=el(host,'div');
  reload.type='button';
  reload.onclick=async()=>{
    reload.disabled=true;
    try{
      const data=await call('helpers.verify',{});
      out.replaceChildren();
      for(const row of data.checks){
        const section=el(out,'article','','record');
        el(section,'strong',row.title);
        el(section,'p',row.feature);
        el(section,'p',row.scope,'help');
        el(section,'span',row.ok?row.files+' Dateien geprüft':'Abweichung bei '+row.failed.join(', '),row.ok?'badge good':'notice error');
        el(section,'p','Quellstand '+row.revision.slice(0,12)+' · '+row.identical+' unveränderte Dateien · '+row.adapted+' Auszüge oder Anpassungen','help');
        if(row.ok&&row.original_code_files)el(section,'p',row.original_code_lines.toLocaleString('de-DE')+' Zeilen aus '+row.original_code_files+' unveränderten Quelldateien, einschließlich Kommentaren und Typdefinitionen.','help');
        const nav=el(section,'div','','card-actions');
        for(const [title,open] of destinations){
          if(!steps[row.name]?.some(label=>title.startsWith(label)))continue;
          const button=el(nav,'button',title,'secondary');
          button.type='button';
          button.onclick=open;
        }
        if(row.name==='arr-mcp'){
          const tools=el(nav,'button','Medienwerkzeuge öffnen','secondary');
          tools.type='button';
          tools.onclick=()=>{window.BAopenMediaTools23=true;window.location.hash='ai22';};
        }
      }
    }catch(error){out.textContent=error.message||'Die Dateien konnten nicht geprüft werden.'}
    finally{reload.disabled=false}
  };
  await reload.onclick();
};

// Beets arguments are constructed on the server. No user-controlled path or shell.
window.BAconsole23=function(parent,call){
  'use strict';
  function add(p,t,text='',cls=''){
    const n=document.createElement(t);n.textContent=text;n.className=cls;p.append(n);return n;
  }
  const pane=add(parent,'details','','podcast-settings');
  add(pane,'summary','Beets-Konsole für geprüfte Arbeitskopien');
  add(pane,'p','Bis zu 20 Arbeitskopien in einer temporären Bibliothek auswerten. Alle Befehle sind lesend.','help');
  const controls=add(pane,'div','','card-actions'), load=add(controls,'button','Arbeitskopien laden','secondary');
  const items=add(pane,'div','','schedule-fields'), commands=add(pane,'div','','card-actions'),out=add(pane,'pre','','case-evidence');
  out.style.cssText='max-height:24rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere';
  const labels={version:'Version',fields:'Verfügbare Felder',list:'Titelliste',stats:'Statistik',artists:'Künstler',albums:'Alben',tags:'Tags und IDs'};
  const ask=(op,ids=[])=>call('helpers.console',{op,ids});
  load.type='button';
  load.onclick=async()=>{
    load.disabled=true;
    items.replaceChildren();commands.replaceChildren();out.textContent='';
    try{
      const data=await ask('list_copies');
      for(const row of data.choices){
        const n=add(add(items,'label',[row.label,row.album].filter(Boolean).join(' · ')),'input');
        n.type='checkbox';n.value=row.id;
      }
      if(!data.choices.length)add(items,'p','Noch keine geprüften Arbeitskopien vorhanden.','help');
      for(const op of data.commands){
        const b=add(commands,'button',labels[op],'secondary');b.type='button';
        b.onclick=async()=>{
          const ids=[...items.querySelectorAll('input:checked')].map(e=>e.value);
          commands.querySelectorAll('button').forEach(e=>e.disabled=true);load.disabled=true;
          out.textContent='Beets prüft die Auswahl …';
          try{const r=await ask(op,ids);out.textContent=r.output||'Keine Ausgabe.';}
          catch(e){out.textContent=e.message;}
          finally{commands.querySelectorAll('button').forEach(e=>e.disabled=false);load.disabled=false;}
        };
      }
    }catch(e){out.textContent=e.message;}finally{load.disabled=false;}
  };
};
