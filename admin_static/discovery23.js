/* Closed modules never touch media or remote providers. */
window.BAdiscovery23=async function(root, call) {
  'use strict';
  const go=(action,p={},progress)=>call('discovery_plus_'+action,p,progress);
  async function liveReason(parent,action,args,title=''){
    const line=help(parent,title+'KI-Begründung wird geladen …');
    try{
      const answer=await go(action,args,text=>{line.textContent=title+'Vorläufig · '+text+' …';});
      line.textContent=title+answer.reason;
    }catch(error){line.remove();throw error;}
  }
  const el=(parent,tag,text='',cls='')=>{
    const child=document.createElement(tag);child.textContent=text;child.className=cls;parent.append(child);return child;
  };
  const block=(parent,cls='')=>el(parent,'div','',cls);
  const fields=p=>block(p,'schedule-fields');
  const help=(p,s)=>el(p,'p',s,'help');
  const bar=p=>block(p,'card-actions');
  const row=p=>block(p,'review-file');
  const details=(p,title)=>{const d=el(p,'details','','podcast-settings');el(d,'summary',title);return d;};
  function button(parent,title,fn) {
    const b=el(parent,'button',title,'secondary');b.type='button';
    let error;
    b.onclick=async()=>{
      b.disabled=true;
      if(error)error.remove();
      try{await fn();}catch(e){error=el(parent,'p',e.message||'Aktion fehlgeschlagen','notice error');error.setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(parent,label,value,options) {
    const l=el(parent,'label',label), f=el(l,options?'select':'input');
    if(options)for(const [k,v] of Object.entries(options))el(f,'option',v).value=k;
    else f.type=typeof value==='number'?'number':typeof value==='boolean'?'checkbox':'text';
    if(f.type==='checkbox')f.checked=value;
    else {f.value=value??'';if(f.type==='number')f.step='any';}
    return f;
  }
  function controls(parent,data,labels,choices={}) {
    const values=Object.entries(data).map(([k,v])=>[k,v,field(parent,labels[k]||k,v,choices[k])]);
    const read=()=>Object.fromEntries(values.map(([k,v,f])=>{
      if(typeof v==='number' && f.value==='')throw Error('Bitte alle Zahlenfelder ausfüllen.');
      return [k,typeof v==='number'?Number(f.value):typeof v==='boolean'?f.checked:f.value];
    }));
    read.setText=(key,val)=>{const entry=values.find(([k,v])=>k===key&&typeof v==='string');if(entry)entry[2].value=val;};
    return read;
  }
  async function tools(){
    if(!window.BAmusicDiscovery)throw Error('Modul für Musikquellen fehlt.');
    return window.BAmusicDiscovery(null,(action,p={})=>call('discovery_'+action,p),true);
  }
  function artist(parent,name){
    if(window.BAmusicDiscovery){
      const drawer=block(parent);
      button(parent,'In Lidarr prüfen',async()=>(await tools()).lookup(drawer,{kind:'artist',artist:name,title:name}));
    }
  }
  const bytes=n=>n?(n/1048576).toLocaleString('de-DE',{maximumFractionDigits:1})+' MiB':'Größe unbekannt';
  const preference=(key,f)=>{
    const storage='ba-discovery-'+key;
    try{
      const cached=localStorage.getItem(storage);
      if(cached!==null&&(f.type==='number'&&Number.isFinite(Number(cached))||
        [...(f.options||[])].some(item=>item.value===cached)))f.value=cached;
    }catch{}
    f.addEventListener?.('change',()=>{try{localStorage.setItem(storage,f.value);}catch{}});
    return f;
  };
  const display=fields(root),density=preference('density',field(display,'Dichte der Prüflisten','normal',{normal:'Normal',compact:'Kompakt',large:'Großzügig'}));
  const refreshDensity=()=>{
    for(const entry of root.querySelectorAll?.('.review-file')||[]){
      entry.style.padding={compact:'0.3rem',normal:'',large:'1.4rem'}[density.value];
    }
  };
  density.onchange=refreshDensity;
  function selectKey(f,collection){
    f.addEventListener?.('keydown',e=>{
      if(!['ArrowDown','ArrowUp'].includes(e.key))return;
      e.preventDefault();
      const all=collection(),idx=all.indexOf(f);
      all[idx+(e.key==='ArrowDown'?1:-1)]?.focus();
    });
  }
  const sniper=details(root,'Fehlende Alben und Qualitätslücken suchen');
  function plan(data){
    sniper.replaceChildren(sniper.firstElementChild);
    help(sniper,'Der Suchplan kann Downloads über Lidarr starten. Er gilt nur für überwachte Alben im Medienfenster und nutzt das gemeinsame Suchlimit.');
    if(data.changed)help(sniper,'Das Musikprofil hat sich geändert. Der alte Suchplan ist ausgesetzt.');
    if(!data.ready)help(sniper,'Voraussetzungen sind ein bestätigter Testimport, Audioprüfung, alleinige Zuständigkeit und aktive Musikautomatik.');
    const read=controls(fields(sniper),data.plan,{
      enabled:'Automatische Suche aktivieren',missing:'Fehlende Alben',partial:'Unvollständige Alben',
      cutoff:'Qualitätsziel verfehlt',count:'Alben je Lauf (1–10)',minutes:'Intervall in Minuten (ab 5)',
      cache_days:'Erneute Suche nach Tagen',recent_days:'Neuerscheinungen bevorzugen (Tage)',
      queue_limit:'Stopp ab so vielen Downloads',queue_status:'Warteschlange zählen',cache:'Suchverlauf',cache_dir:'Optionaler NVMe-Ordner unter discovery-cache'
    },{queue_status:{all:'Alle Einträge',active:'Wartend und aktiv',queued:'Nur wartend',downloading:'Nur laufend',albums:'Nach Album',downloads:'Nach Download',warning:'Mit Warnung',incomplete:'Alle nicht abgeschlossenen'},cache:{memory:'Bis Neustart',persistent:'Dauerhaft auf NVMe'}});
    if(data.last){
      help(sniper,[new Date(data.last.at*1000).toLocaleString('de-DE'),data.last.note,
        ...data.last.rows.map(r=>r.artist+' – '+r.title)].join(' · '));
    }
    const reviewed=data.last?.uncertain?field(sniper,'Ich habe den unbestätigten Auftrag in Lidarr geprüft.',false):null;
    const actions=bar(sniper), output=block(sniper);
    button(actions,'Suchplan speichern',async()=>{
      const next=read();
      if(next.enabled&&!window.confirm('Automatische Album-Suchen mit möglichen Downloads für dieses Profil einschalten?'))return;
      plan(await go('save',{revision:data.revision, plan:next, confirm:next.enabled, checked:!!reviewed?.checked}));
    });
    button(actions,'Gespeicherten Plan simulieren',async()=>{
      output.replaceChildren();
      const result=await go('preview');
      help(output,result.note+' · Zufallsstichprobe ohne Suchauftrag');
      for(const r of result.rows)help(output,[r.artist,r.title,{missing:'Fehlt',partial:'Teilalbum',cutoff:'Qualität'}[r.kind]].join(' · '));
    });
    button(actions,'Plan neu laden',async()=>plan(await go('state')));
  }
  plan(await go('state'));
  const pow=await go('pow_state');
  const library=details(root,'Bisherige Nutzung und Speicherbedarf bewerten');
  help(library,'Die Bewertung gilt für die aktuelle Seite und das konfigurierte Konto. Hohe Werte weisen auf Prüfbedarf hin. Die Vorschau verändert keine Sammlung. Mögliche Duplikate erfordern eine Einzelprüfung.');
  const source=fields(library);
  const lib=field(source,'Profil der Bibliothekspflege',pow.services.includes('jellyfin')?'jellyfin':'plex',{plex:'Plex',jellyfin:'Jellyfin'});
  const kind=field(source,'Medientyp','Audio',{Audio:'Musik',Episode:'Serienfolgen',Movie:'Filme',Series:'Serien',MusicAlbum:'Alben',MusicArtist:'Künstler'});
  const page=field(source,'Seite mit bis zu 100 Einträgen',1);
  const dup=field(source,'Nur mögliche Duplikate',false);
  const choose=field(source,'Gespeicherte Filterregel','',{'':'Alle freigegebenen Titel'});
  const builder=details(library,'Filterregeln verwalten');
  function filterEditor(current){
    builder.replaceChildren(builder.firstElementChild);
    choose.replaceChildren();el(choose,'option','Alle freigegebenen Titel').value='';
    for(const entry of current.rules)el(choose,'option',entry.name).value=entry.id;
    const label=field(builder,'Name','');
    const mode=field(builder,'Bedingungen','all',{all:'Alle erfüllen',any:'Mindestens eine erfüllen'});
    const conditions=block(builder);
    const labels={title:'Titel',parent_title:'Serie oder Album',size_gb:'Größe (GiB)',year:'Jahr',
      media_type:'Typ (Audio, Movie, Episode)',library_section:'Dienst (plex, jellyfin)',
      days_unwatched:'Tage ohne Wiedergabe',days_in_library:'Tage im Bestand',watch_count:'Wiedergaben',score:'Bewertung'};
    const ops={gt:'größer als',gte:'mindestens',lt:'kleiner als',lte:'höchstens',eq:'gleich',ne:'ungleich',contains:'enthält'};
    const read=new Map();
    function condition(entry={field:'score',op:'gte',value:70}){
      if(read.size>=12)return;
      const line=fields(conditions), name=field(line,'Merkmal',entry.field,labels);
      const opts=block(line);
      function render(){
        const type=current.fields[name.value], allowed=current.operators[type];
        opts.replaceChildren();
        const op=field(opts,'Vergleich',allowed.includes(entry.op)?entry.op:allowed[0],Object.fromEntries(allowed.map(k=>[k,ops[k]])));
        const value=field(opts,'Wert',entry.field===name.value?entry.value:type==='num'?0:'');
        read.set(line,()=>({field:name.value,op:op.value,value:value.value}));
      }
      name.onchange=render;render();
      button(line,'Bedingung entfernen',()=>{line.remove();read.delete(line);});
    }
    function edit(){
      const entry=current.rules.find(r=>r.id===choose.value);
      label.value=entry?.name||'';mode.value=entry?.match||'all';
      conditions.replaceChildren();read.clear();
      if(entry)for(const c of entry.conditions)condition(c);else condition();
    }
    choose.onchange=edit;edit();
    const actions=bar(builder);
    button(actions,'Bedingung ergänzen',()=>condition());
    button(actions,'Regel speichern',async()=>{
      const rule={id:choose.value,name:label.value,match:mode.value,conditions:Array.from(read.values(),f=>f())};
      const next=await go('pow_rule_save',{rule,revision:current.revision});
      filterEditor(next);choose.value=next.rules.at(-1).id;choose.onchange();
    });
    button(actions,'Regel entfernen',async()=>{
      if(!choose.value||!window.confirm('Ausgewählte Filterregel entfernen?'))return;
      filterEditor(await go('pow_rule_delete',{id:choose.value,revision:current.revision}));
    });
  }
  filterEditor(pow.filters);

  const weights=controls(fields(details(library,'Gewichte und Referenzwerte')),pow.weights,{
    watch_history_weight:'Nutzung',file_size_weight:'Dateigröße',file_age_weight:'Alter im Bestand',
    release_date_weight:'Alter seit Veröffentlichung',never_watched_boost:'Noch nie abgespielt (0–1)',
    max_size_gb_reference:'Größe in GiB',max_age_days_reference:'Alter in Tagen',
    max_release_age_years_reference:'Veröffentlichung vor Jahren',watch_half_life_days:'Abklingzeit in Tagen'
  });
  const minScore=field(source,'Mindestwert für Anzeige und CSV',0);
  const cleanup=field(source,'Einzeldateien zur Bereinigungsprüfung anbieten',false);
  const section=field(source,'Einzelprüfung in Bibliothek','',{'':'Bereich aus dem Pflegeprofil'});
  const libraryOptions=details(library,'Bibliotheken auswählen und schützen');
  help(libraryOptions,'Diese Wahl gilt für die Einzelprüfung. Die geplante Gesamtaufnahme verwendet weiterhin den Bereich des Pflegeprofils. Tautulli schützt Plex anhand der letzten Wiedergaben. Torrent-Prüfungen vergleichen Pfade in allen verbundenen Clients.');
  const selectionPanel=block(libraryOptions);
  const scopeArgs=()=>({service:lib.value,section:section.value,kind:kind.value});
  const resetSections=()=>{section.replaceChildren();el(section,'option','Bereich aus dem Pflegeprofil').value='';section.value='';selectionPanel.replaceChildren();};
  lib.onchange=resetSections;kind.onchange=section.onchange=()=>selectionPanel.replaceChildren();
  button(libraryOptions,'Verfügbare Bibliotheken abrufen',async()=>{
    const service=lib.value,s=await go('pow_sections_sections',{service});
    if(lib.value!==service)return;
    resetSections();
    for(const opt of s.sections)el(section,'option',opt.title).value=opt.id;
    help(selectionPanel,'Bibliothek oben auswählen und Profil laden.');
  });
  function sectionConfig(s){
    selectionPanel.replaceChildren();
    if(s.changed)help(selectionPanel,'Zugang geändert. Profil erneut prüfen.');
    const models={'':'Vorgabe der KI-Aufgabe',off:'Für diese Bibliothek ausschalten',...s.explain_models};
    const selected=s.config.explain_model;
    if(selected&&!Object.hasOwn(models,selected))models[selected]='Nicht mehr verfügbar · bitte neu auswählen';
    help(selectionPanel,'Ein festes Modell erhält die Begründungsaufträge dieser Bibliothek ohne automatischen Ersatz. Nur getestete und freigegebene Ziele der KI-Aufgabe sind wählbar. Eine eingerichtete Zweitmeinung bleibt getrennt.');
    const form=controls(fields(selectionPanel),s.config,{
      excluded:'Bereich für die Einzelprüfung sperren',minimum:'Mindestens so viele Punkte für Bereinigungsvorschläge',
      history:'Tautulli-Wiedergaben prüfen (Plex)',primary:'Hauptkonto in Tautulli (Anzeigename, leer schützt alle)',
      others:'Andere Nutzer schützen, Tage',started:'Angefangene Medien schützen, Tage',
      lower:'Fortschritt ab Prozent',upper:'Fortschritt unter Prozent',
      protect_torrents:'Aktive Torrent-Pfade prüfen',torrent_paths:'Zusätzliche Zuordnungen für den Schutz, z. B. /downloads => /filme (mehrere mit Semikolon)',auto_reason:'KI-Begründungen nach Aufruf der Bereinigung automatisch laden',
      pending_advice:'Neue Löschvormerkungen im Medienfenster einmal von der KI beurteilen lassen',
      explain_model:'KI-Begründungen für diese Bibliothek'
    },{explain_model:models});
    button(selectionPanel,'Bereichsprofil speichern',async()=>{
      const config=form();
      if(window.confirm('Schutzprofil aktualisieren? Geplante Entfernungen dieses Bereichs müssen bei geänderten Vorgaben neu geprüft werden.'+
       (config.auto_reason||config.pending_advice?' Bei aktivierter Bereinigungsprüfung werden Titel und Kennzahlen nach den KI-Einstellungen übermittelt.':'')))
        sectionConfig(await go('pow_sections_save',{...scopeArgs(),revision:s.revision,config,confirm:true}));
    });
  }
  button(libraryOptions,'Bereichsprofil laden',async()=>sectionConfig(await go('pow_sections_profile',scopeArgs())));
  const disposal=details(library,'Einzeldateien prüfen und Entfernung freigeben');
  help(disposal,'Die zusätzliche Berechtigung gilt für den aktuell eingerichteten Verbund. Sie erlaubt nach erneuter Bestätigung die Löschung einer Datei in Sonarr, Radarr oder Lidarr über das bisherige Leseprofil. Für die KI bleibt die Löschfunktion hier gesperrt.');
  help(disposal,'Prüfbar sind ungeschützte Einzeldateien ohne aktiven Fortschritt mit exakt gleichem Pfad und gleicher Größe. Vor dem Löschen externe Sicherungen und Torrent-Freigaben selbst prüfen. Es gibt keine automatische Papierkorbgarantie.');
  const disposalBody=block(disposal);
  const deletionSummary=p=>[p.title,p.name,p.app+' · Datei '+p.id,bytes(p.size),p.subtitles==null?'Keine Untertitelauskunft':p.subtitles+' Untertitel oder fehlende Untertitel',p.seerr?'Seerr geprüft':'Ohne Seerr'].join(' · ');
  function showDisposals(state){
    disposalBody.replaceChildren();disposal.open=true;
    if(state.result)help(disposalBody,state.result==='Bestätigt'?'Entfernung in Arr bestätigt.':'Status unklar. In Arr prüfen und nicht erneut ausführen.');
    const settings=fields(disposalBody);
    const delay=field(settings,'Aufschub in Tagen (0–90)',state.days);
    button(settings,state.enabled?'Entfernung deaktivieren':'Einzelentfernung aktivieren',async()=>{
      if(window.confirm(state.enabled?'Zusätzliche Berechtigung zurücknehmen und alle Vormerkungen aufheben?':'Einzelfreigabe für diese Profile aktivieren? Jede Datei braucht zwei Bestätigungen.'))
        showDisposals(await go('pow_remove_grant',{revision:state.revision,enabled:!state.enabled,days:Number(delay.value),confirm:true}));
    });
    if(state.enabled)delay.disabled=true;
    const restore=[];
    if(state.enabled&&state.rows.length)button(settings,'Auswahl wiederherstellen',async()=>{
      const ids=restore.filter(([f])=>f.checked).map(([,id])=>id);
      if(!ids.length)throw Error('Mindestens eine Vormerkung auswählen.');
      if(window.confirm(ids.length+' Titel dauerhaft aus der aktuellen Löschliste nehmen? Die Dateien bleiben erhalten.'))
        showDisposals(await go('pow_remove_restore',{ids,confirm:true,revision:state.revision}));
    });
    for(const entry of state.rows){
      const line=row(disposalBody), args={id:entry.id,revision:state.revision};
      el(line,'strong',entry.title);
      help(line,entry.arr+' · '+bytes(entry.size)+' · frühestens '+new Date(entry.due*1000).toLocaleString('de-DE'));
      if(entry.review)help(line,[entry.review,entry.reason].filter(Boolean).join(' · '));
      restore.push([field(line,'Zur Wiederherstellung auswählen',false),entry.id]);
      button(line,'Vormerkung zurücknehmen',async()=>showDisposals(await go('pow_remove_cancel',args)));
      if(entry.due<=Date.now()/1000)button(line,'Vor endgültiger Löschung prüfen',async()=>{
        const result=await go('pow_remove_check',args);
        help(line,deletionSummary(result));
        const phrase=field(line,'Zum endgültigen Löschen „DATEI LÖSCHEN“ eingeben');
        button(line,'Einzeldatei endgültig löschen',async()=>{
          if(phrase.value==='DATEI LÖSCHEN'&&window.confirm('Diese Datei endgültig über Arr löschen?\n'+deletionSummary(result)))
            showDisposals(await go('pow_remove_execute',{id:entry.id,revision:result.revision,key:result.key,phrase:phrase.value,confirm:true}));
        });
      });
    }
    const log=details(disposalBody,'Löschverlauf · '+state.history.length+' Aufträge');
    help(log,'Bestätigte Dateigrößen insgesamt · '+bytes(state.bytes)+'. Der tatsächlich freie Platz kann durch Papierkörbe und Hardlinks abweichen.');
    const totals=new Map(), rows=state.history.map(h=>{
      const at=new Date(h.at*1000), day=at.toLocaleDateString('de-DE');
      if(h.status==='Bestätigt')totals.set(day,(totals.get(day)||0)+h.size);
      return [at.toLocaleString('de-DE'),h.title,h.arr,h.file,h.size,h.status];
    });
    button(log,'Löschverlauf als CSV',async()=>csvDownload('Dateientfernungen.csv',[['Zeit','Titel','Dienst','Datei','Bytes','Ergebnis'],...rows]));
    const trend=Object.entries(state.daily||{}).reverse(), values=trend.length?trend:[...totals];
    const peak=Math.max(1,...values.map(t=>t[1]));
    for(const [day,size] of values){
      const block=help(log,day+' · '+bytes(size)+' ');
      const meter=el(block,'meter');meter.max=peak;meter.value=size;meter.setAttribute('aria-label',day);
    }
    for(const [index,line] of rows.entries()){
      const entry=state.history[index],item=row(log);
      help(item,[...line,entry.next||''].join(' · '));
      if(entry.status!=='Bestätigt'||!entry.receipt||entry.next||!state.enabled||Date.now()-entry.at*1000>=7*86400000)continue;
      const follow=details(item,'Leeren Arr-Eintrag prüfen');
      help(follow,'Nur derselbe leere Eintrag kommt infrage. Nachträglich wieder eingeschaltete Überwachung lässt sich separat beenden. Das Entfernen des Eintrags löscht keine weiteren Dateien.');
      const task=field(follow,'Ziel','drop',{drop:'Leeren, unbeobachteten Eintrag entfernen',stop:'Wieder aktivierte Überwachung beenden'});
      const out=block(follow);
      task.onchange=()=>out.replaceChildren();
      button(follow,'Aktuellen Bestand in Arr prüfen',async()=>{
        out.replaceChildren();
        const args={receipt:entry.receipt,command:task.value};
        const plan=await go('pow_remove_follow_preview',args);
        help(out,plan.app+' · '+plan.title+' · ID '+plan.id);
        const phrase=field(out,'Wörtlich bestätigen · '+plan.phrase,'');
        button(out,'Folgeschritt ausführen',async()=>{
          if(window.confirm(plan.title+'\n'+plan.phrase+'?'))
            showDisposals(await go('pow_remove_follow_confirm',{...args,key:plan.key,phrase:phrase.value,confirm:true}));
        });
      });
    }
  }
  button(disposal,'Berechtigung und Verlauf laden',async()=>showDisposals(await go('pow_remove_state')));
  function examine(child,entry){
    const box=details(child,'Einzelprüfung'), choice={selection:entry.selection};
    if(!entry.explain_disabled)for(const [second,title] of [[false,'KI-Einschätzung'],[true,'Zweitmeinung']]){
      button(box,title,async()=>liveReason(box,'pow_remove_advice',{...choice,second}));
    }
    const id=field(box,'Datei-ID aus Arr (keine Titel-ID)',entry.file||0);
    button(box,'Datei verknüpfen und Löschvorschau prüfen',async()=>{
      const args={...choice,file:Number(id.value)};
      const proposal=await go('pow_remove_preview',args);
      help(box,deletionSummary(proposal));
      button(box,'Verknüpfung merken',async()=>{
        if(window.confirm(deletionSummary(proposal)+'\nDiese Datei künftig vorschlagen?')){
          const linked=await go('pow_remove_link',{...args,key:proposal.key,confirm:true});
          help(box,'Freigegebene Verknüpfung · '+linked.file);
        }
      });
      button(box,'Nachprüfung vormerken',async()=>{
        if(window.confirm('Einzeldatei zur späteren Entscheidung vormerken?\n'+deletionSummary(proposal))){
          showDisposals(await go('pow_remove_plan',{...args,key:proposal.key,confirm:true}));
          disposal.scrollIntoView?.({block:'start'});
        }
      });
    });
  }
  const libbar=bar(library), evaluated=block(library);
  for(const [title,simulate] of [['Bewerten und Gewichte merken',false],['Gewichtung simulieren',true]])
  button(libbar,title,async()=>{
    evaluated.replaceChildren();
    const res=await go('pow_library',{...scopeArgs(),simulate,reasons:true,cleanup:!simulate&&cleanup.checked,weights:weights(),rule:choose.value,service:lib.value,kind:kind.value,page:Number(page.value)});
    const visible=res.rows.filter(r=>(!dup.checked||r.duplicate)&&r.score>=Number(minScore.value));
    button(evaluated,'Regeltreffer als CSV',async()=>csvDownload('Bibliotheksprüfung.csv',[['Titel','Reihe','Punkte','Wiedergaben','Bytes'],...visible.map(r=>[r.title,r.parent,r.score,r.plays,r.bytes])]));
    if(res.requested)help(evaluated,res.requested+' Einträge durch Seerr-Anfragen geschützt');
    if(res.eligible!=null)help(evaluated,res.eligible+' prüfbare Dateien ab '+res.minimum+' Punkten · '+res.linked+' verknüpft'+(res.eligible?' ('+Math.round(res.linked*100/res.eligible)+' %)':''));
    if(kind.value==='MusicArtist')help(evaluated,res.artwork+' von '+res.rows.length+' Künstlern mit Bild. Ohne Bild · '+res.rows.filter(a=>!a.artwork).map(a=>a.title).join(', '));
    const explain=async(automatic=false)=>{
      const candidates=visible.filter(x=>automatic?x.selection:x.explain);
      if(!automatic&&!window.confirm(candidates.length+' KI-Bewertungen anfordern? Die Titel werden nach den KI-Einstellungen weitergegeben.'))return;
      let stopped=false;
      const meter=el(evaluated,'progress');meter.value=0;meter.max=candidates.length;meter.setAttribute('aria-label','KI-Bewertungen');
      button(evaluated,'Nach diesem Titel anhalten',async()=>{stopped=true;});
      for(const entry of candidates){
        if(stopped)break;
        try{
          await liveReason(evaluated,automatic?'pow_remove_advice':'pow_remove_explain',
            automatic?{selection:entry.selection}:{explain:entry.explain},entry.title+' · ');
        }catch(error){help(evaluated,entry.title+' · Bewertung fehlgeschlagen.');}
        meter.value+=1;
      }
    };
    if(visible.some(r=>r.explain))button(evaluated,'KI-Begründungen für sichtbare Treffer',()=>explain());
    help(evaluated,visible.length+' von '+res.rows.length+' Einträgen auf Seite '+res.page);
    for(const entry of visible){
      const child=row(evaluated);
      el(child,'strong',[entry.parent,entry.title,entry.duplicate?'Mögliches Duplikat':''].filter(Boolean).join(' · '));
      help(child,[entry.score+' von 100',bytes(entry.bytes),entry.plays+' Wiedergaben',
        ...Object.entries(entry.factors).map(([key,v])=>({watch:'Nutzung',size:'Größe',age:'Bestand',release:'Veröffentlichung'}[key]||key)+' '+Math.round(v*100)+' %')].join(' · '));
      if(entry.selection)examine(child,entry);
    }
    refreshDensity();
    if(res.auto_reason&&visible.some(r=>r.selection))await explain(true);
  });

  function disposalSuggestions(){
    const suggestions=details(library,'Löschvorschläge der gesamten Bibliothek');
    help(suggestions,'Die Liste lädt die Seiten des gewählten Bereichs nacheinander. Geschützte, zurückgestellte und schon vorgemerkte Titel entfallen. Eine eigene Einzelprüfung bleibt erforderlich. Die Größe ist eine Schätzung vor Papierkorb und Hardlinks.');
    const searchOptions=fields(suggestions), results=block(suggestions);
    const search=field(searchOptions,'Titel oder Reihe suchen','');
    const order=field(searchOptions,'Sortierung','score',{score:'Höchste Punktzahl',bytes:'Größte Datei',title:'Titel',plays:'Wenigste Wiedergaben'});
    const proposedOptions=()=>({...scopeArgs(),weights:weights(),rule:choose.value,cleanup:true,simulate:true});
    button(searchOptions,'Löschvorschläge ermitteln',async()=>{
      const args=proposedOptions(), limit=Number(minScore.value);
      if(!['Movie','Audio','Episode'].includes(args.kind))throw Error('Filme, Musik oder Serienfolgen wählen.');
      if(!Number.isFinite(limit)||limit<0||limit>100)throw Error('Mindestwert von 0 bis 100 wählen.');
      if(!window.confirm('Alle Bibliotheksseiten und aktiven Schutzregeln prüfen? Die Medien bleiben unverändert.'))return;
      results.replaceChildren();
      const progress=help(results,'Vorschläge werden ermittelt.');
      const entries=new Map(), onlyDuplicates=dup.checked;
      let stop=false, snapshot, total;
      const cancel=button(results,'Nach dieser Seite anhalten',()=>{stop=true;});
      const check=()=>{
        if(JSON.stringify(args)!==JSON.stringify(proposedOptions())||onlyDuplicates!==dup.checked||limit!==Number(minScore.value))
          throw Error('Auswahl geändert. Die Liste bitte neu ermitteln.');
      };
      try{
        for(let number=1;;number++){
          check();
          const answer=await go('pow_library',{...args,suggestions:true,page:number});
          if(stop||root.isConnected===false){progress.textContent='Prüfung angehalten.';return;}
          check();
          if(number===1){snapshot=answer.snapshot;total=answer.total;}
          if(!snapshot||answer.snapshot!==snapshot||answer.total!==total||answer.page!==number)
            throw Error('Bestand oder Schutzregeln geändert. Bitte neu prüfen.');
          for(const entry of answer.rows){
            if(entry.score<limit||onlyDuplicates&&!entry.duplicate)continue;
            if(!entry.id||entries.has(entry.id))throw Error('Doppelte Medienkennung. Bitte Bestand neu prüfen.');
            entries.set(entry.id,{...entry,page:number});
          }
          progress.textContent='Seite '+number+' geprüft · '+entries.size+' Vorschläge';
          if(!answer.more)break;
        }
      }catch(error){progress.textContent='Unvollständige Prüfung verworfen.';throw error;}
      finally{cancel.remove();}
      const list=block(results);
      function render(offset=0){
        list.replaceChildren();
        const q=search.value.toLocaleLowerCase('de-DE').trim(),key=order.value;
        const items=Array.from(entries.values()).filter(r=>(r.parent+' '+r.title).toLocaleLowerCase('de-DE').includes(q));
        items.sort((a,b)=>key==='title'?a.title.localeCompare(b.title,'de'):key==='plays'?a.plays-b.plays:b[key]-a[key]);
        help(list,items.length+' Treffer · '+(items.length?bytes(items.reduce((n,x)=>n+x.bytes,0)):'0 MiB'));
        if(!items.length)return;
        const actions=bar(list);
        if(offset>0)button(actions,'Vorherige Vorschläge',()=>render(offset-50));
        if(offset+50<items.length)button(actions,'Weitere Vorschläge',()=>render(offset+50));
        button(actions,'Gefilterte Vorschläge als CSV',()=>csvDownload('Loeschvorschlaege.csv',[
          ['Titel','Reihe','Punkte','Wiedergaben','Bytes','Quellseite'],...items.map(r=>[r.title,r.parent,r.score,r.plays,r.bytes,r.page])]));
        for(const entry of items.slice(offset,offset+50)){
          const item=row(list);
          el(item,'strong',[entry.parent,entry.title].filter(Boolean).join(' · '));
          help(item,[entry.score+' Punkte',bytes(entry.bytes),entry.plays+' Wiedergaben'].join(' · '));
          const current=block(item);
          button(item,'Vorschlag einzeln prüfen',async()=>{
            current.replaceChildren();check();
            const answer=await go('pow_library',{...args,page:entry.page});
            check();
            const match=answer.rows.find(r=>r.id===entry.id&&r.title===entry.title&&r.parent===entry.parent&&r.plays===entry.plays&&r.bytes===entry.bytes);
            if(!match?.selection||match.score<limit)throw Error('Vorschlag geändert oder geschützt. Bitte neu prüfen.');
            examine(current,match);
          });
        }
        refreshDensity();
      }
      search.oninput=order.onchange=()=>render();
      render();
    });
  }
  disposalSuggestions();
  const catalog=details(library,'Bestand auf der NVMe vergleichen');
  help(catalog,'Wähle oben den Dienst und Medientyp. Der Vergleich verwendet deren Metadaten. Eine neue Aufnahme ersetzt den letzten vollständigen Stand erst mit der letzten Seite. Vormerkungen ändern keine Mediendateien.');
  const reportFields=fields(catalog);
  const view=field(reportFields,'Auswahl','all',{all:'Alle',duplicate:'Duplikatgruppen',new:'Unbeurteilt',ignore:'Ignoriert',keep:'Behalten',later:'Zurückgestellt',review:'Zur Prüfung'});
  const reportPage=field(reportFields,'Seite mit bis zu 100 Einträgen',1);
  const lookback=field(reportFields,'Prognose und Zurückstellen in Tagen',90);
  const capacity=field(reportFields,'Budget für diese Medienart in GiB (0 = offen)',0);
  const toolbar=bar(catalog),reportBox=block(catalog);
  const reportArgs=()=>({service:lib.value,kind:kind.value,view:view.value,page:Number(reportPage.value),
                          days:Number(lookback.value),capacity:Number(capacity.value)});
  async function report(action,extra={}){
    const args=reportArgs();
    const res=await go('pow_index_'+action,{...args,...extra});
    if(JSON.stringify(reportArgs())!==JSON.stringify(args))return;
    if(action==='csv'){
      const url=URL.createObjectURL(new Blob(['\ufeff'+res.csv],{type:'text/csv;charset=utf-8'}));
      const link=document.createElement('a');link.download='Medienbestand-'+args.page+'.csv';
      link.href=url;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
      return;
    }
    reportBox.replaceChildren();
    const health=res.health||{};
    if(health.incomplete)help(reportBox,'Für die Bild- und Verknüpfungsprüfung bitte einmal den Bestand neu aufnehmen.');
    if(health.artists!=null)help(reportBox,'Bilder in der gesamten Aufnahme · '+health.images+' von '+health.artists+' Künstlern mit Bild · '+health.missing+' fehlen.');
    if(health.provider){
      if(health.linked!=null)help(reportBox,health.provider+' · '+health.linked+' von '+res.count+' eindeutig zugeordnet'+(res.count?' ('+Math.round(100*health.linked/res.count)+' %)':'')+' · '+health.ambiguous+' mehrdeutig · '+health.missing+' ohne Treffer · '+new Date(health.at*1000).toLocaleString('de-DE'));
      if(health.available){
        help(reportBox,'Der Vergleich nutzt die vollständige Aufnahme und eine Katalogabfrage. Diese Zuordnungen erteilen keine Löschfreigabe.');
        button(reportBox,'Mit '+health.provider+' abgleichen',async()=>{
          if(JSON.stringify(reportArgs())===JSON.stringify(args))await report('links',{generation:res.generation});
        });
      }else help(reportBox,'Für den Vergleich zuerst das Profil für '+health.provider+' einrichten.');
    }
    const timeplan=fields(reportBox);
    const enabled=field(timeplan,'Automatisch prüfen, wenn der Musik-Worker und die Laufwerke bereit sind',res.schedule.enabled);
    const hours=field(timeplan,'Abstand in Stunden',res.schedule.hours);
    help(reportBox,'Zeitplan · '+res.schedule.status);
    button(reportBox,'Prüfintervall speichern',async()=>{
      await report('schedule',{enabled:enabled.checked,hours:Number(hours.value),revision:res.schedule.revision});
    });
    if(res.next){
      help(reportBox,'In Arbeit · Nächste Seite '+res.next);
      button(reportBox,'Nächste Seite aufnehmen',()=>report('scan'));
    }
    if(!res.stamp){help(reportBox,'Noch kein vollständiger Bestand für diese Auswahl.');return;}
    help(reportBox,[new Date(res.stamp*1000).toLocaleString('de-DE'),res.count+' Einträge',
      bytes(res.bytes),res.unplayed+' ohne erfasste Wiedergabe',res.groups+' mögliche Duplikatgruppen',
      res.savings?'Rechnerisch entbehrlich '+bytes(res.savings):''].filter(Boolean).join(' · '));
    if(res.forecast){
      const f=res.forecast;
      help(reportBox,'Netto pro Tag über '+f.days+' Tage · '+(f.rate/1048576).toFixed(2)+' MiB'+
        (f.used_pct==null?'':' · '+f.used_pct+' % des Budgets')+(f.full_date?' · voraussichtlich ausgeschöpft am '+f.full_date:''));
    }else help(reportBox,'Für Musikstücke, Filme und Episoden erscheint die Wachstumsprognose nach zwei vollständig erfassten Tagen.');
    const picked=[],acts=bar(reportBox);
    button(acts,'Seite als CSV speichern',()=>report('csv'));
    button(acts,'Ganze Auswahl als CSV',async()=>{
      const chunks=[];
      for(let page=1;page<=1000;page++){
        const part=await go('pow_index_csv',{...args,page});
        if(part.generation!==res.generation||!part.csv)throw Error('Bestand geändert. Bitte erneut laden.');
        chunks.push(page===1?part.csv:part.csv.slice(part.csv.indexOf('\n')+1));
        if(!part.more){
          const a=document.createElement('a');a.download='Medienbestand.csv';
          a.href=URL.createObjectURL(new Blob(['\ufeff',...chunks],{type:'text/csv;charset=utf-8'}));
          a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
          return;
        }
      }
      throw Error('Auswahl größer als 100.000 Zeilen. Bitte Filter einschränken.');
    });
    button(acts,'Seite auswählen',async()=>picked.forEach(x=>{x.box.checked=true;}));
    help(acts,'Pfeiltasten wechseln die Zeile. Die Leertaste wählt sie aus. „Vormerkung entfernen“ hebt eine frühere Entscheidung auf.');
    for(const [decision,label] of Object.entries({ignore:'Ignorieren',keep:'Behalten',review:'Zur Prüfung',later:'Zurückstellen',new:'Vormerkung entfernen'})){
      button(acts,label,async()=>{
        const rows=picked.filter(e=>e.box.checked).map(e=>({id:e.id,token:e.token}));
        if(!rows.length)throw Error('Zuerst Einträge auswählen.');
        await report('mark',{decision,rows,generation:res.generation});
      });
    }
    for(const r of res.rows){
      const line=row(reportBox);
      const box=field(line,[r.parent,r.title].filter(Boolean).join(' · '),false);
      picked.push({id:r.id,token:r.token,box});
      selectKey(box,()=>picked.map(x=>x.box));
      help(line,[r.score+' Punkte',bytes(r.bytes),r.plays+' Wiedergaben',
        {new:'Offen',ignore:'Ignoriert',review:'Zur Prüfung',keep:'Behalten',later:'Zurückgestellt'}[r.status],
        r.until?'bis '+new Date(r.until*1000).toLocaleDateString('de-DE'):'',
        r.duplicates>1?'Gruppe '+r.group+' mit '+r.duplicates+' Einträgen':'',
        r.largest?'Größte Datei der Gruppe':''].filter(Boolean).join(' · '));
    }
    refreshDensity();
    const nav=bar(reportBox);
    if(args.page>1)button(nav,'Vorherige Seite',async()=>{reportPage.value=args.page-1;await report('list');});
    if(res.more)button(nav,'Weitere Einträge',async()=>{reportPage.value=args.page+1;await report('list');});
  }
  for(const control of [lib,kind,view,reportPage,lookback,capacity]){
    control.addEventListener('change',()=>reportBox.replaceChildren());
  }
  button(toolbar,'Lokalen Bestand anzeigen',()=>report('list'));
  button(toolbar,'Neuaufnahme starten',async()=>{
    if(window.confirm('Jetzt die erste Seite abrufen? Ein unvollständiger Durchlauf dieser Medienart wird dabei ersetzt.'))
      await report('scan',{reset:true});
  });


  const imports=details(root,'Hängende Importe zuordnen');
  help(imports,'Prüft bis zu 2.000 Warteschlangeneinträge und überspringt geschützte Inhalte sowie den gewählten Karenzzeitraum. Bis zu fünf Vorschläge je Modell sind möglich. Die Prüfung löst keine Downloads oder Importe aus.');
  const input=fields(imports);
  const which=field(input,'Profil der Bibliothekspflege','lidarr',{lidarr:'Lidarr',readarr:'Readarr',radarr:'Radarr',sonarr:'Sonarr'});
  const threshold=field(input,'Mindestwert für Übereinstimmung (0,5–1)',.9);
  const model=field(input,'Erstmeinung mit KI',false);
  const reviewConfig=controls(fields(details(imports,'Bewertung, Zweitmeinung und Intervall')),
    {second:false,max_ai:1,pause:0,gate:'auto',ai_weight:.5,title_weight:.6,grace:5,stalled:true,absolute:true,minutes:180,errors:3,cooldown:30},
    {second:'Unabhängige Zweitmeinung',max_ai:'Max. Fälle pro KI (1–5)',pause:'Sekunden zwischen Fällen (0–5)',
     gate:'Schwelle für den Hinweis',ai_weight:'KI-Anteil bei Mischung (0–1)',title_weight:'Gewicht Titel gegenüber Nummer (0–1)',
     grace:'Karenzzeit in Minuten',stalled:'Stockende Downloads prüfen',absolute:'Absolute Anime-Nummern',minutes:'Intervall (15–43.200 Minuten)',errors:'KI-Fehler bis Pause (1–20)',cooldown:'KI-Pause in Minuten (1–1440)'},
    {gate:{auto:'Alle ausgewählten Signale',algorithm:'Nur Regeln',llm:'Nur KI',both:'Regeln und KI',either:'Regeln oder KI',weighted:'Gewichtete Mischung'}});
  help(imports,'Die Schwelle bewertet Vorschläge. Eine widersprechende KI oder verdächtige Dateien sperren die Empfehlung. Kopierimporte brauchen eine eigene Freigabe für den Prüfplan.');
  const aival=field(input,'KI-Mindestwert (0,5–1)',.85);
  help(imports,'Bei aktivierter KI-Prüfung werden bis zu 500 Bewertungen lokal für höchstens 90 Tage indexiert. Die beiden Titel werden verschlüsselt gespeichert. Unter „KI-Trefferrate“ kannst du die Zuordnung beurteilen und die Messreihe entfernen.');
  const rules25=details(imports,'KI-Prüfregeln, Dateikontrolle und Kopierautomatik');
  const ruleBox=block(rules25);
  function showPolicy(service,s,auto){
    ruleBox.replaceChildren();
    const send=(mode,p={})=>go('pow_policy_'+mode,{service,...p,revision:s.revision,confirm:true});
    el(ruleBox,'strong',service+' · '+s.count+' KI-Aufrufe, '+s.errors+' ohne verwertbares Ergebnis · Ø '+s.ms+' ms');
    help(ruleBox,'Anbieter und Modell im jeweiligen KI-Aufgabenprofil einrichten. Für Vorlagen und Merkmale muss die KI-Aufgabe Diagnosedaten verwenden dürfen. Die Größenprofile begrenzen die Eingaben, die Abläufe beachten immer die Freigabe und das Medienfenster.');
    const {template,...rest}=s.config;
    const values=controls(fields(ruleBox),rest,{
      capacity:'Eingabe je Modell',style:'Konfidenzaussage',trim:'Gruppennamen am Ende ausblenden',title_cap:'Obergrenze für reine Titelvergleiche (0–1)',
      refine:'Prüfhinweis aus bisherigen Bewertungen automatisch anpassen',per_file:'KI-Einzelprüfung pro Datei zulassen',
      mark_success:'Verifizierte automatische Kopien als Referenz markieren',retain:'Bereinigte KI-Antworten verschlüsselt aufbewahren',
      replay:'Exakte Eingaben und sichtbare JSON-Antworten für den lokalen Vergleich verschlüsselt speichern',
      confidence_floor:'Zusätzlicher Mindestregelwert (0–1)',quiet_start:'Geplante Prüfungen ab Stunde',quiet_end:'Bis Stunde (gleiche Zeiten = ganztags)',
      reject_unsafe:'Bei gesperrten Endungen lokal automatisch ablehnen (keine Löschung)',tags:'Auf diese Tag-IDs beschränken (Kommas)',deny_ext:'Weitere gesperrte Endungen (Kommas)',files_per_pack:'Maximal zu prüfende Dateien (1–10)'
    },{capacity:{small:'Klein · 240 Zeichen Kontext',normal:'Standard · 640 Zeichen',large:'Groß · 1.100 Zeichen'},
       style:{strict:'Streng bei Varianten',numeric:'Numerisch',classified:'Wortstufe und Zahlenwert'}});
    const area=el(ruleBox,'textarea');area.value=template;area.maxLength=600;area.rows=4;
    area.setAttribute('aria-label','Prüfvorlage');area.placeholder='Ergänzende Prüfanweisung mit Platzhaltern';
    const sizing=help(ruleBox,'');
    const size=()=>{const example=area.value.replace(/\{[a-z]+\}/g,'x'.repeat(160));sizing.textContent=area.value.length+' von 600 Zeichen · grob '+Math.ceil(example.length/3)+' Token vor Systemanweisung und Datenfreigabe';};
    area.oninput=size;size();
    const tokens=bar(ruleBox);
    for(const k of s.tokens)button(tokens,'{'+k+'}',async()=>{area.setRangeText('{'+k+'}',area.selectionStart,area.selectionEnd,'end');area.focus();size();});
    help(ruleBox,'Bisher '+s.sample.samples+' nutzbare Rückmeldungen. '+s.sample.suggestion);
    help(ruleBox,'Der optionale Vergleich erfasst bis zu 500 neue Modellantworten für bis zu 90 Tage. Treffer im Zwischenspeicher, Werkzeugdaten und sensible Inhalte entfallen. Abschalten entfernt die gespeicherten Vergleichsdaten dieses Profils.');
    if(s.config.replay)button(ruleBox,'KI-Vergleich mit Originalantworten als CSV',async()=>{
      if(!window.confirm('Die CSV enthält freigegebene Titel, Anweisungen und Antworten im Klartext. Privat speichern?'))return;
      let before=0;
      const rows=[];
      do{
        const page=await send('replay',{before});
        if(!rows.length)rows.push(page.columns);
        rows.push(...page.rows);
        before=page.before;
      }while(before&&rows.length<=500);
      if(rows.length===1){help(ruleBox,'Noch keine passenden Antworten aufgezeichnet.');return;}
      csvDownload('KI-Vergleich.csv',rows,true);
    });
    button(ruleBox,'Prüfregeln speichern',async()=>{
      if(window.confirm('Prüfregeln für '+service+' speichern? Eine geänderte Regel setzt die automatische Kopierfreigabe zurück.')){await send('save',{config:{...values(),template:area.value}});await loadPolicy(service);}
    });
    button(ruleBox,'KI-Aufrufe als CSV',async()=>{
      if(!window.confirm('Auswertungen und gegebenenfalls gespeicherte bereinigte KI-Antworten lokal herunterladen?'))return;
      const records=await send('records');
      const fields=['at','service','task','provider','model','version','length','ms','parsed','agrees','reason','candidate_id','confidence'];
      csvDownload('KI-Pruefungen.csv',[fields,...records.rows.map(r=>fields.map(k=>r[k]))]);
    });
    if(s.count)button(ruleBox,'KI-Aufrufe und Antwortkopien entfernen',async()=>{
      if(window.confirm('Das lokale Aufrufprotokoll für '+service+' löschen?')){await send('erase');await loadPolicy(service);}
    });
    if(auto){
      const section=details(ruleBox,'Automatische Kopien · '+(auto.active?'aktiv':'aus'));
      help(section,'Nur für bestätigte Kopierpfade und einen eingerichteten Prüfplan. Nach zwei übereinstimmenden Dateiprüfungen darf je Durchlauf höchstens ein Paket in eine Lücke kopiert werden. Der nächste Lauf prüft den Importverlauf. Abgelehnte oder zurückgestellte Einträge bleiben unangetastet.');
      const limit=field(section,'Tagesgrenze (1–10 Pakete)',auto.limit);
      const toggle=async active=>{
        if(!window.confirm('Automatische Kopierimporte für '+service+(active?' mit dieser Tagesgrenze freigeben?':' beenden?')))return;
        await go('pow_auto_save',{service,limit:+limit.value,active,revision:auto.revision,confirm:true});
        await loadPolicy(service);
      };
      if(auto.possible)button(section,auto.active?'Tagesgrenze ändern':'Kopierautomatik freigeben',()=>toggle(true));
      if(auto.active)button(section,'Kopierautomatik beenden',()=>toggle(false));
      help(section,(auto.eligible||0)+' ältere Vorschläge erreichen die aktuellen Schwellen. Beim Aktivieren werden sie vorrangig erneut geprüft. Ausstehend im Prüfplan '+(auto.pending||0)+'. Abgelaufene, verworfene oder fehlgeschlagene Fälle bleiben ausgeschlossen.');
      if(auto.active&&auto.eligible)button(section,'Ältere Vorschläge erneut einplanen',async()=>{
        if(window.confirm('Rückstand für '+service+' nach den aktuellen Regeln zur erneuten Prüfung im Zeitplan einreihen?')){
          await go('pow_auto_backlog',{service,revision:auto.revision,confirm:true});
          await loadPolicy(service);
        }
      });
      for(const row of auto.log)help(section,new Date(row.stamp*1000).toLocaleString('de-DE')+' · '+row.files+' Dateien · '+row.status);
    }
  }
  async function loadPolicy(service){
    const rules=await go('pow_policy_get',{service});
    const auto=service==='lidarr'?null:await go('pow_auto_get',{service});
    if(which.value===service)showPolicy(service,rules,auto);
  }
  which.onchange=()=>ruleBox.replaceChildren();
  button(rules25,'Prüfregeln laden',()=>loadPolicy(which.value));
  const copySettings=details(imports,'Einzelimporte erlauben und Verlauf prüfen');
  const copyQueue=details(imports,'Kopierstapel und Ergebnisse');
  const jobsBody=block(copyQueue);
  function showJobs(data){
    jobsBody.replaceChildren();
    if(data.added!=null)help(jobsBody,data.added+' neue Aufträge · '+data.coalesced+' zusammengefasst');
    if(!data.rows.length)help(jobsBody,'Keine Stapelaufträge.');
    for(const job of data.rows){
      const line=row(jobsBody);
      help(line,[job.service,job.title,job.status,job.note].filter(Boolean).join(' · '));
      if(job.status==='Wartet')button(line,'Zurücknehmen',async()=>{
        if(window.confirm('Diesen noch nicht übermittelten Kopierauftrag zurücknehmen?'))
          showJobs(await go('pow_batch_cancel',{id:job.id,revision:data.revision,confirm:true}));
      });
    }
  }
  button(copyQueue,'Kopierstapel aktualisieren',async()=>showJobs(await go('pow_batch_list')));
  const copyBox=block(copySettings);
  let profileCache=pow.copy;
  function showCopy(state){
    profileCache=state;
    copyBox.replaceChildren();
    help(copyBox,'Standardmäßig bleiben Pflegeprofile schreibgeschützt. Für Kopierimporte braucht jeder Dienst einen eigenen bestätigten Downloadpfad in seiner Containersicht. Einstellungen und Medien werden beim Abschalten nicht gelöscht.');
    if(!Object.keys(state.profiles).length)help(copyBox,'Zuerst Sonarr, Radarr oder Readarr in der Bibliothekspflege einrichten.');
    for(const [service,cfg] of Object.entries(state.profiles)){
      const line=row(copyBox);
      el(line,'strong',service+' · '+(cfg.active?'Einzelimporte möglich':'Nur lesen'));
      const path=field(line,'Freigegebener Eingang des Dienstes',cfg.root);
      const delay=field(line,'Fehlenden Import nach Minuten melden (5–1440)',cfg.verify_minutes||60);
      button(line,'Kopierimporte erlauben',async()=>{
        if(window.confirm('Diesen Eingang in '+service+' für später einzeln bestätigte Kopierimporte erlauben?\n'+path.value))
          showCopy(await go('pow_manual_allow',{service,root:path.value,verify_minutes:Number(delay.value),revision:cfg.revision,active:true,confirm:true}));
      });
      if(cfg.active)button(line,'Zugriff auf Lesen begrenzen',async()=>showCopy(await go('pow_manual_allow',{service,revision:cfg.revision,active:false})));
    }
    button(copyBox,'Verlauf aktualisieren',async()=>showCopy(await go('pow_manual_settings')));
    for(const receipt of state.history){
      const line=row(copyBox);
      el(line,'strong',receipt.title);
      help(line,[receipt.service,new Date(receipt.stamp*1000).toLocaleString('de-DE'),receipt.command?'#'+receipt.command:'',receipt.status].filter(Boolean).join(' · '));
      if(receipt.status!=='Bestätigt')button(line,'Zieldatei und Verlauf prüfen',async()=>{
        showCopy(await go('pow_manual_verify',{key:receipt.key}));
      });
    }
  }
  showCopy(profileCache);
  function offerCopy(line,service,r){
    if(service==='lidarr'){
      help(line,'Musikimporte über „Eingänge und Fehlimporte“ mit Audioprüfung durchführen.');return;
    }
    if(!profileCache.profiles[service]?.active||!r.entry)return;
    const target=block(line);
    async function previewFile(edits={}){
      target.replaceChildren();
      const p={service,entry:r.entry,edits};
      const preview=await go('pow_manual_preview',p);
      el(target,'strong',preview.parent);
      help(target,'Es gelten die neu bestätigten Zuordnungen von '+service+'. Bereits abgedeckte Dateien werden übersprungen ('+preview.covered+').');
      const editable=[];
      for(const file of preview.files){
        help(target,file.file+' · '+bytes(file.size)+' → '+file.targets.join(', ')+' · ID '+file.ids.join(', '));
        if(file.handle&&file.allowed?.length>1){
          const pick=field(target,'Offene Episode',String(file.ids[0]),Object.fromEntries(file.allowed.map(n=>[n,'ID '+n])));
          editable.push([file.handle,pick]);
        }
      }
      if(editable.length)button(target,'Geänderte Folgennummern erneut prüfen',async()=>{
        await previewFile(Object.fromEntries(editable.map(([k,f])=>[k,Number(f.value)])));
      });
      button(target,'Dateien einzeln von der KI prüfen lassen',async()=>{
        if(window.confirm('Dateinamen und Zielbezeichnungen über das konfigurierte KI-Profil prüfen? Danach die Kopiervorschau erneut aufrufen.')){
          const report=await go('pow_auto_files',{...p,confirm:true});
          target.replaceChildren();
          for(const row of report.rows)help(target,[row.file,row.decision,row.explanation].join(' · '));
          if(report.remaining)help(target,report.remaining+' weitere Dateien außerhalb der Prüfgrenze.');
        }
      });
      const commit=button(target,'Einmaligen Kopierimport bestätigen',async()=>{
        if(editable.some(([k,f])=>Number(f.value)!==preview.files.find(r=>r.handle===k).ids[0]))throw Error('Geänderte Nummern zuerst prüfen.');
        if(!window.confirm(preview.files.length+' geprüfte Dateien nach „'+preview.parent+'“ in '+service+' kopieren?'))return;
        const state=await go('pow_manual_copy',{...p,key:preview.key,confirm:true});
        showCopy(state);copySettings.open=true;
        target.replaceChildren();
        help(target,'Rückmeldung im Verlauf prüfen. Erst ein bestätigter Zielnachweis belegt den Import.');
      });
      help(target,'Tastatur · Strg oder ⌘ und Eingabe öffnet die Bestätigung, solange dieser Knopf fokussiert ist.');
      commit.addEventListener?.('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&!commit.disabled&&!e.repeat){e.preventDefault();commit.click();}});
      commit.focus?.();
    }
    button(line,'Kopierimport prüfen',()=>previewFile());
  }

  const matchbar=bar(imports), matches=block(imports);
  const criteria=()=>({...reviewConfig(),service:which.value,threshold:Number(threshold.value),ai:model.checked,ai_threshold:Number(aival.value)});
  const filter=field(imports,'Treffer anzeigen','all',{all:'Alle',single:'Einzeldateien',pack:'Pakete',suspicious:'Verdächtige Dateien',covered:'Schon versorgt',strong:'Schwelle erreicht',weak:'Klärung nötig'});
  try{filter.value=localStorage.getItem('ba-import-filter')||'all';}catch{}
  let lastMatches;
  filter.onchange=()=>{
    try{localStorage.setItem('ba-import-filter',filter.value);}catch{}
    if(lastMatches)renderMatches(...lastMatches);
  };
  function renderMatches(service,data){
    lastMatches=[service,data];
    matches.replaceChildren();
    const rows=data.rows.filter(r=>({single:!r.package,pack:r.package,suspicious:r.suspicious,covered:r.cause==='not_an_upgrade',strong:r.strong,weak:!r.strong}[filter.value]??true)), total=data.total;
    if(data.at)help(matches,new Date(data.at*1000).toLocaleString('de-DE')+' · '+service);
    button(matches,'Auswahl als CSV herunterladen',async()=>csvDownload('Importvorschläge.csv',
      [['Dienst','Titel','Kandidat','Regelwert','Ursache','Schwelle erreicht'],...rows.map(r=>[service,r.title,r.candidate,r.score,r.cause,r.strong?'Ja':'Nein'])]));
    help(matches,rows.length+' von '+total+' auffälligen Einträgen bewertet');
    const chosen=new Map();
    const batch=block(matches);const receipt=block(batch);
    if(service!=='lidarr'&&rows.some(r=>r.entry&&r.case_id)){
      help(batch,'Die markierten Kopien werden einzeln geprüft. Bestätige danach innerhalb von fünf Minuten die angezeigten Ziele. Freigegebene Aufträge warten maximal einen Tag auf das Medienfenster.');

      button(batch,'Markierte Kopien prüfen',async()=>{
        receipt.replaceChildren();
        const selected=[...chosen].filter(([,c])=>c.checked).map(([id])=>id);
        if(!selected.length)return help(receipt,'Bitte zuerst mindestens einen Vorschlag auswählen.');
        const tickets=[];
        for(const id of selected){
          const preview=await go('pow_batch_preview',{service,case:id});
          tickets.push(preview.key);
          const item=row(receipt);
          el(item,'strong',preview.title+' → '+preview.parent);
          for(const file of preview.files)help(item,file.file+' → '+file.targets.join(', ')+' · '+bytes(file.size));
        }
        button(receipt,'Geprüfte Kopien freigeben',async()=>{
          if(!window.confirm(tickets.length+' Vorschläge zur Kopie ohne Überschreiben freigeben?'))return;
          showJobs(await go('pow_batch_enqueue',{service,tickets,confirm:true}));
          receipt.replaceChildren();copyQueue.open=true;copyQueue.scrollIntoView?.({block:'start'});
        });
      });
    }
    if(data.offset)button(matches,'Weitere Fälle prüfen',async()=>{
      const next=await go('pow_imports',{...criteria(),service,stamp:data.stamp,offset:data.offset});
      renderMatches(service,next);
    });
    for(const r of rows){
      const line=row(matches);
      el(line,'strong',r.title);
      if(service!=='lidarr'&&r.entry&&r.case_id&&!r.suspicious){
        const mark=field(line,'Im Kopierstapel prüfen',false);
        mark.onchange=()=>receipt.replaceChildren();
        chosen.set(r.case_id,mark);
      }
      help(line,[r.candidate||'Unklar',Math.round(r.score*100)+' %',r.strong?'Schwelle erreicht':'Prüfung nötig',r.explanation||''].filter(Boolean).join(' · '));
      const cause={missing_files:'Quelldateien fehlen',year_mismatch:'Jahr prüfen',not_an_upgrade:'Keine Verbesserung',suspicious_file:'Dateityp prüfen',pack_partial:'Unvollständiges Paket',scene_name_junk:'Kein verwertbarer Titel',no_match:'Keine passende Zuordnung',llm_disagrees:'KI widerspricht',weak_numeric_match:'Nummer unklar',low_confidence:'Geringe Übereinstimmung'};
      if(cause[r.cause])help(line,cause[r.cause]);
      if(r.second)help(line,'Zweitmeinung · '+r.second.explanation);
      if(r.combined!=null)help(line,'Mischwert · '+Math.round(r.combined*100)+' %');
      if(r.basis)help(line,'Grundlage · '+r.basis);
      if(r.package)help(line,'Als Paket erkannt');
      if(r.assessment||r.second?.assessment)button(line,'KI-Urteil bewerten',async()=>{stats.open=true;await loadAccuracy(1);stats.scrollIntoView?.({block:'start'});});
      if(r.log_error)help(line,'Bewertung konnte nicht für die Trefferrate gespeichert werden.');
      if(r.notes.length)help(details(line,'Zuordnungsmerkmale'),r.notes.join(' · '));
      if(r.alternatives?.length){
        const picks=details(line,'Alternativen im Katalog vergleichen');
        help(picks,'Titelähnlichkeit ohne Qualitätsprüfung. Kennungen, Jahr und Verlauf bleiben für den Import maßgeblich.');
        for(const x of r.alternatives)help(picks,[x.name,x.year,x.id?'ID '+x.id:'',Math.round(x.score*100)+' %'].filter(Boolean).join(' · '));
      }
      if(r.case_id){
        const files=block(line);
        if(service==='sonarr'&&r.package)button(line,'Staffelpaket mit ausgestrahlten Folgen vergleichen',async()=>{
          const reply=await go('pow_triage_coverage',{service,case:r.case_id});files.replaceChildren();
          help(files,reply.package+' · '+reply.matched+' von '+reply.total+' zugeordnet');
          if(reply.missing.length)help(files,'Ohne Nachweis · '+reply.missing.join(', '));
          for(const f of reply.files)help(files,f.file+' · '+(f.episodes.join(', ')||'Zuordnung prüfen'));
        });
        button(line,'Dateien des Downloads anzeigen',async()=>{
          files.replaceChildren();
          const reply=await go('pow_triage_files',{service,case:r.case_id});
          help(files,reply.rows.length+' von Arr gemeldete Dateien');
          for(const file of reply.rows)help(files,[file.name,file.size?bytes(file.size):'',file.album,file.episodes.join(', '),file.suspicious?'Gesperrte Endung':'',...file.reason].filter(Boolean).join(' · '));
        });
      }
      offerCopy(line,service,r);
    }
  }
  function csvDownload(filename,rows,multiline=false){
    const escape=v=>{
      let value=String(v??'');
      if(!multiline)value=value.replace(/[\r\n]/g,' ');
      if(/^\s*[=+@-]/.test(value))value="'"+value;
      return '"'+value.replace(/"/g,'""')+'"';
    };
    const url=URL.createObjectURL(new Blob(['\ufeff'+rows.map(r=>r.map(escape).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
    const a=document.createElement('a');a.download=filename;a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  button(matchbar,'Zuordnungen prüfen',async()=>{const p=criteria();renderMatches(p.service,await go('pow_imports',p));});
  button(matchbar,'Letztes Ergebnis',async()=>{const service=which.value;renderMatches(service,await go('pow_audit_last',{service}));});
  const audit=details(imports,'Zeitpläne und Fehlerverlauf'), auditBody=block(audit);
  function auditShow(s){
    auditBody.replaceChildren();
    if(s.changed.length)help(auditBody,'Verbindung geändert · '+s.changed.join(', '));
    for(const g of s.gates||[]){
      help(auditBody,g.service+' · '+g.task+' · '+g.errors+' Fehler'+(g.until>Date.now()/1000?' · pausiert bis '+new Date(g.until*1000).toLocaleString('de-DE'):''));
      button(auditBody,'Fehlerzähler und Pause zurücksetzen',async()=>{
        if(window.confirm('Fehlerzähler für '+g.service+' · '+g.task+' zurücksetzen?'))
          auditShow(await go('pow_audit_reset',{service:g.service,task:g.task,revision:s.revision,confirm:true}));
      });
    }
    for(const [name,j] of Object.entries(s.jobs)){
      help(auditBody,[name,'alle '+j.cfg.minutes+' Minuten',j.cfg.ai?'KI 1':'',j.cfg.second?'KI 2':'',j.note].filter(Boolean).join(' · '));
      button(auditBody,name+' aus Zeitplan entfernen',async()=>auditShow(await go('pow_audit_stop',{service:name,revision:s.revision})));
    }
    button(auditBody,'Prüfung mit aktuellen Eingaben planen',async()=>{
      const p=criteria();
      if(window.confirm('Dienst '+p.service+' regelmäßig im Medienfenster prüfen? Gewählte KI-Aufgaben werden je Lauf aufgerufen.'))
        auditShow(await go('pow_audit_save',{...p,revision:s.revision,confirm:true}));
    });
    const dates=s.log.map(r=>[new Date(r.at*1000).toLocaleString('de-DE'),r.service,r.total+' auffällig',r.strong+' stark',
              Object.entries(r.causes).map(([k,v])=>v+' × '+k).join(', ')]);
    button(auditBody,'Fehlerverlauf als CSV',async()=>csvDownload('Importverlauf.csv',[['Zeit','Dienst','Auffällig','Stark','Ursachen'],...dates]));
    const grouped={};
    for(const record of s.log){
      const stat=grouped[record.service]??={checked:0,causes:{}};
      stat.checked+=record.evaluated;
      for(const [cause,count] of Object.entries(record.causes))stat.causes[cause]=(stat.causes[cause]||0)+count;
    }
    for(const [service,stat] of Object.entries(grouped))help(auditBody,service+' · '+stat.checked+' Bewertungen · '+Object.entries(stat.causes).map(([k,v])=>v+' × '+k).join(' · '));
    for(const rec of dates.slice(0,30))help(auditBody,rec.join(' · '));
  }
  button(audit,'Prüfplan laden',async()=>auditShow(await go('pow_audit_state')));

  const cases=details(imports,'Offene und abgegangene Importe');
  help(cases,'Lokale Beurteilung im gewählten Dienst. Nach zwei vollständigen Abrufen mit mindestens zehn Minuten Abstand wird ein fehlender Eintrag lokal abgeschlossen. Ein Abgang belegt keinen erfolgreichen Import. Änderungen bleiben in Books & Audio.');
  const casePanel=block(cases);
  const minimum=field(cases,'Mindestwert für manuelle Prüfung (0–1)',0);
  const states={suggested:'Offen',orphan_pending:'Fehlt in Arr',closed_external:'Abgegangen',keep:'Behalten',orphaned:'Als fehlend bestätigt',rejected:'Abgelehnt',resolve_failed:'Erfolgsbeleg fehlt',accepted:'Import bestätigt',auto_resolved:'Automatischer Import bestätigt'};
  const stage=field(cases,'Bearbeitungsstand','all',{all:'Alle',...states});
  preference('stage',stage);preference('minimum',minimum);
  const entries=block(cases);
  const showCases=(service,r)=>{
    casePanel.replaceChildren();entries.replaceChildren();
    const summary=r.summary;
    help(casePanel,[service,summary.total+' erfasst',summary.suggested+' offen',summary.closed_external+' abgegangen',
      summary.rejected+' abgelehnt',summary.orphaned+' fehlend bestätigt'].join(' · '));
    const selected=[];
    const toolbar=bar(casePanel);
    for(const [target,label] of Object.entries({keep:'Auswahl behalten',orphaned:'Als fehlend bestätigen',rejected:'Zuordnung ablehnen',suggested:'Erneut öffnen'})){
      button(toolbar,label,async()=>{
        const ids=selected.filter(([f])=>f.checked).map(([,id])=>id);
        if(!ids.length||ids.length>100)throw Error('Bitte bis zu 100 Einträge auswählen.');
        if(window.confirm(label+' für '+ids.length+' Einträge aus '+service+'?'))
          showCases(service,await go('pow_queue_mark',{service,revision:r.revision,ids,target,confirm:true}));
      });
    }
    const matches=r.rows.filter(row=>(stage.value==='all'||stage.value===row.status)&&row.score>=Number(minimum.value));
    help(casePanel,matches.length+' Treffer, maximal 100 auswählen.');
    button(casePanel,'Erste 100 auswählen',async()=>selected.forEach(([f],i)=>{f.checked=i<100;}));
    for(const item of matches){
      const line=row(entries);
      selected.push([field(line,item.title+' · '+states[item.status],false),item.id]);
      if(item.status==='rejected'){
        for(const [key,title] of [['restore','Aktuelle Zuordnung prüfen und wieder öffnen'],['keep','Für spätere Prüfung aufheben']]){
          button(line,title,async()=>{
            if(window.confirm(item.title+' · '+title+'?'))showCases(service,await go('pow_triage_'+key,{service,case:item.id,confirm:true,revision:r.revision}));
          });
        }
        const action=details(line,'Abgelehnten Download in '+service+' prüfen');
        help(action,'Eine Sperre wirkt auf die fehlerhafte Veröffentlichung. Die Clientlöschung entfernt auch Daten. Erforderlich sind ausschließlich gesperrte Dateien, ein passendes SABnzbd- oder NZBGet-Profil unter Musik und der lesbare Downloadordner im Musik-Eingang.');
        const mode=field(action,'Aktion','block',{block:'In Arr entfernen und sperren, Dateien behalten',missing:'Bestätigt fehlenden Eintrag nur in Arr entfernen',client:'In Arr und beim Download-Client löschen',both:'In Arr und beim Download-Client löschen und sperren'});
        const out=block(action);
        const receipt=result=>{
          out.replaceChildren();
          help(out,result.files_verified&&result.client_verified?
            'Entfernung in Arr und im Download-Client bestätigt. Im Downloadordner sind alle '+result.count+' geprüften Dateien weg.':
            'Eintrag aus der Arr-Warteschlange entfernt. Keine Löschung im Client beauftragt.');
        };
        button(action,'Endzustand eines Löschauftrags erneut prüfen',async()=>{
          out.replaceChildren();
          receipt(await go('pow_triage_verify',{service,case:item.id}));
        });
        mode.onchange=()=>out.replaceChildren();
        button(action,'Nachweise laden',async()=>{
          out.replaceChildren();
          const args={service,case:item.id,mode:mode.value};
          const proposal=await go('pow_triage_preview',args);
          help(out,[proposal.title,proposal.block?'Veröffentlichung sperren':'Keine Sperre',proposal.client?'Clientdaten löschen':'Clientdaten behalten',...proposal.files].join(' · '));
          const phrase=field(out,'Bestätigung wörtlich eingeben · '+proposal.phrase,'');
          button(out,'Bestätigte Aktion ausführen',async()=>{
            if(!window.confirm(proposal.title+'\n'+proposal.phrase+'?'))return;
            out.replaceChildren();
            receipt(await go('pow_triage_confirm',{...args,confirm:true,phrase:phrase.value,key:proposal.key}));
          });
        });
      }
      help(line,[item.candidate,Math.round(item.score*100)+' %',new Date(item.seen*1000).toLocaleString('de-DE')].filter(Boolean).join(' · '));
    }
    for(const [box] of selected)selectKey(box,()=>selected.map(x=>x[0]));
    refreshDensity();
    minimum.onchange=stage.onchange=()=>showCases(service,r);
  };
  button(cases,'Lokale Fälle laden',async()=>{
    const service=which.value;
    showCases(service,await go('pow_queue_list',{service}));
  });
  button(cases,'Letzte Download- und Importereignisse laden',async()=>{
    const service=which.value;
    const r=await go('pow_queue_history',{service});
    minimum.onchange=stage.onchange=null;
    casePanel.replaceChildren();entries.replaceChildren();
    help(casePanel,service+' · '+r.rows.length+' relevante Meldungen der letzten 100 Ereignisse');
    for(const event of r.rows)help(entries,[event.date,event.status,event.title].join(' · '));
  });
  const archive=details(imports,'Importarchiv des gewählten Dienstes');
  help(archive,'Der Abruf ergänzt die letzten 500 Ereignisse des gewählten Dienstes und speichert bis zu 1.000 lokale Einträge. Titel werden verschlüsselt. Geschützte Einträge werden übersprungen.');
  const events=block(archive);
  async function loadArchive(service,page=1,pull=false){
    const r=await go(pull?'pow_packs_pull':'pow_packs_archive',{service,page,confirm:pull});
    events.replaceChildren();
    help(events,service+' · '+r.total+' Einträge · Seite '+page+(pull?' · '+r.new+' neu':''));
    const controls=bar(events);
    if(page>1)button(controls,'Zurück',()=>loadArchive(service,page-1));
    if(r.total>page*50)button(controls,'Weiter',()=>loadArchive(service,page+1));
    for(const entry of r.rows)help(events,[new Date(entry.date*1000).toLocaleString('de-DE'),entry.status,entry.title].join(' · '));
  }
  const historyPanel=block(archive);
  let historyRun=0;
  async function auditHistory(service,mode='status',revision,result_page=1){
    const token=++historyRun;
    let pause=false;
    const running=mode!=='status';
    do{
      let r;
      try{r=await go('pow_triage_mismatch',{service,mode,revision,result_page});}
      catch(e){
        if(token!==historyRun)return;
        historyPanel.replaceChildren();
        const error=el(historyPanel,'p',e.message||'Verlaufsprüfung unterbrochen','notice error');
        error.setAttribute('role','alert');
        button(historyPanel,'Gespeicherten Zwischenstand laden',()=>auditHistory(service));
        return;
      }
      if(token!==historyRun)return;
      historyPanel.replaceChildren();
      const phase={idle:'Noch nicht geprüft',read:'Verlauf einlesen',packs:'Sonarr-Pakete prüfen',compare:'Zuordnungen vergleichen',done:'Prüfung abgeschlossen'}[r.phase];
      help(historyPanel,service+' · '+phase+' · '+r.read+(r.expected==null?'':' / '+r.expected)+' Ereignisse · '+r.checked+' verglichen · '+r.packs+' Pakete · '+r.unpaired+' ohne Gegenstück · '+r.skipped+' übersprungen · '+r.total+' Hinweise.');
      help(historyPanel,'Erfasst alle verfügbaren Seiten. Für Sonarr gelten die gespeicherten Paketgrenzen für den gesamten Verlauf. Fehlende oder gekürzte Verläufe können die Auswertung verfälschen. Es werden weder Mediendateien geöffnet noch Änderungen im Dienst ausgelöst.');
      const controls=bar(historyPanel);
      const resume=r.phase==='read'||r.phase==='packs'||r.phase==='compare';
      if(running&&resume&&!pause){
        button(controls,'Nach diesem Schritt pausieren',()=>{pause=true;});
        revision=r.revision;
        mode='next';
        await new Promise(resolve=>setTimeout(resolve,150));
        if((pause||!historyPanel.isConnected||which.value!==service)&&token===historyRun)return auditHistory(service);
        continue;
      }
      if(resume)button(controls,'Prüfung fortsetzen',()=>auditHistory(service,'next',r.revision));
      button(controls,r.phase==='idle'?'Gesamten Verlauf prüfen':'Neu prüfen',()=>{
        if(r.phase==='idle'||window.confirm('Bisherigen lokalen Prüfbericht für '+service+' ersetzen?'))return auditHistory(service,'start',r.revision);
      });
      if(r.result_page>1)button(controls,'Vorige Hinweise',()=>auditHistory(service,'status',r.revision,r.result_page-1));
      if(r.total>25*r.result_page)button(controls,'Weitere Hinweise',()=>auditHistory(service,'status',r.revision,r.result_page+1));
      for(const entry of r.rows)help(historyPanel,[entry.title,entry.reason,'Angefordert '+entry.original.join(', '),entry.package?'':'Importiert '+entry.imported.join(', '),entry.limited?'Gekürzte Liste':''].filter(Boolean).join(' · '));
      return;
    }while(token===historyRun);
  }
  button(archive,'Historische Fehlzuordnungen prüfen',()=>auditHistory(which.value));
  button(archive,'Gespeicherte Einträge ansehen',()=>loadArchive(which.value));
  button(archive,'Archiv ergänzen',async()=>{
    if(window.confirm('Letzte Ereignisse aus '+which.value+' lokal archivieren?'))await loadArchive(which.value,1,true);
  });
  if(pow.services.includes('sonarr')){
    const packs=details(imports,'Sonarr · Lücken in früheren Staffelpaketen');
    help(packs,'Prüft die letzten 500 angeforderten Veröffentlichungen gegenüber aktuell verfügbaren, bereits ausgestrahlten Folgen. Laufende Downloads werden ausgelassen. Lücken sind Hinweise und lösen keine neuen Downloads aus.');
    const panel=block(packs);
    const send=(mode,data={})=>go('pow_packs_'+mode,{service:'sonarr',...data});
    function render(result){
      panel.replaceChildren();
      const f=fields(panel), cfg=result.config;
      const days=field(f,'Rückblick in Tagen (1–730)',cfg.days);
      const hours=field(f,'Intervall in Stunden (1–8.760)',cfg.hours);
      const minimum=field(f,'Mindestabdeckung in Prozent (1–100)',cfg.minimum);
      const anime=field(f,'Absolute Folgennummern berücksichtigen',cfg.anime);
      const limit=field(f,'Mindestabdeckung für Anime in Prozent (1–100)',cfg.anime_minimum);
      const args={revision:result.revision,confirm:true};
      const controls=bar(panel);
      for(const [mode,label] of [['run','Einstellungen übernehmen und jetzt prüfen'],['save','Regelmäßige Prüfung einrichten']]){
        button(controls,label,async()=>{
          if(window.confirm(label+'?'))render(await send(mode,{...args,days:Number(days.value),hours:Number(hours.value),
              anime:anime.checked,minimum:Number(minimum.value),anime_minimum:Number(limit.value)}));
        });
      }
      if(result.scheduled)button(controls,'Zeitplan stoppen',async()=>render(await send('stop',args)));
      help(panel,[result.note,result.at?new Date(result.at*1000).toLocaleString('de-DE'):'',result.checked+' geprüft',result.skipped+' übersprungen',
        result.due?'Nächster Lauf ab '+new Date(result.due*1000).toLocaleString('de-DE'):''].filter(Boolean).join(' · '));
      const dismissed=details(panel,'Verworfene Funde');
      for(const item of result.rows){
        const line=row(item.ignored?dismissed:panel);
        help(line,[item.title,item.scope,item.present+' von '+item.total+' vorhanden'].join(' · '));
        help(line,'Fehlende Folgen (maximal 60 angezeigt) · '+item.missing.join(', '));
        button(line,item.ignored?'Erneut öffnen':'Prüffund verwerfen',async()=>{
          render(await send(item.ignored?'restore':'ignore',{...args,id:item.id}));
        });
      }
    }
    button(packs,'Paketprüfung laden',async()=>render(await send('state')));
  }
  button(matchbar,'Alle verbundenen Dienste neu bewerten',async()=>{
    const profiles=Object.keys({lidarr:1,sonarr:1,radarr:1,readarr:1}).filter(k=>pow.services.includes(k));
    if(!profiles.length||!window.confirm('Prüfung für '+profiles.join(', ')+' mit den aktuellen Einstellungen starten? Gewählte KI-Prüfungen laufen pro Dienst.'))return;
    const params=criteria();
    for(const service of profiles){
      let offset=0,stamp='',count=0;
      do{
        const result=await go('pow_imports',{...params,service,offset,stamp});
        count+=result.rows.length;
        offset=result.offset||0;stamp=result.stamp;
        if(!offset)help(auditBody,service+' · '+count+' Fälle erneut bewertet');
        if(offset&&(params.ai||params.second)&&!window.confirm(service+' · '+count+' geprüft. KI für die nächste Gruppe erneut aufrufen?'))break;
      }while(offset);
    }
    audit.open=true;
  });

  const stats=details(imports,'KI-Trefferrate und eigene Bewertungen');
  help(stats,'Hier siehst du die Übereinstimmung eindeutiger KI-Urteile mit deinen Bewertungen und Ablehnungen. Verifizierte Importe zählen auf Wunsch als Referenz. Fehlende Dateien und offene Fälle zählen nicht. Deine Einzelbewertung hat Vorrang und löst keinen Import aus.');
  const days=field(stats,'Zeitraum in Tagen (1–90)',30);
  const rec=block(stats);
  function showAccuracy(data){
    rec.replaceChildren();
    const percent=n=>n==null?'–':(100*n).toLocaleString('de-DE',{maximumFractionDigits:1})+' %';
    function report(box,label,d){
      el(box,'strong',label);
      help(box,[d.total+' Fälle',percent(d.parse_ok_rate)+' auswertbar',percent(d.agree_rate)+' Zustimmung',
        d.undecided+' unentschieden',percent(d.enforced_rate)+' als Freigabekriterium','Übereinstimmung mit Referenz '+percent(d.outcome_agreement_rate)+
        ' ('+d.outcome_sample_size+' Fälle)',d.avg_latency_ms==null?'':d.avg_latency_ms+' ms je Abruf'].filter(Boolean).join(' · '));
    }
    report(rec,'Gesamt',data.overall);
    const groups=details(rec,'Nach Anwendung, Anbieter, Modell und Prüffassung');
    for(const entry of [...data.services,...data.models,...data.versions])report(row(groups),entry.key,entry);
    const labels={accepted:'Zuordnung richtig',auto_resolved:'Automatischer Import verifiziert',rejected:'Zuordnung falsch',orphaned:'Datei fehlt',pending:'Offen'};
    for(const sample of data.rows){
      const line=row(rec);
      el(line,'strong',sample.title+' → '+sample.candidate);
      help(line,[new Date(sample.at*1000).toLocaleString('de-DE'),sample.service,sample.provider,sample.model,
        sample.route,sample.parse_ok?(sample.agrees===true?'Zustimmung':sample.agrees===false?'Widerspruch':'Unentschieden'):'Ohne Ergebnis',
        'KI-Vertrauen '+percent(sample.confidence),'Regelwert '+percent(sample.score),labels[sample.resolution||'pending'],sample.manual?'Eigene Bewertung':sample.queue_label||sample.verified?'Aus Importverlauf':''].filter(Boolean).join(' · '));
      const actions=bar(line);
      for(const [outcome,label] of Object.entries(labels)){
        if(outcome==='auto_resolved'||outcome===(sample.resolution||'pending'))continue;
        button(actions,label,async()=>showAccuracy(await go('pow_accuracy_label',{
          days:Number(days.value),page:data.page,id:sample.id,revision:sample.revision,outcome})));
      }
    }
    const nav=bar(rec);
    if(data.page>1)button(nav,'Vorherige Bewertungen',()=>loadAccuracy(data.page-1));
    if(data.more)button(nav,'Weitere Bewertungen',()=>loadAccuracy(data.page+1));
    button(nav,'CSV ohne Titel speichern',async()=>{
      const reply=await go('pow_accuracy_csv',{days:Number(days.value)});
      const url=URL.createObjectURL(new Blob(['\ufeff'+reply.csv],{type:'text/csv;charset=utf-8'}));
      const link=document.createElement('a');link.download='KI-Zuordnungen.csv';link.href=url;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
    });
    button(nav,'Gesamte KI-Messreihe entfernen',async()=>{
      if(window.confirm('Alle gespeicherten Zuordnungsbewertungen aller Zeiträume löschen? Aufträge und Medien bleiben erhalten.'))
        showAccuracy(await go('pow_accuracy_clear',{days:Number(days.value),revision:data.revision,confirm:true}));
    });
  }
  async function loadAccuracy(page){
    showAccuracy(await go('pow_accuracy_list',{days:Number(days.value),page}));
  }
  button(stats,'Trefferrate laden',()=>loadAccuracy(1));


  const quality=details(root,'Qualitätslücken in Serien und Filmen');
  help(quality,'Die Auswertung nutzt die Qualitätsprofile der jeweiligen App. Bis zu 1.000 Einträge je Dienst werden nach Größe sortiert und Serien zusammengefasst.');
  const qbar=bar(quality), qout=block(quality);
  for(const service of ['radarr','sonarr'])button(qbar,service==='radarr'?'Filme prüfen':'Serien prüfen',async()=>{
    qout.replaceChildren();
    const result=await go('pow_upgrades',{service});
    help(qout,result.total+' Einträge unter dem Qualitätsziel');
    const qrows=result.rows.map(r=>[r.id,r.title,r.year,r.episodes?r.episodes+' Folgen':'',r.quality,r.size,r.monitored?'Überwacht':'Unbeobachtet']);
    button(qout,'Qualitätslücken exportieren',async()=>csvDownload(service+'-Qualität.csv',[['ID','Titel','Jahr','Umfang','Qualität','Bytes','Status'],...qrows]));
    const query=field(qout,'In Qualitätslücken suchen','');
    const hits=block(qout);
    query.oninput=()=>{
      hits.replaceChildren();
      for(const r of qrows.filter(r=>r.join(' ').toLowerCase().includes(query.value.toLowerCase())))help(hits,[...r.slice(0,5),bytes(r[5]),r[6]].filter(Boolean).join(' · '));
    };
    query.oninput();
  });

  const mix=details(root,'Plex-Auswahl aus mehreren Genres');
  help(mix,'Kommas trennen Einträge. Bis zu fünf Genres und drei Titel je Künstler. Die Liste lässt sich nach der Vorschau in Plex speichern oder lokal exportieren.');
  const mixFields=fields(mix);
  const genre=field(mixFields,'Genres',(pow.mix.genres||[]).join(', '));
  const alias=field(mixFields,'Aliasse wie Rap=Hip-Hop',Object.entries(pow.mix.aliases||{}).map(a=>a.join('=')).join(', '));
  const banned=field(mixFields,'Künstler ausschließen',(pow.mix.blocked||[]).join(', '));
  const split=f=>f.value.split(',').map(s=>s.trim()).filter(Boolean);
  const mixBar=bar(mix), resultbox=block(mix);
  button(mixBar,'Titel auswählen und Vorlage merken',async()=>{
    const helpers=await tools();
    const aliases=Object.fromEntries(split(alias).map(pair=>{const parts=pair.split('=');if(parts.length!==2)throw Error('Schreibweise Rap=Hip-Hop verwenden.');return parts;}));
    const result=await go('pow_playlist',{genres:split(genre),aliases,blocked:split(banned)});
    helpers.results(resultbox,result,'plex');
  });

  const templates=details(root,'Eigene Playlistvorlagen für Plex');
  help(templates,'Erstelle bis zu 25 Vorlagen aus Genres oder rund um einen Künstler. Der Zeitplan aktualisiert Entwürfe auf der NVMe im Medienfenster. Erst nach deiner Prüfung wird eine neue Playlist in Plex angelegt. Bestehende Listen bleiben erhalten.');
  const templateSlot=block(templates);
  function showTemplates(state){
    templateSlot.replaceChildren();
    const editSlot=block(templateSlot), entries=block(templateSlot), preview=block(templateSlot);
    function edit(entry){
      const cfg=entry?.config||state.defaults;
      editSlot.replaceChildren();
      const pane=details(editSlot,entry?'Vorlage bearbeiten':'Neue Vorlage erstellen');
      if(entry)pane.open=true;
      const main=fields(pane);
      const name=field(main,'Name der Vorlage',cfg.name);
      const kind=field(main,'Auswahl',cfg.seed?'related':'genres',{genres:'Genre oder Genregruppe',related:'Ähnliche Künstler über Last.fm'});
      const source=field(main,'Künstler und Genreangaben aus',cfg.catalogue,{plex:'Plex-Bibliothek',lidarr:'Überwachte Künstler in Lidarr',qdrant:'Überwachte Künstler in Qdrant'});
      help(pane,'Nur eindeutige Künstler und Titel der eingerichteten Plex-Musikbibliothek sind verfügbar. Die Vorlage kann zusätzlich nach überwachten Künstlern aus Lidarr oder einer vorhandenen Künstler-Sammlung in Qdrant filtern.');
      const genres=fields(pane);
      const tags=field(genres,'Genres, etwa Rock, Electronic, Hip-Hop',cfg.genres.join(', '));
      const aliases=field(genres,'Aliasse, etwa Rap=Hip-Hop',Object.entries(cfg.aliases).map(a=>a.join('=')).join(', '));
      const excluded=field(genres,'Genres auslassen',cfg.excluded.join(', '));
      const artistBox=fields(pane);
      const seedArtist=field(artistBox,'Ausgangskünstler im eigenen Bestand',cfg.seed);
      const vector=field(artistBox,'Bei Quelle Qdrant lokale Vektornachbarn statt Last.fm nutzen',!!cfg.vector_seed);
      const accept=field(artistBox,'Künstlerähnlichkeit aus der gewählten Quelle einmalig oder nach Zeitplan abrufen',false);
      kind.onchange=()=>{
        genres.hidden=kind.value==='related';
        artistBox.hidden=!genres.hidden;
      };
      kind.onchange();
      const settings=fields(pane);
      const banned=field(settings,'Künstler ausschließen, mit Komma trennen',cfg.blocked.join(', '));
      const read=controls(settings,{min_artists:cfg.min_artists,per_artist:cfg.per_artist,limit:cfg.limit,sonic:cfg.sonic,radius:cfg.radius??25,nearby:cfg.nearby??50,
        scheduled:cfg.scheduled,hours:cfg.hours},{
        min_artists:'Mindestens so viele Künstler je Genre oder Liste (1–8)',per_artist:'Titel je Künstler (1–50)',
        limit:'Höchstens so viele Titel (1–50)',sonic:'Klangähnlichkeit aus Plex bevorzugen',radius:'Maximale klangliche Distanz (1–100 %)',nearby:'Nachbartitel prüfen (1–200)',
        scheduled:'Entwurf automatisch aktualisieren',hours:'Intervall in Stunden (1–8760)'
      });
      help(pane,'Je Durchlauf werden bis zu acht Künstler mit je 100 Titeln geprüft. Bei Genrevorlagen wechselt die Auswahl reihum. Fehlende Klangdaten verändern die Reihenfolge nicht.');
      const actions=bar(pane);
      button(actions,'Playlistvorlage speichern',async()=>{
        const related=kind.value==='related';
        const map=related?{}:Object.fromEntries(split(aliases).map(pair=>{
          const parts=pair.split('=').map(x=>x.trim());
          if(parts.length!==2||parts.some(x=>!x))throw Error('Aliasse als Rap=Hip-Hop eintragen.');
          return parts;
        }));
        const config={...read(),name:name.value,catalogue:source.value,seed:related?seedArtist.value:'',
          vector_seed:related&&vector.checked,genres:related?[]:split(tags),aliases:map,excluded:related?[]:split(excluded),blocked:split(banned)};
        if(related&&!accept.checked)throw Error('Bitte die Ähnlichkeitsabfrage bestätigen.');
        if(config.scheduled&&!window.confirm('Dieser Entwurf wird regelmäßig aus den gewählten Quellen neu erstellt. Zeitplan aktivieren?'))return;
        if(entry?.count&&!window.confirm('Beim Speichern wird der bisherige lokale Entwurf verworfen. Fortfahren?'))return;
        showTemplates(await go('pow_mix_save',{id:entry?.id,revision:state.revision,config,consent:related&&accept.checked,confirm:config.scheduled}));
      });
      if(entry)button(actions,'Bearbeitung abbrechen',()=>edit());
    }
    edit();
    const bulk=details(editSlot.parentElement,'Mehrere Vorlagen aus Text hinzufügen');
    help(bulk,'Eine Vorlage pro Zeile eingeben. Die Vorlagen bleiben bis zur jeweiligen Aktualisierung lokal. Automatik und Klangvergleich sind zunächst ausgeschaltet.');
    function lines(title,example){
      const label=el(bulk,'label',title);
      const input=el(label,'textarea');input.placeholder=example;input.rows=3;
      return input;
    }
    const genreText=lines('Name = Genre, weiteres Genre','Workout = Rock, Electronic, Hip-Hop');
    const relatedText=lines('Name = Ausgangskünstler','Im Stil von Radiohead = Radiohead');
    const bulkFields=fields(bulk);
    const origin=field(bulkFields,'Künstlerbestand für alle Vorlagen','plex',{plex:'Plex-Bibliothek',lidarr:'Lidarr',qdrant:'Qdrant'});
    const bulkConsent=field(bulk,'Bei der Erstellung von Künstlerentwürfen die Ausgangsnamen an Last.fm senden',false);
    button(bulk,'Vorlagen gemeinsam speichern',async()=>{
      const configs=[];
      for(const [input,related] of [[genreText,false],[relatedText,true]]){
        for(const line of input.value.split(/\r?\n/)){
          if(!line.trim())continue;
          const pos=line.indexOf('='),name=line.slice(0,pos).trim(),value=line.slice(pos+1).trim();
          if(pos<1||!name||!value)throw Error('Name und Auswahl durch ein Gleichheitszeichen trennen.');
          if(related&&!bulkConsent.checked)throw Error('Abfrage der Ausgangskünstler bei Last.fm bestätigen.');
          const criteria=related?{seed:value}:{genres:value.split(',').map(g=>g.trim()).filter(Boolean)};
          configs.push({name,catalogue:origin.value,...criteria});
        }
      }
      if(!configs.length)throw Error('Zuerst mindestens eine Vorlage eintragen.');
      showTemplates(await go('pow_mix_bulk',{configs,revision:state.revision,consent:bulkConsent.checked}));
    });
    if(!state.rows.length)help(entries,'Noch keine Vorlagen gespeichert.');
    for(const entry of state.rows){
      const card=row(entries), args={id:entry.id,revision:state.revision};
      el(card,'strong',entry.config?.name||'Vorlage einer früheren Verbindung');
      const cfg=entry.config;
      if(cfg)help(card,[cfg.seed?(cfg.vector_seed?'Qdrant · ':'Last.fm · ')+cfg.seed:cfg.genres.join(', '),cfg.catalogue,
        cfg.scheduled?'Alle '+cfg.hours+' Stunden':'Manuell',entry.at?new Date(entry.at*1000).toLocaleString('de-DE'):''].filter(Boolean).join(' · '));
      help(card,entry.note);
      const actions=bar(card);
      if(entry.valid){
        button(actions,'Vorlage bearbeiten',()=>edit(entry));
        button(actions,'Entwurf erstellen',async()=>showTemplates(await go('pow_mix_generate',args)));
        if(cfg.scheduled){
          const management=details(card,'Eigene Plex-Liste automatisch pflegen');
          help(management,'Erstellt nach Vorschau eine eigene Musikliste. Außerhalb geänderte Listen stoppen die Automatik. Beim Bearbeiten oder Entfernen einer Vorlage bleibt die bisherige Liste in Plex bestehen und ihre Zuordnung endet.');
          if(entry.publication&&entry.publication!=='off'){
            help(management,entry.publication==='append'?'Automatisch ergänzen':'Automatisch ergänzen und abgleichen');
            button(management,'Plex-Automatik stoppen',async()=>showTemplates(await go('pow_mix_manage_stop',args)));
          }
          if(entry.count){
            const mode=field(management,'Automatik','append',{append:'Nur ergänzen',refresh:'Auch alte Verknüpfungen aus dieser Liste entfernen'});
            button(management,'Plex-Automatik prüfen',async()=>{
              const p={...args,mode:mode.value};
              const check=await go('pow_mix_manage_preview',p);
              if(window.confirm('„'+check.title+'“ mit '+check.count+' Titeln jetzt und bei künftigen Läufen '+(p.mode==='append'?'ergänzen':'abgleichen und veraltete Verknüpfungen entfernen')+
                    '? Die Mediendateien bleiben erhalten.'))
                showTemplates(await go('pow_mix_manage_enable',{...p,key:check.key,confirm:true}));
            });
            if(entry.linked)button(management,'Eigene Plex-Liste entfernen',async()=>{
              const check=await go('pow_mix_manage_unlink_preview',args);
              if(window.confirm('Nur die eigene Liste „'+check.title+'“ mit '+check.current+' Verknüpfungen aus Plex entfernen? Titeldateien und Vorlage bleiben erhalten.'))
                showTemplates(await go('pow_mix_manage_unlink',{...args,key:check.key,confirm:true}));
            });
          }
        }
        const picker=block(card);
        button(actions,'Titel und Laufverlauf',async()=>{
          const data=await go('pow_mix_review',args);
          picker.replaceChildren();
          const log=details(picker,'Laufverlauf');
          for(const run of data.history)help(log,new Date(run.at*1000).toLocaleString('de-DE')+' · '+run.note);
          const checked=data.rows.map(r=>[field(picker,r.artist+' – '+r.title,true),r.id]);
          const remember=field(picker,'Abgewählte Titel auch bei künftigen Entwürfen auslassen',false);
          const opt=bar(picker);
          if(data.rows.length){
            button(opt,'Alle abwählen',async()=>checked.forEach(([f])=>{f.checked=false;}));
            button(opt,'Auswahl übernehmen',async()=>{
              const keep=checked.filter(([f])=>f.checked).map(([,id])=>id);
              if(window.confirm(keep.length+' Titel im Entwurf behalten? In Plex wird nichts verändert.'))
                showTemplates(await go('pow_mix_select',{...args,keep,confirm:true,remember:remember.checked}));
            });
            button(opt,'KI-Namensvorschlag',async()=>help(picker,(await go('pow_mix_name',args)).name));
            button(opt,'M3U mit Plex-Pfaden',async()=>{
              const list=await go('pow_mix_m3u',args);
              const url=URL.createObjectURL(new Blob([list.content],{type:'audio/x-mpegurl;charset=utf-8'}));
              const a=document.createElement('a');a.href=url;a.download=list.name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
              if(list.missing)help(picker,list.missing+' Titel ohne eindeutigen Plex-Pfad.');
            });
            button(opt,'Titel als CSV',async()=>csvDownload('Playlist.csv',[['Künstler','Titel','Album'],...data.rows.map(x=>[x.artist,x.title,x.album])]));
          }
          if(data.rejected)button(opt,data.rejected+' abgelehnte Titel wieder zulassen',async()=>showTemplates(await go('pow_mix_select',
            {...args,keep:data.rows.map(x=>x.id),confirm:true,restore:true})));
        });
        if(entry.count)button(actions,'Titelauswahl prüfen',async()=>{
          const helper=await tools(), result=await go('pow_mix_open',args);
          helper.results(preview,result,'plex');
        });
      }
      button(actions,'Vorlage entfernen',async()=>{
        if(window.confirm('Vorlage und zugehörigen lokalen Entwurf entfernen? Playlists in Plex bleiben erhalten.'))
          showTemplates(await go('pow_mix_remove',{...args,confirm:true}));
      });
    }
  }
  button(templates,'Playlistvorlagen laden',async()=>showTemplates(await go('pow_mix_list')));

  const radio=details(root,'Künstler mit ähnlicher Musik entdecken');
  help(radio,'Ein bis drei Namen eingeben und durch Kommas trennen. Last.fm liefert ähnliche Künstler und Genres. Optional fließt auch Deezer ein. Eine Bewertung hier verändert nur die künftigen Vorschläge.');
  const rfields=fields(radio);
  const seed=field(rfields,'Ausgangskünstler','');
  const deezer=field(rfields,'Zusätzlich Deezer abfragen',false);
  const consent=field(radio,'Ausgangsnamen und vorgeschlagene Künstler mit den gewählten Diensten abgleichen.',false);
  const rank=controls(fields(details(radio,'Gewichte für Empfehlungen')),Object.fromEntries(Object.entries(pow.rank).filter(([k])=>k!=='weight_freshness')),{
    weight_similarity:'Ähnlichkeit',weight_agreement:'Übereinstimmung der Quellen',weight_tag_fit:'Genres',
    weight_obscurity:'Wenig bekannte Künstler',weight_feedback:'Meine Bewertungen',
    close_fit:'Sehr ähnlich ab (0–1)',wildcard_fit:'Überraschung unter (0–1)',diversity:'Abwechslung (0–1)'
  });
  const musicOnly=field(radio,'Erkannte Podcasts und reine Videokanäle ausblenden',true);
  const radiobar=bar(radio), offers=block(radio);
  button(radiobar,'Empfehlungen abrufen',async()=>{
    offers.replaceChildren();
    const result=await go('pow_radio',{music_only:musicOnly.checked,seeds:seed.value.split(',').map(s=>s.trim()),deezer:deezer.checked,
                                      consent:consent.checked,rank:{...pow.rank,...rank()}});
    if(!result.rows.length)help(offers,'Keine neuen Künstler gefunden.');
    for(const r of result.rows){
      const line=row(offers);
      el(line,'strong',r.artist);
      help(line,[{close:'Nah am Geschmack',branching:'Neue Richtung',wildcard:'Überraschung'}[r.bucket],
                 'Ähnlich wie '+r.seeds.join(', '),r.shared.join(' / '),r.sources.join(' + '),'Wert '+r.score].filter(Boolean).join(' · '));
      const actions=bar(line);
      for(const [value,title] of Object.entries({more:'Mehr davon',skip:'Nicht für mich',known:'Schon bekannt'})){
        button(actions,title,async()=>{
          await go('pow_vote',{batch:result.batch,id:r.id,value});
          actions.replaceChildren();help(actions,title+' · gespeichert');
        });
      }
      if(pow.enabled)artist(line,r.artist);
    }
    button(offers,'Alle lokalen Künstlerbewertungen zurücksetzen',async()=>{
      if(window.confirm('Alle Bewertungen in diesem Empfehlungsprofil zurücksetzen?')){
        await go('pow_vote',{batch:result.batch,value:'reset'});offers.replaceChildren();help(offers,'Bewertungen entfernt.');
      }
    });
  });
  const studio=details(root,'Mein Hörprofil und persönliche Empfehlungen'), studioBody=block(studio);
  function showStudio(s){
    studioBody.replaceChildren();
    const send=(action,p={})=>go('studio_'+action,{...p,revision:s.revision});
    if(s.changed)help(studioBody,'Das Dienstprofil hat sich geändert. Zeitplan pausiert. Bitte die passenden Hörkonten eintragen.');
    if(s.note)help(studioBody,s.note);
    if(s.approved_job?.status){
      const job=s.approved_job;
      help(studioBody,job.note+' · '+job.names.join(', '));
      if(job.status==='waiting')button(studioBody,'Vorgemerkte Aufnahme abbrechen',async()=>showStudio(await send('cancel',{confirm:true})));
    }
    if(s.due!=null)help(studioBody,s.due?'Nächster Lauf ab '+new Date(s.due*1000).toLocaleString('de-DE'):'Im nächsten freien Medienfenster');
    const editors=[];
    const form=(title,labels)=>{
      const box=details(studioBody,title);
      editors.push(controls(fields(box),Object.fromEntries(Object.keys(labels).map(k=>[k,s.config[k]])),labels));
      return box;
    };
    help(form('Hörquellen und Abgleich',{plex:'Plex-Konto-ID',tautulli:'Tautulli-Nutzer-ID',lastfm:'Last.fm-Name',listenbrainz:'ListenBrainz-Name',
      order:'Priorität der Quellen',verified_seconds:'Nur belegte Hördauer berücksichtigen',min_seconds:'Mindestens gehört (Sekunden)',tolerance:'Doppelte Meldungen (0–600 Sekunden)',
      history_days:'Rückblick für Abruf (1–730 Tage)',days:'Aufbewahrung (1–730 Tage)'}),
      'Trage nur eigene Konten ein. Leere Felder deaktivieren diese Quelle. Der Abgleich speichert lokal bis zu 10.000 Meldungen. Bei Kontowechsel ersetzt der nächste Abgleich den früheren lokalen Verlauf.');
    form('Gewichtung und Ausschlüsse',{half_life:'Halbwertszeit in Tagen (0 = konstant)',recent_days:'Aktuelle Vorlieben in Tagen',recent_factor:'Zusatzgewicht (0–20)',
      min_plays:'Mindestens so oft gehört',library_only:'Nur Künstler aus Lidarr',exclude:'Künstler ausschließen, mit Komma trennen',blocked_tags:'Weitere Lidarr-Tags ausschließen (IDs)'});
    form('Musik entdecken',{seeds:'Bis zu drei bevorzugte Namen, sonst aus Hörprofil',genres:'Genres einschließen',avoid:'Genres ausschließen',
      deezer:'Deezer ergänzen',labs:'ListenBrainz Labs ergänzen',algorithm:'ListenBrainz-Algorithmus',fresh_days:'MusicBrainz-Neuerscheinungen in Tagen (0 = aus)',
      min_listeners:'Mindestens so viele Hörer',max_listeners:'Höchstens so viele Hörer (0 = offen)',per_seed:'Treffer je Ursprung (1–30)',limit:'Kandidaten (1–16)',
      cache_hours:'Belege gültig (1–720 Stunden)',require_mbid:'MusicBrainz-ID voraussetzen',links:'Mindestzahl Ursprünge (1–3)',
      sources:'Mindestzahl Quellen (1–3)',buckets:'Gruppen, mit Kommas trennen',wildcards:'Höchstens so viele Überraschungen',
      image_days:'Bildverweise behalten (Tage)',moods:'Stimmungen, z. B. Ruhe=Jazz, Soul; Sport=Rock',wild_share:'Überraschungen in Prozent (0–100)',blocked_channels:'Weitere Kanäle sperren, durch Komma trennen',
      scheduled:'Regelmäßig abgleichen und Vorschläge erstellen',hours:'Intervall (Stunden)'});
    help(form('Sammelaufnahme in Lidarr',{quality:'Qualitätsprofil-ID',metadata:'Metadatenprofil-ID',tags:'Tags zuweisen (IDs mit Komma trennen)',
      batch:'Künstler je Aufnahme (1–10)',daily:'Tageslimit (1–100)',weekly:'Wochenlimit (1–500)'}),
      'Die Aufnahme benötigt eine Vorschau und gültige MusicBrainz-IDs. Künstler bleiben unbeobachtet.');
    const automatic=details(studioBody,'Gefilterte Aufnahme nach Vorschau');
    help(automatic,'Die Freigabe gilt einmalig und nur für die angezeigten Namen. Ein fertiger Auftrag wird im nächsten Medienfenster erneut geprüft. Neue Vorschläge warten auf eine neue Freigabe.');
    const preset=field(automatic,'Vorgaben der Automatik',s.config.preset||'custom',{custom:'Eigene Schwellen',conservative:'Vorsichtig · 1,80 / 3 Ursprünge',balanced:'Ausgewogen · 1,20 / 2 Ursprünge',aggressive:'Breit · 0,80 / 1 Ursprung'});
    editors.push(()=>({preset:preset.value}));
    form('Bedingungen für die Aufnahme',{auto_score:'Eigener Mindestwert in Hundertsteln',auto_links:'Eigene Mindestzahl Ursprünge',auto_sources:'Mindestzahl Quellen',auto_buckets:'Ähnlichkeitsgruppen',auto_genres:'Genres erlauben',auto_exclude:'Genres ausschließen'});
    help(form('Künstlerkatalog für Playlists',{ollama:'Adresse des Ollama-Servers',model:'Embedding-Modell'}),
      'Für überwachte, ungeschützte Künstler mit MusicBrainz-ID. Bitte eine eigene Qdrant-Sammlung mit passender Vektordimension einrichten.');
    const allow=field(studioBody,'Für Empfehlungen die Künstlernamen und IDs bei Last.fm und den gewählten Anbietern abgleichen.',false);
    help(studioBody,'Speichern ersetzt den bisherigen Zeitplan und das lokale Empfehlungsarchiv. Aktionen verwenden die gespeicherten Werte.');
    const actions=bar(studioBody);
    button(actions,'Hörprofil speichern',async()=>{
      const config=Object.assign({},...editors.map(f=>f()));
      if((!s.archive.length&&!config.scheduled)||window.confirm('Hörprofil und Zeitplan übernehmen? Das Empfehlungsarchiv wird geleert.'))
        showStudio(await send('save',{config,consent:allow.checked}));
    });
    const output=block(studioBody);
    for(const [action,label] of Object.entries({preview:'Abgleich simulieren',sync:'Abgleichen',backfill:'Verlauf nachladen',report:'Hörprofil anzeigen'})){
      button(actions,label,async()=>{
        const result=await send(action);
        output.replaceChildren();
        el(output,'strong',result.plays+' Wiedergaben aus '+result.reports+' Meldungen');
        help(output,result.duplicates+' doppelt · '+result.added+' neue Meldungen · '+Object.entries(result.sources).map(([k,v])=>k+' '+v).join(' · '));
        for(const err of result.errors)help(output,err);
        if(result.limit)help(output,'Obergrenze für den lokalen Verlauf erreicht.');
        if(result.examples.length){
          const box=details(output,'Beispiele für zusammengeführte Meldungen');
          for(const d of result.examples)help(box,d.artist+' – '+d.title+' · '+d.sources.join(' + ')+' → '+d.primary);
        }
        for(const artist of result.artists)help(output,artist.name+' · '+artist.plays+' Wiedergaben · aktuell '+artist.current+' · Gewicht '+artist.weighted);
      });
    }
    const savedQueues=new Map(Object.entries(s.sample_queues||{})), archiveLinks=new Map();
    function queueChanged(batch,count,stamp){
      if(count)savedQueues.set(batch,{count,stamp});
      else savedQueues.delete(batch);
      const link=archiveLinks.get(batch);
      if(link){
        link.hidden=!count;
        link.textContent='Gespeicherte Hörproben öffnen ('+count+')';
      }
    }
    function recommendations(result,restore=false){
      output.replaceChildren();
      el(output,'strong','Ausgehend von '+result.seeds.join(', '));
      const review=bar(output);
      const args={batch:result.batch,at:result.at};
      button(review,'Aktuelle Filter simulieren',async()=>{
        const config=Object.assign({},...editors.map(f=>f()));
        const res=await send('curate',{...args,mode:'simulate',config});
        help(output,'Mit den eingestellten Filtern · '+res.artists.join(', '));
        help(output,'Mit Kennung, vor Live- und Quotenprüfung · '+res.addable.join(', '));
      });
      button(review,'Aufnahmeprofil simulieren',async()=>{
        const config=Object.assign({},...editors.map(f=>f()));
        const res=await send('simulate_auto',{...args,config});
        for(const entry of res.rows)help(output,entry.artist+' · '+(entry.reason||'Geeignet vor Live-Prüfung'));
      });
      button(review,'Gefilterte Aufnahme vorbereiten',async()=>{
        const check=await send('suggest',args);
        const summary=check.artists.map(a=>a.artistName+' → '+a.rootFolderPath+' · '+a.foreignArtistId).join('\n');
        if(window.confirm('Einmalig im nächsten freien Medienfenster unbeobachtet aufnehmen?\n'+summary))
          showStudio(await send('schedule',{...args,key:check.key,confirm:true}));
      });
      button(review,'Dieselben Künstler neu anreichern',async()=>{
        if(window.confirm('Diese Künstlerliste bei Last.fm und nach den Einstellungen bei MusicBrainz aktualisieren? Die ursprünglichen Bewertungen bleiben als Vergleich erhalten.'))
          recommendations(await send('update_metadata',{...args,confirm:true,consent:allow.checked}));
      });
      button(review,'Vorschläge als CSV exportieren',async()=>csvDownload('Empfehlungen.csv',[['Künstler','MusicBrainz','Gewicht','Gruppe','Quellen','Genres','Stimmungen'],...result.rows.map(r=>[r.artist,r.mbid,r.score,r.bucket,r.sources.join(', '),r.tags.join(', '),(r.moods||[]).join(', ')])]));
      for(const [mode,label] of Object.entries({mbid:'Ohne MusicBrainz-ID aussortieren',channels:'Nichtmusikalische Kanäle aussortieren'})){
        button(review,label,async()=>{
          if(window.confirm(label+'? Nur dieser lokale Vorschlagslauf wird geändert.'))
            showStudio(await send('curate',{...args,mode,confirm:true}));
        });
      }
      button(review,'Lauf mit frischen Katalogdaten wiederholen',async()=>{
        if(window.confirm('Künstlernamen und IDs erneut an die eingerichteten Quellen senden? Die bisherige Auswahl bleibt im Archiv.'))
          showStudio(await send('curate',{...args,mode:'refresh',confirm:true,consent:allow.checked}).then(()=>go('studio_state')));
      });
      const chosen=[];
      const player=block(output);
      const sampler=window.BAsamples31({
        player,send,batch:result.batch,el,field,fields,help,row,button,bar,
        saved:savedQueues.get(result.batch),queueChanged,
        mark:ids=>{
          const selected=new Set(ids);
          const matches=chosen.filter(([,id])=>selected.has(id));
          if(matches.length!==selected.size)throw Error('Empfehlungen neu laden.');
          for(const [f,id] of chosen)f.checked=selected.has(id);
          return matches.filter(([,,has])=>!has).length;
        }
      });
      for(const [category,label] of Object.entries({close:'Vertraut',branching:'Neue Richtung',wildcard:'Überraschung'})){
        const matches=result.rows.filter(x=>x.bucket===category);
        if(!matches.length)continue;
        el(output,'h4',label);
        for(const rec of matches){
          const card=row(output);
          chosen.push([field(card,rec.artist,false),rec.id,!!rec.mbid]);
          button(card,'Hörprobe und Links prüfen',()=>sampler([rec.id]));
          help(card,[rec.seeds.join(', '),rec.sources.join(' + '),rec.tags.join(', '),(rec.moods||[]).join(', '),rec.latest,'Wert '+rec.score].filter(Boolean).join(' · '));
          const why=details(card,'Warum diese Empfehlung?');
          if(rec.shared?.length)help(why,'Gemeinsame Merkmale · '+rec.shared.join(', '));
          for(const [k,v] of Object.entries(rec.parts||{})){
            const label={similarity:'Ähnlichkeit',agreement:'Übereinstimmung',tag_fit:'Überschneidung der Stile',obscurity:'Seltenheit',freshness:'Aktualität',feedback:'Deine Bewertungen'}[k]||k;
            help(why,label+' · '+v.points+' Punkte bei Gewicht '+v.weight);
          }
          button(card,'KI-Kurzbeschreibung',async()=>help(card,(await send('describe',{batch:result.batch,ids:[rec.id]})).reason));
          if(pow.enabled)artist(card,rec.artist);
        }
      }
      if(!result.rows.length)help(output,'Keine passenden Empfehlungen gefunden.');
      if(chosen.length)button(output,'Hörproben der Auswahl',()=>sampler(chosen.filter(([f])=>f.checked).map(([,id])=>id)));
      if(chosen.length)button(output,'Sammelaufnahme prüfen',async()=>{
        if(chosen.some(([f,,has])=>f.checked&&!has))throw Error('Für jede Aufnahme eine MusicBrainz-ID voraussetzen.');
        const p={ids:chosen.filter(([f])=>f.checked).map(([,id])=>id),batch:result.batch};
        const preview=await send('preview_add',p);
        if(window.confirm('Unbeobachtet aufnehmen?\n'+preview.artists.map(a=>a.artistName+' → '+a.rootFolderPath+' · '+a.foreignArtistId).join('\n'))){
          const result=await send('add',{...p,key:preview.key,confirm:true});
          output.replaceChildren();help(output,result.added+' Künstler aufgenommen.');
        }
      });
      if(restore)return sampler.restore();
    }
    button(actions,'Empfehlungen ermitteln',async()=>recommendations(await send('discover',{consent:allow.checked})));
    const runs=details(studioBody,'Frühere Empfehlungen und Aufnahmen');
    const statsRange=fields(runs);
    const daysBack=field(statsRange,'Vorschläge der letzten 7 bis 365 Tage',90);
    const observed=field(statsRange,'Tage ab Vorschlag oder Aufnahme',30);
    const scorecard=block(runs);
    button(runs,'Bilanz nach Quelle und Gruppe',async()=>{
      const data=await send('insights',{days:Number(daysBack.value),window_days:Number(observed.value)});
      scorecard.replaceChildren();
      help(scorecard,'Ein Treffer zählt ab der Aufnahme oder dem ersten Vorschlag im gewählten Fenster. Offene Vorschläge zählen erst nach Ablauf dieses Fensters.');
      if(data.limited)help(scorecard,'Der lokale Hörverlauf ist für diesen Zeitraum unvollständig. Fehlende Wiedergaben können die Quote senken.');
      if(data.lastSync)help(scorecard,'Letzter Abruf · '+new Date(data.lastSync*1000).toLocaleString('de-DE'));
      const line=(label,g,rate)=>help(scorecard,label+' · '+g.suggested+' Vorschläge · '+g.added+' aufgenommen · '+g.rejected+' abgelehnt · '+g.pending+' offen · '+g.hits+' von '+g.measurable+' gehört'+(rate==null?'':' ('+Math.round(rate*100)+' %)'));
      line('Gesamt',data.totals,data.hit_rate);
      for(const tip of data.insights)help(scorecard,tip);
      for(const [label,items] of [['Quelle',data.by_source],['Gruppe',data.by_bucket]])for(const item of items)line(label+' '+item.key,item,item.hit_rate);
    });
    button(runs,'Bilanz der letzten sieben Tage',async()=>{
      const record=await send('stats');
      help(runs,record.added+' von '+record.proposed+' im Archiv vorgeschlagenen Künstlern per Sammelauswahl aufgenommen · '+record.pending+' offene Aufnahmen.');
    });
    for(const rec of s.archive){
      const line=bar(runs);
      button(line,new Date(rec.at*1000).toLocaleString('de-DE')+' · '+rec.seeds.join(', '),async()=>recommendations(rec));
      const link=button(line,'Gespeicherte Hörproben öffnen',()=>recommendations(rec,true));
      archiveLinks.set(rec.batch,link);
      const queue=savedQueues.get(rec.batch);
      queueChanged(rec.batch,queue?.count||0,queue?.stamp);
    }
    for(const a of s.additions)help(runs,[a.artist,a.status,'Ähnlich wie '+a.seeds.join(', '),a.score,new Date(a.at*1000).toLocaleString('de-DE')].join(' · '));
    const sync=details(studioBody,'Qdrant · Vollständiger Abgleich der Künstlerdaten');
    help(sync,'Prüft vorhandene Punkte gegen Lidarr. Erfasst Überwachung, Bibliotheksstatus, Genres und Stimmung. Die Vorschau liest Metadaten, speichert Änderungen verschlüsselt und ist eine Stunde gültig. Ohne Freigabe bleibt Qdrant unverändert. Vektoren werden weder erstellt noch gelöscht.');
    const extra=fields(sync);
    const qdPlex=field(extra,'Musikbibliothek aus Plex abrufen und Zugehörigkeit an Qdrant melden',false);
    const qdLast=field(extra,'Last.fm mit gespeichertem Nutzernamen abfragen und Wiedergabezahlen an Qdrant übermitteln',false);
    const qdEra=field(extra,'Bis zu 20 Künstler-IDs an MusicBrainz senden und fehlende Jahrzehnte ergänzen',false);
    const qdLegacy=field(extra,'Alte Books & Audio-Punkte ohne Eigentümer anhand von UUID, MusicBrainz-ID und Datenfeldern prüfen',false);
    const qdRetire=field(extra,'Nicht mehr in Lidarr vorhandene Künstler als abwesend und unbeobachtet markieren',false);
    const qdOutput=block(sync);
    const full=(mode,p={})=>send('full_sync',{mode,...p});
    const label25={artist_name:'Künstlername',is_monitored_lidarr:'Überwachung',in_lidarr:'In Lidarr',in_plex:'In Plex',
      mood_tags:'Stimmung',genres:'Genres',plex_fulfillment:'Vollständigkeit',era:'Jahrzehnt',total_plays_global:'Wiedergaben',managed_by:'Eigentümer'};
    let busy25=false;
    const showFull=async(mode,args={})=>{
      if(busy25)return;
      busy25=true;
      let paused=false;
      try{
        qdOutput.replaceChildren();
        const progress=help(qdOutput,'Prüfe aktuellen Stand …');
        button(qdOutput,'Nach dem aktuellen Abschnitt pausieren',()=>{paused=true;});
        let r=await full(mode,args);
        while(!paused&&qdOutput.isConnected&&((mode==='apply'&&r.phase==='write')||(['preview','next'].includes(mode)&&r.phase==='scan'))){
          progress.textContent=r.phase==='scan'?r.seen+' Punkte geprüft':r.written+' Änderungen bestätigt';
          mode=r.phase==='scan'?'next':'apply';
          r=await full(mode,{token:r.token,claim:args.claim,confirm:args.confirm});
        }
        qdOutput.replaceChildren();
        if(r.phase==='idle'){help(qdOutput,'Keine aktive Vorschau.');return;}
        const labels={scan:'Prüfung unterbrochen',ready:'Vorschau bereit',write:'Übertragung pausiert',done:'Abgleich abgeschlossen'};
        help(qdOutput,[labels[r.phase],r.seen+' geprüft',r.skipped+' übersprungen',r.unchanged+' unverändert',
          r.changes+' Änderungen',r.claimed+' Altbestände',r.written+' bestätigt',r.era_errors?r.era_errors+' Probleme mit MusicBrainz':''].filter(Boolean).join(' · '));
        help(qdOutput,'Berücksichtigte Quellen und Optionen · '+['Lidarr',r.opts.plex?'Plex':'',r.opts.lastfm?'Last.fm':'',r.opts.era?'MusicBrainz':'',
          r.opts.legacy?'Alte Punkte':'',r.opts.retire?'Abgänge':''].filter(Boolean).join(', '));
        const actions=bar(qdOutput);
        const opts={token:r.token};
        if(r.phase==='scan')button(actions,'Prüfung fortsetzen',()=>showFull('next',opts));
        if(r.phase==='done')return;
        if(r.page>1)button(actions,'Vorige Änderungen',()=>showFull('status',{page:r.page-1}));
        if(r.page*20<r.changes)button(actions,'Weitere Änderungen',()=>showFull('status',{page:r.page+1}));
        for(const row of r.rows)help(qdOutput,[row.name,row.legacy?'Altbestand übernehmen':'',row.retiring?'Nicht mehr in Lidarr':'',
          row.fields.map(k=>label25[k]||k).join(', ')||'Genrezuordnung'].filter(Boolean).join(' · '));
        if(['ready','write'].includes(r.phase)&&r.changes>r.written){
          const claim=r.claimed?field(qdOutput,'Übernahme der '+r.claimed+' alten Punkte ausdrücklich freigeben',false):null;
          button(qdOutput,'Geprüfte Änderungen an Qdrant senden',async()=>{
            if(claim&&!claim.checked)throw Error('Übernahme alter Punkte bestätigen oder ohne diese Option neu prüfen.');
            if(window.confirm((r.changes-r.written)+' verbleibende Punkte über alle Ergebnisseiten aktualisieren? Bereits bestätigte Änderungen bleiben auch nach einem Abbruch gespeichert.')){
              await showFull('apply',{...opts,claim:!!claim?.checked,confirm:true});
            }
          });
        }
        button(qdOutput,'Lokale Vorschau verwerfen',()=>showFull('cancel',opts));
      }catch(e){
        qdOutput.replaceChildren();
        const line=el(qdOutput,'p',(e.message||'Abgleich unterbrochen')+' · Bei unterbrochenen Übertragungen bitte eine neue Vorschau erstellen.','notice error');
        line.setAttribute('role','alert');
      }finally{busy25=false;}
    };
    button(sync,'Künstlerdaten vergleichen',async()=>{
      if(window.confirm('Lidarr, Qdrant und die ausgewählten Quellen abrufen? Dies ersetzt die lokale Vorschau.')){
        await showFull('preview',{consent:true,legacy:qdLegacy.checked,plex:qdPlex.checked,lastfm:qdLast.checked,era:qdEra.checked,retire:qdRetire.checked});
      }
    });
    button(sync,'Letzte lokale Vorschau laden',()=>showFull('status'));
    const retire=field(studioBody,'Entfallene eigene Künstler in Qdrant als nicht mehr überwacht markieren',false);
    button(studioBody,'Künstlervektoren synchronisieren',async()=>{
      if(!window.confirm('Künstlernamen und Genres an das gespeicherte Ollama und Vektoren mit Metadaten an Qdrant senden? Vorhandene Punkte von Books & Audio werden aktualisiert.'))return;
      output.replaceChildren();
      const state=help(output,'Katalog wird geprüft');
      let restart=true, stop=false;
      const cancel=button(output,'Nach diesem Abschnitt anhalten',async()=>{stop=true;});
      try{
        while(!stop){
          const r=await send('vectors',{restart,confirm:true,retire:retire.checked});
          state.textContent=r.count+' von '+r.total+' Künstlern synchronisiert';
          restart=false;
          if(r.left!=null)state.textContent+=' · '+r.left+' veraltete Einträge ausstehend';
          if(r.count>=r.total&&!r.left)break;
        }
      }finally{cancel.remove();}
    });
  }
  button(studio,'Hörprofil und Zeitplan laden',async()=>showStudio(await go('studio_state')));
  function ruleField(parent,pairs){
    const l=el(parent,'label','Eine Regel je Zeile, Quelle -> Ziel');
    const f=el(l,'textarea');f.rows=4;
    f.value=pairs.map(item=>item.key+' -> '+item.value).join('\n');
    return ()=>f.value.split('\n').filter(line=>line.trim()).map(line=>{
      const pair=line.split('->').map(x=>x.trim());
      if(pair.length!==2)throw Error('Eine Quelle und ein Ziel je Zeile angeben.');
      return {key:pair[0],value:pair[1]};
    });
  }
  const search=details(root,'Musik in slskd suchen');
  help(search,'Der Suchbegriff ist im Netzwerk sichtbar. Downloads brauchen eine separate Bestätigung. Neue Suchen teilen das Suchlimit mit Lidarr. Ergebnisse enthalten nur zugelassene Audioformate und keine gesperrten Dateien.');
  const peer=await go('peer_state');
  const readSearch=controls(fields(search),{term:peer.term||'',files:peer.files??100,peers:peer.peers??20,
    tracks:peer.tracks??1,minRate:peer.minRate??0,maxQueue:peer.maxQueue??10,seconds:peer.seconds??15,
    slots:peer.slots??1,retry:peer.retry??2,editions:peer.editions||'',count_mode:peer.count_mode||'exact',
    priority:peer.priority??false,published:peer.published||'',before:peer.before??0,fallback:false,
    template:peer.template||'',singer:'',year:'',normalize:false,discs:false,single:'',minimum:peer.minimum??1,exact:peer.exact??0},{
    priority:'Rang am Titel anzeigen',published:'Veröffentlichung (JJJJ-MM-TT, optional)',before:'Tage vor der Veröffentlichung zulassen',
    slots:'Gleichzeitige Abfragen (1–4)',retry:'Weitere Statusprüfungen (0–10)',editions:'Andere Ausgaben mit Titelanzahl, kommagetrennt',
    count_mode:'Albumumfang prüfen',fallback:'Bei zu wenigen Ergebnissen weitere bestätigte Begriffe suchen',
    template:'Vorlagen mit Semikolon trennen',singer:'Künstler (optional)',year:'Jahr anhängen',normalize:'Akzente und Sonderzeichen entfernen',
    discs:'Varianten für CD und Band anbieten',single:'Einzeltitel als Ersatz',minimum:'Ersatzsuche unter dieser Trefferzahl',exact:'Erwartete Titel je Anbieter (0 = beliebig)',
    term:'Freigegebener Suchbegriff',files:'Dateien (1–500)',peers:'Antworten (1–100)',tracks:'Mindestens so viele Dateien je Anbieter',
    minRate:'Mindestrate in Byte/s',maxQueue:'Maximale Warteschlange',seconds:'Suchdauer in Sekunden (5–60)'
  },{count_mode:{off:'Ohne Albumumfang',exact:'Passend zu einer Ausgabe',lower:'Mindestens kürzeste Ausgabe',unfitting:'Unpassende Umfänge ausschließen'}});
  help(search,'Beispiel für eine Vorlage mit Ersatzsuche „{{Artist.Name}} {{AlbumTitle}} {{AlbumYear}}; {{CleanAlbumQuery}}“. Weitere Anfragen erst nach Bestätigung.');
  const presets=details(search,'Suchvorlagen verwalten');
  const presetBox=block(presets);
  const showPresets=state=>{
    presetBox.replaceChildren();
    const name=field(presetBox,'Name der Vorlage','');
    async function change(action,key){
      if(!window.confirm('Vorlage „'+key+'“ '+(action==='save'?'speichern oder ersetzen':'entfernen')+'?'))return;
      showPresets(await go('peer_batch_templates_'+action,{revision:state.revision,confirm:true,name:key,template:readSearch().template}));
    }
    button(presetBox,'Vorlage aus dem Suchformular speichern',async()=>change('save',name.value.trim()));
    for(const [key,expr] of Object.entries(state.rows)){
      const line=row(presetBox);help(line,key+' · '+expr);
      button(line,'Ins Suchformular übernehmen',async()=>{name.value=key;readSearch.setText('template',expr);});
      button(line,'Entfernen',async()=>change('remove',key));
    }
  };
  button(presets,'Vorlagen laden',async()=>showPresets(await go('peer_batch_templates_list')));
  const peerBar=bar(search), peerOut=block(search);
  function showSearch(current){
    peerOut.replaceChildren();
    if(!current.id)return;
    help(peerOut,[current.term,new Date(current.at*1000).toLocaleString('de-DE'),current.status,current.id].join(' · '));
    button(peerOut,'Suchergebnisse prüfen',async()=>{
      const helpers=await tools();
      const reply=await go('peer_results',{id:current.id});
      helpers.results(peerOut,reply,'slskd');
      for(const term of reply.alternatives||[])button(peerOut,'Ersatzsuche · '+term,async()=>{
        if(window.confirm('„'+term+'“ im Netzwerk senden?'))
          showSearch(await go('peer_start',{...current,term,template:'',consent:true}));
      });
    });
  }
  showSearch(peer);
  button(peerBar,'Suche starten',async()=>{
    const args=readSearch();
    const plan=await go('peer_terms',args);
    if(window.confirm('„'+plan.terms[0]+'“ jetzt als Suchbegriff über slskd im Netzwerk senden?'))
      showSearch(await go('peer_start',{...args,consent:true}));
  });

  const groupSearch=details(search,'Suchgruppe und automatische Ersatzsuche');
  help(groupSearch,'Die Gruppe verwendet die oben eingegebenen Begriffe und Vorlagen. Nur vorab bestätigte Suchanfragen werden gesendet. Die Suche endet nach einem ausreichenden Treffer, nach 24 Stunden oder beim Anhalten. Downloads bleiben einzeln freizugeben.');
  const batchPanel=block(groupSearch);
  const showGroup=async s=>{
    batchPanel.replaceChildren();
    if(s.note)help(batchPanel,s.note+' · '+s.remaining+' noch nicht gesendet');
    for(const job of s.requests||[]){
      const line=row(batchPanel);
      help(line,job.term+' · '+job.status+(job.count!=null?' · '+job.count+' Treffer':''));
      button(line,'Treffer prüfen',async()=>{
        const reply=await go('peer_batch_results',{id:job.id,revision:s.revision});
        (await tools()).results(peerOut,reply,'slskd');
      });
    }
    if(s.due!=null)button(batchPanel,'Weitere Anfragen anhalten',async()=>showGroup(await go('peer_batch_stop',{revision:s.revision,confirm:true})));
    else button(batchPanel,'Suchgruppe prüfen',async()=>{
      const config=readSearch(),{terms}=await go('peer_terms',config);
      const subset=config.fallback?terms:terms.slice(0,config.slots);
      if(window.confirm('Alle folgenden Suchbegriffe für slskd freigeben?\n'+subset.join('\n')))
        await showGroup(await go('peer_batch_start',{...config,terms,revision:s.revision,consent:true}));
    });
  };
  button(groupSearch,'Gruppe laden',async()=>showGroup(await go('peer_batch_get')));
  const converter=details(root,'Audiokopien konvertieren und exportieren');
  help(converter,'Lokale Simulation ohne Dateizugriff. Mehrere Bedingungen derselben Quelle gelten alternativ. Für den Export wird nur die freigegebene Arbeitskopie auf der NVMe verändert.');
  help(converter,'Eine separate Kopie pro Titel entsteht im Arbeitsordner der NVMe. Bibliothek und Importdateien bleiben unverändert. Dauerhafte Ausgaben bei Bedarf selbst an den gewünschten Ort verschieben.');
  const holder=block(converter);
  function exports(data){
    holder.replaceChildren();
    if(data.changed)help(holder,'Profilwechsel erkannt. Die Regeln vor der Verwendung erneut speichern.');
    help(holder,'Formate für den Export sind FLAC, WAV, AIFF, ALAC, MP3, AAC, Opus, Vorbis, Ogg und WMA, soweit FFmpeg den Codec unterstützt. Beispiel für eine feste Bitrate ist flac -> mp3:192:cbr.');
    const inputs=fields(details(holder,'Zulässige Eingaben für den Export'));
    const formats={mp3:'MP3',flac:'FLAC',aac:'AAC und AAC in M4A',wav:'WAV',opus:'Opus',
      other:'Weitere Formate · ALAC in M4A, AIFF, Vorbis, WMA, APE, AMR'};
    const inputFlags=Object.entries(formats).map(([k,label])=>[k,field(inputs,label,(data.config.inputs||['mp3','flac']).includes(k))]);
    help(inputs,'Diese Auswahl gilt nur für die bestätigten Audiokopien. MP3 und FLAC müssen auch im Musikprofil aktiv sein. Die Dateiprüfung erkennt den Codec in M4A und Ogg. Die Umwandlung erhöht weder die Bittiefe noch die Zielbitrate verlustbehafteter Quellen.');
    const sourceRule=ruleField(holder,data.config.rules);
    help(holder,'Künstlerregeln haben Vorrang. Pro Zeile etwa Künstlername -> opus-160 oder Künstlername -> no-conversion.');
    const artists=ruleField(holder,data.config.artists);
    const extras=controls(fields(holder),{gain:data.config.gain,lyrics:data.config.lyrics,cover:data.config.cover},{
      gain:'ReplayGain pro Titel ermitteln',lyrics:'Eingebetteten Liedtext separat ablegen',cover:'Eingebettetes Cover separat ablegen'
    });
    const examples=fields(holder);
    const readExample=controls(examples,{codec:'flac',sample:96000,quality:24,tag:''},{
      codec:'Quellformat',sample:'Abtastrate in Hz',quality:'Bittiefe oder kbit/s',tag:'Optionaler Künstler-Tag wie no-conversion'
    });
    const testbar=bar(holder), out=block(holder);
    button(testbar,'Regeln testen',async()=>{
      out.replaceChildren();
      const res=await go('tubi_rules',{rules:sourceRule(),...readExample()});
      const v=res.rule;
      help(out,[res.note,...(v?[v.output.toUpperCase(),v.quality,v.sample?v.sample+' Hz':'',v.cbr?'CBR':'']:[])].filter(Boolean).join(' · '));
    });
    const config=()=>({rules:sourceRule(),artists:artists(),...extras(),
      inputs:inputFlags.filter(([,f])=>f.checked).map(([k])=>k)});
    const unchanged=()=>{
      if(Object.entries(config()).some(([key,val])=>JSON.stringify(val)!==JSON.stringify(data.config[key]??(key==='inputs'?['mp3','flac']:undefined))))throw Error('Geänderte Regeln zuerst speichern.');
    };
    button(testbar,'Exportregeln speichern',async()=>{
      const next=await go('tubi_save',{revision:data.revision,config:config()});
      exports(next);help(holder,'Regeln gespeichert.');
    });
    for(const job of data.pending)help(holder,job.title+' · '+job.state+(job.total?' · '+job.progress+'/'+job.total+' Titel':''));
    if(data.pending.length)button(holder,'Vorgemerkte Audioexporte abbrechen',async()=>{
      if(window.confirm('Alle noch offenen Audioexporte des Profils abbrechen?'))exports(await go('tubi_cancel',{confirm:true}));
    });
    if(data.history.length){
      const hist=details(holder,'Letzte Audioexporte');
      for(const entry of data.history){
        const line=row(hist);
        el(line,'strong',entry.title+' · '+entry.status);
        help(line,new Date(entry.at*1000).toLocaleString('de-DE')+' · '+(entry.path||entry.folder||'export-'+entry.key));
        if(entry.path)help(line,[bytes(entry.size),entry.sha256,...entry.extra].join(' · '));
      }
    }
    if(!pow.enabled||data.busy)return;
    const search=field(holder,'Überwachtes Album in Lidarr','');
    const actions=bar(holder),albums=block(holder),choices=block(holder);
    button(actions,'Alben suchen',async()=>{
      unchanged();
      albums.replaceChildren();choices.replaceChildren();
      const results=await go('tubi_find',{term:search.value});
      if(!results.rows.length)help(albums,'Kein geeignetes Album gefunden.');
      for(const item of results.rows){
        button(albums,item.artist+' · '+item.title,async()=>{
          unchanged();
          choices.replaceChildren();
          const args={album:item.id,revision:data.revision},plan=await go('tubi_preview',args);
          el(choices,'strong',plan.artist+' · '+plan.title);
          if(!plan.tracks.length){help(choices,'Keine eindeutig zugeordneten Dateien.');return;}
          let albumGain,loudness,peak,clip,skip,opusMode,timeout,meter;
          if(plan.complete){
            help(choices,'Die Albumzuordnung ist vollständig. Für Album-Gain werden die Dateikennungen geprüft, alle Titel gemeinsam gemessen und die Album-Tags vor der Freigabe nachgelesen. Geeignete Ausgaben sind FLAC, MP3, Opus, Vorbis und M4A.');
            const group=fields(choices);
            albumGain=field(group,'Album-Gain für die gesamte Ausgabe',false);
            meter=field(group,'Album-Messung','ffmpeg',{ffmpeg:'FFmpeg',rsgain:'rsgain · auch Titelwerte schreiben'});
            loudness=field(group,'Ziellautheit (−30 bis −5 LUFS)',-18);
            peak=field(group,'Echte Spitzen messen',true);
            clip=field(group,'Übersteuerung begrenzen','positive',{positive:'Bei Anhebung',always:'Immer',off:'Aus'});
            skip=field(group,'Vorhandene einheitliche Albumwerte beibehalten',false);
            opusMode=field(group,'Album-Tags','standard',{standard:'ReplayGain',r128:'Nur Opus · R128',r128_23:'Nur Opus · R128 bei −23 LUFS',header_track:'Nur Opus · Titelwert im Header (rsgain)',header_album:'Nur Opus · Albumwert im Header (rsgain)'});
            timeout=field(group,'Messdauer je Lauf (10–1800 Sekunden)',240);
          }else help(choices,'Album-Gain erfordert eine eindeutige Ausgabe mit vollständiger Nummerierung und bis zu 100 Titeln.');
          const pick=plan.tracks.map(t=>[t.id,field(choices,[t.title,bytes(t.size),t.format].join(' · '),false)]);
          if(albumGain)albumGain.onchange=()=>{if(albumGain.checked)for(const [,box] of pick)box.checked=true;};
          button(choices,'Audioexport vormerken',async()=>{
            unchanged();
            const ids=pick.filter(x=>x[1].checked).map(x=>x[0]);
            if(!ids.length||ids.length>100)throw Error('Bitte 1 bis 100 Titel wählen.');
            const batch=albumGain?.checked?{album_gain:true,loudness:Number(loudness.value),true_peak:peak.checked,
                clip:clip.value,skip_existing:skip.checked,opus_mode:opusMode.value,timeout:Number(timeout.value),...(meter.value==='rsgain'?{gain_engine:'rsgain'}:{})}:{};
            if(batch.album_gain&&ids.length!==pick.length)throw Error('Für Album-Gain alle Titel auswählen.');
            if(window.confirm(ids.length+' unabhängige Kopien nach den gespeicherten Regeln im Medienfenster erstellen?'))
              exports(await go('tubi_apply',{...args,ids,key:plan.key,...batch,confirm:true}));
          });
        });
      }
    });
  }
  button(converter,'Regeln und Exporte laden',async()=>exports(await go('tubi_state')));
};

/* Powarr AD-18. Never send an external URL to the media player. */
window.BAsamples31=function({player,send,batch,el,field,fields,help,row,button,bar,saved,queueChanged,mark}){
  const opts=fields(player), choices={local:'Eigene Aufnahmen',spotify:'Spotify',youtube:'YouTube'};
  const flags=Object.entries(choices).map(([k,label])=>[k,field(opts,label,k==='local')]);
  const first=field(opts,'Bevorzugte Quelle','local',choices);
  help(player,'Wähle bis zu zehn Künstler. Hörproben spielen bis zu 30 Sekunden aus geprüften lokalen Aufnahmen. Externe Dienste liefern nach Bestätigung nur Titel und Links.');
  const body=el(player,'div');
  let stop=()=>{},pending=false,stamp=saved?.stamp||'';
  async function load(params){
    if(pending)throw Error('Die Hörproben werden noch geladen.');
    pending=true;
    stop();
    let data;
    try{
      const latest=params.restore&&!params.ids&&!params.choose33;
      data=await send('samples',{...params,batch,...(latest?{}:{queue_stamp:stamp})});
    }finally{pending=false;}
    stamp=data.queue_stamp||'';
    queueChanged?.(batch,data.samples.length,stamp);
    if(body.isConnected===false)return;
    stop();
    body.replaceChildren();
    if(!data.samples.length){help(body,'Warteschlange geleert.');return;}
    flags.forEach(([k,f])=>{f.checked=data.providers.includes(k);});
    first.value=data.providers[0];
    const slots=[], ids=data.samples.map(s=>s.id);
    const controls=bar(body), now=help(body,'');
    now.setAttribute('aria-live','polite');
    let active=null,index=-1,watch;
    stop=()=>{
      watch?.disconnect();
      window.removeEventListener?.('pagehide',stop);
      if(active){
        active.onended=active.ontimeupdate=active.onerror=null;
        active.pause();active.removeAttribute('src');active.remove();active=null;
      }
    };
    const labels={hit:'Treffer',missing:'Kein Treffer',failed:'Abfrage fehlgeschlagen',
      unconfigured:'Nicht eingerichtet',expired:'Metadaten abgelaufen'};
    async function play(i){
      if(pending||body.isConnected===false)return;
      stop();
      index=i;
      const item=slots[i];
      if(!item){index=-1;now.textContent='Warteschlange beendet.';return;}
      const audio=active=el(body,'audio');
      if(window.MutationObserver&&body.ownerDocument){
        watch=new window.MutationObserver(()=>{if(!body.isConnected)stop();});
        watch.observe(body.ownerDocument,{childList:true,subtree:true});
      }
      window.addEventListener?.('pagehide',stop);
      audio.preload='none';
      audio.controls=true;
      audio.setAttribute('aria-label',item.title);
      now.textContent=(i+1)+' / '+slots.length+' · '+item.title;
      const next=()=>{if(audio===active)play(i+1);};
      audio.onended=next;
      audio.onerror=()=>{if(audio===active){help(item.line,'Aufnahme nicht mehr verfügbar.');next();}};
      audio.ontimeupdate=()=>{if(audio.currentTime>=30)next();};
      audio.src=item.url;
      try{await audio.play();}
      catch(error){if(active===audio)now.textContent='Wiedergabe im Audioplayer starten oder zum nächsten Titel wechseln.';}
    }
    const change=order=>load(order.length?{restore:true,ids:order}:{clear:true});
    let available=0;
    for(const [i,sample] of data.samples.entries()){
      const line=row(body), artist=sample.artist;
      el(line,'strong',(i+1)+'. '+artist);
      if(sample.fallback)help(line,'Alternative gefunden · '+choices[sample.preferred]);
      const played=new Set();
      for(const item of sample.sources){
        help(line,[choices[item.source],labels[item.status],item.title].filter(Boolean).join(' · '));
        if(item.versions33){
          const v=item.versions33;
          const values={'':'Fassung auswählen'};
          for(const m of v.versions)values[m.token]=[m.album||item.title,m.format,m.origin,m.short].join(' · ');
          if(v.selected&&!values[v.selected])help(line,'Die gewählte Aufnahme fehlt oder hat sich geändert.');
          if(v.total>v.versions.length)help(line,'Die ersten '+v.versions.length+' von '+v.total+' Aufnahmen stehen zur Auswahl.');
          if(v.versions.length){
            const pick=field(fields(line),'Eigene Fassung für '+choices[item.source],values[v.selected]?v.selected:'',values);
            button(line,'Fassung merken',()=>{
              if(!pick.value){help(line,'Bitte zuerst eine Aufnahme wählen.');return;}
              return load({restore:true,choose33:{stamp:v.stamp,token:pick.value}});
            });
          }
          if(v.selected)button(line,'Zuordnung lösen',()=>load({restore:true,choose33:{stamp:v.stamp,token:''}}));
        }
        if((item.source==='local'||item.local_match===true) && !played.has(item.preview) && /^\/api\/care-audio\/[a-f0-9]{32}$/.test(item.preview)){
          played.add(item.preview);
          if(item.local_match)help(line,'Passende eigene Aufnahme · 30 Sekunden');
          const id=slots.length;
          slots.push({url:item.preview,title:artist+' · '+item.title,line});
          button(line,'Hörprobe abspielen',()=>play(id));
        }
        if((item.source==='youtube' && /^https:\/\/www\.youtube\.com\/watch\?v=[a-zA-Z0-9_-]{11}$/.test(item.href))
              || (item.source==='spotify' && /^https:\/\/open\.spotify\.com\/track\/[A-Za-z0-9]{22}$/.test(item.href))){
          const anchor=el(line,'a','Bei '+choices[item.source]+' öffnen');
          anchor.href=item.href;anchor.target='_blank';anchor.rel='noopener noreferrer';
        }
      }
      if(played.size)available++;
      const buttons=bar(line);
      for(const [delta,label] of [[-1,'Nach oben'],[1,'Nach unten']]){
        const j=i+delta;
        if(j>=0 && j<ids.length)button(buttons,label,()=>{
          const order=ids.slice();[order[i],order[j]]=[order[j],order[i]];
          return change(order);
        });
      }
      button(buttons,'Aus Auswahl entfernen',()=>change(ids.filter(id=>id!==sample.id)));
    }
    if(slots.length){
      now.textContent=available+' von '+ids.length+' Künstlern lokal verfügbar.';
      button(controls,'Hörproben nacheinander abspielen',()=>play(0));
      button(controls,'Zurück',()=>play(Math.max(0,index-1)));
      button(controls,'Weiter',()=>play(index+1));
      button(controls,'Stopp',()=>{stop();index=-1;now.textContent='Angehalten.';});
    }else now.textContent='Keine lokale Hörprobe verfügbar.';
    if(mark){
      const feedback=help(controls,'');
      feedback.setAttribute('role','status');
      button(controls,'Diese Künstler im Vorschlag markieren',()=>{
        const missing=mark(ids);
        feedback.textContent=ids.length+' markiert. '+(missing?missing+' ohne MusicBrainz-ID. ':'')+
          'Für Lidarr die Sammelaufnahme getrennt prüfen.';
      });
    }
    button(controls,'Warteschlange leeren',()=>change([]));
    player.scrollIntoView?.({block:'start'});
  }
  const restore=()=>load({restore:true});
  button(player,'Gespeicherte Auswahl laden',restore);
  const select=async ids=>{
    if(!ids.length||ids.length>10)throw Error('Bitte ein bis zehn Künstler auswählen.');
    const providers=flags.filter(([,f])=>f.checked).map(([k])=>k);
    if(!providers.length)throw Error('Mindestens eine Quelle auswählen.');
    if(providers.includes(first.value))providers.unshift(...providers.splice(providers.indexOf(first.value),1));
    const external=providers.filter(k=>k!=='local').map(k=>choices[k]);
    if(external.length && !window.confirm('Ausgewählte Künstlernamen zur Titelsuche an '+external.join(' und ')+' übermitteln?'))return;
    return load({ids,providers,consent:true});
  };
  select.restore=restore;
  return select;
};
