/* No media access on load. A dry comparison never submits an import. */
window.BAimports23 = async function(host, call, workflow) {
  'use strict';
  const ask=(route,body={})=>call('imports.'+route,body);
  const el=(parent,tag,text='',cls='')=>{
    const child=document.createElement(tag);
    if(cls)child.className=cls;
    child.textContent=text;
    parent.append(child);
    return child;
  };
  const div=(p,cls='')=>el(p,'div','',cls);
  const actions=p=>div(p,'card-actions');
  const help=(p,t)=>el(p,'p',t,'help');
  const date=t=>t?new Date(t*1000).toLocaleString('de-DE'):'noch offen';
  const split=s=>s.split(',').map(x=>x.trim()).filter(Boolean);
  function pane(p,title) {
    const box=el(p,'details','','podcast-settings');
    el(box,'summary',title);
    return box;
  }
  function button(p,text,run) {
    const b=el(p,'button',text,'secondary');
    b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      const feedback=help(p,'Wird geprüft …');
      feedback.setAttribute('role','status');
      try{await run(); feedback.remove();}
      catch(e){feedback.textContent=e.message||'Aktion fehlgeschlagen';feedback.className='notice error';}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(p,text,value='',kind='text') {
    const label=el(p,'label',text), input=el(label,'input');
    input.type=kind;
    if(kind==='checkbox')input.checked=!!value;
    else input.value=String(value??'');
    return input;
  }
  function select(parent,text,items) {
    const choice=el(el(parent,'label',text),'select');
    items.forEach((label,i)=>{el(choice,'option',label).value=String(i);});
    return choice;
  }
  function pages(p,data,size,load) {
    if(data.total<=size)return;
    const bar=actions(p);
    if(data.page>1)button(bar,'Zurück',()=>load(data.page-1));
    help(bar,'Seite '+data.page+' von '+Math.ceil(data.total/size));
    if(data.page*size<data.total)button(bar,'Weiter',()=>load(data.page+1));
  }
  function saveFile(name,parts){
      const file=new Blob(parts,{type:'application/json'});
      const url=URL.createObjectURL(file), link=document.createElement('a');
      link.download=name+'.json'; link.href=url; link.click();
      setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function download(p,name,value) {
    button(p,'Bericht speichern',()=>saveFile(name,[JSON.stringify(value,null,2)]));
  }
  if(window.BAimports25)window.BAimports25(host,{ask,el,div,actions,help,date,split,pane,button,field,select,pages,download});
  function assessment(p,answer) {
    const labels={likely_duplicate:'Wahrscheinlich vorhanden',different_version:'Abweichende Fassung',uncertain:'Prüfung erforderlich'};
    help(p,[answer.decision==='skip'?'Übersprungen':answer.recommended?'Vorschlag für Titel '+answer.recommended:'Keine eindeutige Empfehlung',
      labels[answer.verdict],answer.title,answer.at?date(answer.at):'',
      Number.isFinite(answer.confidence)?Math.round(answer.confidence*100)+' %':'',
      answer.reason,answer.cached?'Gespeicherte Bewertung':''].filter(Boolean).join(' · '));
  }
  function choice(p,c) {
    const item=pane(p,[c.album,c.edition,c.disc,c.number,c.title,c.score==null?'':c.score+' %'].filter(Boolean).join(' · '));
    help(item,['Lidarr-ID '+c.id,c.type,c.year,c.status,c.duration?c.duration+' s':'',
      c.duration_delta!=null?'Abweichung '+c.duration_delta+' s':'',c.existing?'Bereits vorhanden':''].filter(Boolean).join(' · '));
    return item;
  }
  function changes(p,preview,body,readOnly=false) {
    for(const entry of preview.changes) {
      el(p,'h4',entry.name);
      for(const [key,value] of Object.entries(entry.after))help(p,key+' · '+(entry.before[key]||'–')+' → '+value);
    }
    if(readOnly)return;
    button(p,'Änderungen vormerken',async()=>{
      if(!confirm('Diese Metadaten auf einer neuen Arbeitskopie ändern und das Original erhalten?'))return;
      const res=await call('batch_apply',{...body,revision:preview.revision});
      help(p,res.added+' Korrekturen zur Prüfung vorgemerkt.');
    });
  }

  const settings=pane(host,'Filter, Prüfzeiten und Ausnahmen');
  const settingsBody=div(settings);
  function renderSettings(data) {
    settingsBody.replaceChildren();
    const policy=data.policy, options=data.options, enabled={}, overrides={}, extra={}, allowed={};
    help(settingsBody,'Aktive Filter halten passende Eingänge zur Prüfung an. Bei einer Filteränderung ist vor der Automatik ein neuer Testimport erforderlich.');
    help(settingsBody,'Mehrere Begriffe oder Tagnummern durch Komma trennen. Ausnahmen betreffen nur den jeweiligen Filter.');
    const labels=help(settingsBody,'');
    button(settingsBody,'Lidarr-Tags anzeigen',async()=>{
      const result=await ask('tags');
      labels.textContent=result.tags.map(t=>t.id+' · '+t.label).join(' / ')||'Keine Tags vorhanden.';
    });
    let count;
    for(const [k,name] of Object.entries(data.labels)) {
      const row=div(settingsBody,'schedule-fields');
      enabled[k]=field(row,name+' zurückhalten',policy.ACTIVE_FILTERS.includes(k),'checkbox');
      if(k==='singles')count=field(row,'Maximale Titelzahl für Singles (0–10)',policy.SINGLES_MAX_TRACKS,'number');
      if(data.keys[k])extra[data.keys[k]]=field(row,'Zusätzliche Begriffe',policy[data.keys[k]].join(', '));
      const key=k.toUpperCase()+'_LET_THROUGH';
      if(key in policy)allowed[key]=field(row,'Zulässige Formulierungen (ein * möglich)',policy[key].join(', '));
      overrides[k]=field(row,'Ausnahme für Künstler mit Lidarr-Tagnummern',policy.exceptions[k].join(', '));
    }
    el(settingsBody,'h4','Abgleich und Nachsuche');
    const opts=div(settingsBody,'schedule-fields'), numbers={};
    for(const [key,label] of Object.entries({
      interval:'Lückenprüfung in Sekunden (0 aus, sonst ab 900)',
      cooldown:'Wiederverwendung je Künstler in Minuten (0–43.200)',
      daily:'Automatische KI-Prüfungen pro UTC-Tag (1–500)',
      review_interval:'Mindestabstand der KI-Prüfungen in Sekunden (60–86.400)',
      similarity:'Titelähnlichkeit in Prozent (65–100)',
      confidence:'Mindestvertrauen der KI in Prozent (60–100)',
      match_percent:'Beets-Trefferschwelle in Prozent (50–100)'
    }))numbers[key]=field(opts,label,options[key],'number');
    const media=field(opts,'Bevorzugte Medien bei Beets',options.media.join(', '));
    const countries=field(opts,'Bevorzugte Länder bei Beets',options.countries.join(', '));
    const ignored=field(opts,'Bei Beets ausgeschlossene Medien',(options.ignored_media||[]).join(', '));
    const modes=['skip','keep','remove','merge'];
    const duplicates=select(opts,'Doppelte Ausgaben im Beets-Abgleich',['Überspringen','Beide Arbeitskopien behalten','Ältere Arbeitskopie ersetzen','Arbeitskopien vereinen']);
    duplicates.value=String(Math.max(0,modes.indexOf(options.duplicate_action)));
    const beetBox=pane(settingsBody,'Aktive Beets-Grundeinstellungen überprüfen');
    const beetInfo=el(beetBox,'pre');
    button(beetBox,'Gespeicherte Einstellungen anzeigen',async()=>{
      beetInfo.textContent=JSON.stringify(await ask('beets_config'),null,2);
    });
    const follow=field(opts,'Nach bestätigtem Takeout-Import fehlende Titel über die Lidarr-Albumsuche suchen',options.takeout_search,'checkbox');
    const resolve=field(opts,'KI für blockierte Zuordnungen einplanen',options.resolve_ai,'checkbox');
    const gaps=field(opts,'KI für abgeschlossene Lückenberichte einplanen',options.gaps_ai,'checkbox');
    const automatic=field(opts,'Eindeutige Zuordnungen nach KI-Prüfung automatisch an Lidarr übermitteln',options.automatic,'checkbox');
    help(settingsBody,'Nur bei zusätzlich freigegebener KI-Automatik für Musik, erfolgreichem Testimport, bestätigter Lücke und übereinstimmenden Aufnahme- und Ausgabenummern. Lückenberichte verschieben keine Titel.');
    help(settingsBody,'Die Nachsuche kann Downloads auslösen. Sie setzt freigegebene Suchen, ein überwachtes Album, einen erfolgreichen Testimport und das Medienfenster voraus.');
    button(settingsBody,'Regeln speichern',async()=>{
      const next={...policy,exceptions:{},ACTIVE_FILTERS:Object.keys(enabled).filter(k=>enabled[k].checked),
        SINGLES_MAX_TRACKS:Number(count.value)};
      for(const [key,input] of Object.entries({...extra,...allowed}))next[key]=split(input.value);
      for(const [key,input] of Object.entries(overrides))next.exceptions[key]=split(input.value).map(Number);
      const opts={media:split(media.value),countries:split(countries.value),ignored_media:split(ignored.value),
        duplicate_action:modes[Number(duplicates.value)]||'skip',takeout_search:follow.checked,
        resolve_ai:resolve.checked,gaps_ai:gaps.checked,automatic:automatic.checked};
      for(const [key,input] of Object.entries(numbers)){
        if(!input.value.trim())throw new Error('Zahlenfelder vollständig ausfüllen.');
        opts[key]=Number(input.value);
      }
      const changed=['takeout_search','resolve_ai','gaps_ai','automatic'].some(k=>opts[k]&&!options[k]);
      if(changed&&!confirm('Gewählte Automatik aktivieren? Je nach Auswahl werden Metadaten an den freigegebenen KI-Anbieter übermittelt, Titel importiert oder Downloads gestartet.'))return;
      if(opts.duplicate_action==='remove'&&!confirm('Ältere Dubletten im temporären Beets-Abgleich ersetzen? Die Bibliothek bleibt unverändert.'))return;
      renderSettings(await ask('configure',{policy:next,options:opts,revision:data.revision,confirm:changed,remove_confirm:opts.duplicate_action==='remove'}));
      help(settingsBody,'Regeln gespeichert.');
    });
  }
  button(settings,'Regeln laden',async()=>renderSettings(await ask('settings')));

  const runs=pane(host,'Wiedervorlagen planen und Laufberichte prüfen'),runBody=div(runs);
  help(runs,'Die Vorschau nutzt den gespeicherten Stand. Im produktiven Lauf prüft Books & Audio fällige Importe erneut und merkt sie für die reguläre Verarbeitung vor. Für beide gilt das Medienfenster.');
  function runStatus(root,r) {
    el(root,'strong',[r.trigger,r.dry?'Vorschau':'Wiedervorlage',date(r.started),r.interrupted?'Abgebrochen':''].filter(Boolean).join(' · '));
    const progress=el(root,'progress');
    progress.setAttribute('aria-label','Fortschritt');
    progress.max=r.total||1;
    progress.value=r.total?r.completed:+!!r.finished;
    help(root,[r.completed+' von '+r.total+' geprüft',r.attention+' auffällig',r.queued+' vorgemerkt',r.failed+' Fehler',
       r.finished?'Ende '+date(r.finished):'Nächste Prüfung frühestens '+date(r.next),r.at?'Datenstand '+date(r.at):''].filter(Boolean).join(' · '));
  }
  function showRuns(data, draft=null) {
    runBody.replaceChildren();
    const update=async(route,p={})=>showRuns(await ask('runs.'+route,{revision:data.revision,...p}));
    if(data.next)help(runBody,'Nächster Start frühestens '+date(data.next));
    if(data.current){
      runStatus(runBody,data.current);
      button(runBody,'Nach aktuellem Arbeitsschritt anhalten',()=>update('stop',{id:data.current.id}));
    } else {
      const tools=actions(runBody);
      button(tools,'Vorschau vormerken',()=>update('start',{dry:true})).disabled=!data.enabled;
      button(tools,'Fällige Einträge erneut prüfen',async()=>{
        if(confirm('Die fälligen Einträge des gespeicherten Profils jetzt für die reguläre Importautomatik vormerken?'))await update('start',{dry:false,confirm:true});
      }).disabled=!data.approved||!data.enabled;
      if(!data.approved)help(runBody,'Produktive Wiederholungen benötigen einen bestätigten Testimport und die freigegebene Musikautomatik.');
    }
    const edit=pane(runBody,'Zeitplan, Filter, KI-Werkzeuge und Meldungen');
    if(draft){
      edit.open=true;
      help(edit,'Entwurf aus der Sicherung vom '+date(draft.at)+'. Zum Übernehmen die Einstellungen prüfen und speichern.');
    }
    const config=(draft||data).config, filters=(draft||data).filters;
    const inputs={},rules={};
    function section(name){el(edit,'h4',name);return div(edit,'schedule-fields');}
    function setting(form,key,label,kind='number'){
      if(typeof kind==='object'){
        const keys=Object.keys(kind), input=select(form,label,Object.values(kind));
        input.value=String(keys.indexOf(config[key]));
        inputs[key]=()=>keys[Number(input.value)];
      }else{
        const input=field(form,label,config[key],kind);
        inputs[key]=()=>kind==='checkbox'?input.checked:kind==='number'?input.valueAsNumber:input.value.trim();
      }
    }
    const schedule=section('Planung');
    setting(schedule,'enabled','Zeitplan aktiv','checkbox');
    setting(schedule,'dry','Nur Vorschau','checkbox');
    setting(schedule,'every','Wiederholung',{day:'Täglich',weekdays:'Montag bis Freitag','1h':'Stündlich','6h':'Alle 6 Stunden','12h':'Alle 12 Stunden'});
    setting(schedule,'at','Startzeit','time');
    setting(schedule,'zone','Zeitzone, z. B. Europe/Berlin','text');
    setting(schedule,'limit','Einträge pro Lauf (1–2000)');
    setting(schedule,'client','Nur dieser Client (leer für alle)','text');
    setting(schedule,'term','Titel enthält','text');
    setting(schedule,'interval','Pause je Schritt in Sekunden (0–3600)');
    setting(schedule,'stop_on_error','Bei Fehler anhalten','checkbox');
    setting(schedule,'max_retries','Weitere Verbindungsversuche (0–8)');
    setting(schedule,'retry_delay','Pause bei Ausfall in Sekunden (30–86400)');
    setting(schedule,'inspect_beets','Arbeitskopien zusätzlich mit Beets einlesen','checkbox');
    setting(schedule,'beet_timeout','Zeitlimit je Beets-Aufruf (5–300 s)');
    setting(schedule,'receipt_timeout','Zeitlimit für Zielbeleg (0–86400 s, 0 wartet unbegrenzt)');
    if('immediate_review' in config)setting(schedule,'immediate_review','Wartezeit ausschalten und bei fehlendem Zielbeleg sofort zur manuellen Prüfung anhalten','checkbox');
    setting(schedule,'rescan_artist','Künstlerordner nach bestätigtem Import in Lidarr neu einlesen','checkbox');
    help(edit,'Audioprüfung und Zielbeleg bleiben verpflichtend. Der zusätzliche Scan kann Festplattenzugriffe auslösen. Er gilt nur im Medienfenster und fügt keine neuen Künstler hinzu.');
    help(edit,'Albumfilter gelten auch für reguläre Importe. Null deaktiviert die jeweilige Grenze. Nach einer Änderung der Filter ist ein neuer Testimport erforderlich. Listen durch Komma trennen.');
    const limits=section('Albumfilter und Ausnahmen');
    const names={timeout:'Lidarr-Lesezeitlimit (2–120 s)',manual_timeout:'ManualImport-Lesezeitlimit (2–120 s)',
      connect_retries:'Lesen bei Verbindungsfehler wiederholen (0–3)',service_retries:'Lesen bei Zeitlimit oder Serverfehler wiederholen (0–3)',
      read_delay:'Pause vor neuem Leseversuch in Sekunden (1–10)',
      expanded:'Albumordner, gleichnamige Künstler und Einzeltitel mit fehlenden Angaben anhand der Ausgabe prüfen',
      loose_score:'Lidarr-Treffer für Einzeltitel mit belegten Aufnahme- und Ausgabe-IDs in % (0 sperrt Einwände)',
      recordings:'Takeout sperren, wenn dieselbe Aufnahme bereits in einem anderen Album vorhanden ist',
      agent_fix:'Eindeutige Positionskorrekturen bestätigter KI-Vorschläge auf Arbeitskopien automatisch importieren',
      min_tracks:'Mindestzahl an Titeln (0–250)',title_score:'Mindesttreffer pro Titel in %',
      album_score:'Gesamtvergleich in %',folder_score:'Albumordner in %',whole_upgrades:'Qualitätswechsel nur für vollständige Alben',
      tag_match:'Bei automatischen Eingängen fehlende MusicBrainz-IDs aus eindeutigen Tags ergänzen',
      takeout_flac:'Takeout darf bestätigte MP3 derselben Ausgabe durch FLAC verbessern',
      recalculate:'Widersprüchliche Zuordnungen auf Arbeitskopien in Lidarr neu berechnen lassen',
      protect:'Geschützte Ordner als absolute Lidarr-Pfade',forbidden:'Ausgeschlossene Pfadteile',system:'Systemordner',
      junk:'Muster für Begleitdateien in der Diagnose, z. B. .cue, *.log'};
    for(const [key,label] of Object.entries(names)){
      if(!(key in filters))continue;
      const v=filters[key]??false, kind=Array.isArray(v)?'text':typeof v==='boolean'?'checkbox':'number';
      const input=field(limits,label,Array.isArray(v)?v.join(', '):v,kind);
      rules[key]=()=>kind==='checkbox'?input.checked:kind==='number'?input.valueAsNumber:split(input.value);
    }
    help(edit,'Für den FLAC-Wechsel müssen die Musikautomatik, Qualitätswechsel und der jeweilige Takeout-Eingang freigegeben sein. Die geprüfte MP3 bleibt auf der NVMe für die eingestellte Rücknahmefrist erhalten. Änderungen erfordern einen neuen Testimport.');
    const ai=section('Zuordnung und KI');
    setting(ai,'match_size','Vergleichstitel pro Datei (1–50)');
    setting(ai,'gap_size','Vergleichstitel je Lücke (1–30)');
    setting(ai,'duration','Laufzeittoleranz in Sekunden (0–30)');
    setting(ai,'albums_per_type','Alben je Typ (0 für alle, maximal 200)');
    setting(ai,'tools','Zusätzliche KI-Werkzeugrunden (0–6)');
    setting(ai,'tags','Werkzeug für Quelltags und Laufzeiten erlauben','checkbox');
    help(edit,'Jede zusätzliche Runde kann eine weitere kostenpflichtige KI-Anfrage auslösen. Das gewählte KI-Profil begrenzt die übermittelbaren Felder. Bei Tags höchstens 20 Dateien pro Download.');
    const notices=section('Berichte und Benachrichtigungen');
    setting(notices,'keep','Gespeicherte Berichte (1–120)');
    setting(notices,'backups','Sicherungen der Laufregeln (0–30)');
    setting(notices,'notify','Meldungen',{off:'Aus',problems:'Nur Probleme',always:'Jeder Lauf'});
    setting(notices,'link','Link in Meldungen (optional)','url');
    const read=items=>Object.fromEntries(Object.entries(items).map(([k,read])=>[k,read()]));
    button(edit,'Laufregeln speichern',async()=>{
      const values=read(inputs);
      if(!confirm((values.enabled&&!values.dry?'Produktiven Zeitplan aktivieren? ':'')+'Regeln übernehmen und ältere Berichte und Sicherungen entsprechend den Grenzen bereinigen?'))return;
      await update('configure',{config:values,filters:read(rules),confirm:true});
    }).disabled=!!data.current;
    if(data.config.notify!=='off')button(edit,'Testmeldung senden',()=>update('test'));
    if(data.backups.length){
      const backup=select(edit,'Gesicherte Einstellungen',data.backups.map(x=>date(x.at)));
      button(edit,'Als Entwurf laden',()=>showRuns(data,data.backups[Number(backup.value)]));
    }
    if(!data.history.length)return;
    const history=pane(runBody,'Laufberichte ('+data.history.length+')');
    if(data.history.some(r=>r.dry))button(history,'Alle Vorschauberichte löschen',async()=>{
      if(confirm('Alle gespeicherten Vorschauen dieses Profils löschen?'))await update('erase',{id:'dry',confirm:true});
    });
    for(const r of data.history){
      const row=el(history,'article','','record');
      runStatus(row,r);
      const controls=actions(row),view=div(row);
      button(controls,'Einträge ansehen',async()=>{
        const report=await ask('runs.report',{id:r.id});
        view.replaceChildren();
        download(view,'Lauf-'+r.id,report);
        function page(index){
          list.replaceChildren();
          for(const data of report.rows.slice(index,index+50)){
            help(list,[data.title,data.client,data.status,data.result,data.reason,data.score?'Gesamttreffer '+data.score.album_score+' %':''].filter(Boolean).join(' · '));
          }
          if(index)button(list,'Vorherige Einträge',()=>page(index-50));
          if(index+50<report.rows.length)button(list,'Weitere Einträge',()=>page(index+50));
        }
        const list=div(view);
        page(0);
      });
      button(controls,'Laufbericht löschen',async()=>{
        if(confirm('Diesen Bericht mit allen Einträgen löschen?'))await update('erase',{id:r.id,confirm:true});
      });
    }
  }
  button(runs,'Läufe und Einstellungen laden',async()=>showRuns(await ask('runs.status')));

  const shares=pane(host,'slskd-Freigaben nach einem bestätigten Import aktualisieren'), shareBody=div(shares);
  help(shares,'slskd liest alle bereits freigegebenen Ordner erneut ein. Neu importierte Musik in diesen Ordnern kann dadurch im Soulseek-Netzwerk verfügbar werden. Das kann weitere Festplatten aufwecken.');
  function showShares(data){
    shareBody.replaceChildren();
    const labels={disabled:'Aus',idle:'Wartet auf den ersten bestätigten Import',waiting:'Vorgemerkt',requested:'Neuprüfung angefordert',busy:'slskd prüft bereits',denied:'Der Schlüssel benötigt Schreibrechte',failed:'slskd hat die Anfrage abgelehnt',cancelled:'Importbeleg nicht mehr gültig',unknown:'Antwort unklar. Kein automatischer Neuversand.'};
    help(shareBody,[labels[data.state],data.count?data.count+' bestätigte Importe':'',
      data.due?'Frühestens '+date(data.due):'',data.at?'Letzte Anfrage '+date(data.at):''].filter(Boolean).join(' · '));
    if(!data.ready){help(shareBody,'Musik und Empfehlungen aktivieren und dort den slskd-Zugang hinterlegen.');return;}
    const active=field(shareBody,'Nur nach bestätigten Importen im Medienfenster neu einlesen',data.enabled,'checkbox');
    const wait=field(shareBody,'Wartezeit nach dem letzten Import in Sekunden (60–86.400)',data.delay,'number');
    button(shareBody,'slskd-Regel speichern',async()=>{
      if(active.checked&&!confirm('Neuprüfung sämtlicher slskd-Freigaben erlauben? Neue Dateien in freigegebenen Ordnern können im Soulseek-Netzwerk verfügbar werden.'))return;
      showShares(await ask('share_settings',{revision:data.revision,enabled:active.checked,delay:Number(wait.value),confirm:active.checked}));
    });
  }
  button(shares,'slskd-Status laden',async()=>showShares(await ask('shares')));

  const clients=pane(host,'Clientprofile aus Lidarr übernehmen'), clientList=div(clients);
  help(clients,'Der Import ergänzt neue Profile. Prüfe die Zieladresse und gib den Zugang selbst ein. Bestehende Profile und aktive Eingänge bleiben unverändert.');
  button(clients,'Verbindungen aus Lidarr lesen',async()=>{
    const data=await ask('clients');
    clientList.replaceChildren();
    if(!data.suggestions.length)help(clientList,'Keine unterstützten Verbindungen mit vollständigen Adressen gefunden.');
    for(const entry of data.suggestions){
      const box=pane(clientList,[entry.name,entry.kind,entry.enabled?'Aktiv':'In Lidarr inaktiv'].join(' · '));
      help(box,entry.url);
      if(entry.exists){help(box,'In Books & Audio bereits gespeichert.');continue;}
      const inputs=div(box,'schedule-fields');
      const user=field(inputs,'Benutzername',entry.user),category=field(inputs,'Musikkategorie',entry.category);
      const prefix=field(inputs,'Downloadpfad im Client','/downloads');
      const key=field(inputs,'Passwort oder API-Schlüssel','','password');
      key.autocomplete='new-password';
      const torrent=['transmission','qbittorrent','utorrent','deluge'].includes(entry.kind);
      const ratio=torrent&&field(inputs,'Mindestverhältnis für Torrents',1,'number');
      const hours=torrent&&field(inputs,'Mindestdauer in Stunden',24,'number');
      button(box,'Als neues Clientprofil speichern',async()=>{
        if(!confirm('Das neue Profil für '+entry.url+' speichern?'))return;
        const request={revision:entry.revision,user:user.value,category:category.value,key:key.value,
          prefix:prefix.value,confirm:true};
        if(torrent){
          if(!ratio.value.trim()||!hours.value.trim())throw new Error('Beide Seedziele angeben.');
          request.seed_ratio=Number(ratio.value);request.seed_hours=Number(hours.value);
        }
        try{await ask('add_client',request);}
        finally{key.value='';}
        box.replaceChildren();
        el(box,'summary',entry.name+' · Gespeichert');
        help(box,'Im Bereich Clientprofile prüfen und erst danach einem Eingang zuordnen.');
      });
    }
  });

  const queue=pane(host,'Alle Downloads und blockierte Importe');
  const queueBody=div(queue);
  const decisions=pane(queue,'Dauerhaftes KI-Protokoll'),decisionBody=div(decisions);
  async function decisionLog(page=1,top){
    const data=await ask('decisions',{page,top});
    decisionBody.replaceChildren();
    help(decisionBody,data.total+' Einträge seit Aktivierung dieses Protokolls');
    pages(decisionBody,data,50,n=>decisionLog(n,data.top));
    if(data.rows.length)download(decisionBody,'Entscheidungen-'+data.page,data);
    for(const entry of data.rows){
      const card=el(decisionBody,'article','','record');
      el(card,'strong',entry.title||'Ohne Titel');
      help(card,[date(entry.at),entry.kind,entry.state,entry.artist,entry.choice?'Titel '+entry.choice:'',
        Number.isFinite(entry.confidence)?Math.round(100*entry.confidence)+' %':'',entry.reason].filter(Boolean).join(' · '));
      if(entry.tools?.length)help(card,'Werkzeuge · '+entry.tools.join(', '));
    }
  }
  button(decisions,'Entscheidungen laden',()=>decisionLog());
  button(queue,'Gespeicherten Stand anzeigen',async()=>{
    const report=await ask('queue');
    queueBody.replaceChildren();
    help(queueBody,report.rows.length+' Einträge · '+(report.blocked||0)+' blockiert oder unvollständig zugeordnet · Letzter Abruf '+date(report.at));
    if(report.warning)help(queueBody,report.warning);
    if(report.history?.length){
      const box=pane(queueBody,'Verlauf der KI-Prüfungen');
      for(const row of report.history)help(box,[date(row.at),row.kind,row.title,row.state,row.choice?'Titel '+row.choice:'',row.reason].filter(Boolean).join(' · '));
    }
    if(report.searches.length){
      const history=pane(queueBody,'Letzte Takeout-Nachsuchen');
      for(const row of report.searches){
        const label=help(history,[row.state,date(row.after),row.command?'Lidarr-Auftrag '+row.command:''].filter(Boolean).join(' · '));
        if(row.state==='sent')button(history,'Suchauftrag '+row.command+' prüfen',async()=>{
          const item=await ask('search_status',{command:row.command});
          label.textContent='Lidarr-Auftrag '+item.command+' · '+item.state;
        });
      }
    }
    download(queueBody,'Lidarr-Warteschlange',report);
    const filters=div(queueBody,'schedule-fields'), states=Object.keys(report.counts);
    const category=select(filters,'Zustand',['Alle',...states.map(s=>s+' ('+report.counts[s]+')')]);
    const term=field(filters,'Titel oder Client','','search'), rows=div(queueBody);
    function show(page=1){
      rows.replaceChildren();
      const state=states[Number(category.value)-1];
      const list=report.rows.filter(r=>(!state||state===r.status)&&(r.title+' '+r.client).toLowerCase().includes(term.value.toLowerCase()));
      pages(rows,{page,total:list.length},40,show);
      if(!list.length)help(rows,'Keine passenden Einträge.');
      for(const r of list.slice((page-1)*40,page*40)) {
        const panel=pane(rows,r.title+' · '+r.status);
        if(r.comparison){
          const c=r.comparison;
          help(panel,c.count+' Downloads für Album '+c.target[1]+' · '+(c.quality||'Qualität unbekannt')+
            (c.rank&&c.rank===c.best?' · Höchste gemeldete Qualität, vorrangige Prüfung':''));
        }
        help(panel,[r.client,'Zustand seit '+date(r.since),r.added?'Hinzugefügt '+date(r.added):'',r.percent!=null?r.percent+' %':'',r.eta,r.triage,r.reason].filter(Boolean).join(' · '));
        if(r.job&&['Import blockiert','Zuordnung fehlt','Weitere Prüfung'].includes(r.status)){
          if(workflow?.review)button(panel,'Im Prüfplatz öffnen',()=>workflow.review(r.job));
          const diagnostic=div(panel);
          button(panel,'Downloadordner prüfen',async()=>{
            const result=await ask('inventory',{job:r.job});
            diagnostic.replaceChildren();
            help(diagnostic,result.summary);
            for(const line of result.items)help(diagnostic,line.label+' · '+line.count);
            for(const warning of result.warnings)help(diagnostic,warning);
            download(diagnostic,'Ordnerdiagnose',result);
          });
        }
      }
    }
    category.onchange=term.oninput=()=>show();show();
  });

  const gap=pane(host,'Fehlende Titel in anderen Ausgaben finden');
  help(gap,'Vergleicht fehlende Titel je Künstler mit vorhandenen Aufnahmen. Ein neuer Vergleich ersetzt den letzten Bericht. Die automatische Prüfung läuft in kleinen Schritten im Medienfenster.');
  const gapActions=actions(gap), gapBody=div(gap);
  async function gaps(page=1,route='gaps') {
    const report=await ask(route,{page});
    gapBody.replaceChildren();
    if(report.start==null){help(gapBody,'Noch kein aktueller Durchlauf.');return;}
    if(report.loading)help(gapBody,'Wunschliste geladen · '+report.received+' von '+report.wanted+' Einträgen');
    help(gapBody,[report.completed+' von '+report.artists+' Künstlern',report.tracks+' fehlende Titel',report.total+' mögliche Entsprechungen',
      report.cached+' Künstler aus dem Zwischenspeicher','Abschluss '+date(report.finished)].join(' · '));
    if(report.errors.length)help(gapBody,'Nicht vollständig geprüft für die Künstlernummern '+report.errors.join(', '));
    if(!report.finished)button(gapBody,'Nächste Gruppe prüfen',()=>gaps(page,'gaps.next'));
    if(report.items.length)download(gapBody,'Albumlücken-Seite-'+page,report);
    if(report.finished&&report.total>25&&report.revision)button(gapBody,'Gesamten Bericht speichern',async()=>{
      const progress=help(gapBody,'Bereite JSON-Export vor …');
      const chunks=['{"summary":'+JSON.stringify({...report,items:undefined,page:undefined})+',"items":['];
      let size=0,count=0;
      try{
        for(let part=1;part<=Math.ceil(report.total/25);part++){
          if(!gapBody.contains(progress))return;
          const current=await ask('gaps',{page:part,revision:report.revision});
          if(current.revision!==report.revision||current.total!==report.total)throw new Error('Der Bericht wurde während des Exports geändert.');
          for(const row of current.items){
            const text=JSON.stringify(row);
            size+=text.length;
            if(size>16000000)throw new Error('Bericht zu groß. Bitte einzelne Seiten speichern.');
            chunks.push((count++?',':'')+text);
          }
          progress.textContent=count+' von '+report.total+' Vorschlägen vorbereitet.';
        }
        if(count!==report.total)throw new Error('Bericht unvollständig. Bitte neu laden.');
        chunks.push(']}');
        saveFile('Albumlücken-Gesamt',chunks);
      }finally{progress.remove();}
    });
    pages(gapBody,report,25,gaps);
    for(const item of report.items){
      const row=pane(gapBody,item.album+' · '+item.title);
      help(row,'Künstler '+item.artist_id+' · Titel '+item.track_id);
      for(const c of item.choices)choice(row,c);
      const result=div(row);
      if(item.assessment)assessment(result,item.assessment);
      button(row,'KI-Vergleich anfordern',async()=>{
        const answer=await ask('gaps.ai',{page,key:item.key,revision:report.revision});
        result.replaceChildren();assessment(result,answer);
      });
    }
  }
  button(gapActions,'Bericht laden',()=>gaps());
  button(gapActions,'Neu vergleichen',()=>gaps(1,'gaps.start'));

  const mapper=pane(host,'Nicht zugeordnete Musikordner prüfen');
  help(mapper,'Die Vorschau übernimmt unzugeordnete Dateien aus Lidarr. Die optionale Ordnerprüfung liest zusätzlich die Medienplatte und berücksichtigt bisher unbekannte Ordner.');
  const inputs=div(mapper,'schedule-fields');
  const disk=field(inputs,'Musikverzeichnis mitprüfen',false,'checkbox'), refresh=field(inputs,'Albumliste dabei neu laden',false,'checkbox');
  const limit=field(inputs,'Ordner pro Stapel (1–20)',3,'number');
  const beetsBulk=field(inputs,'Nach der Tonprüfung mit Beets abgleichen',false,'checkbox');
  const genres=field(inputs,'Fehlende Genres über Last.fm ermitteln',false,'checkbox');
  const featuring=field(inputs,'Gastauftritte im Titel anzeigen',false,'checkbox');
  const applyTags=field(inputs,'Bei bestätigten MusicBrainz-IDs Korrekturen auf neuen Kopien vormerken',false,'checkbox');
  function permissions(){
    if(!confirm('Titel, Künstler und Album der Arbeitskopien zur Erkennung an MusicBrainz senden?'))return;
    if(genres.checked&&!confirm('Für die Genre-Prüfung zusätzlich Metadaten an Last.fm senden?'))return;
    return {external:true,genres:genres.checked,lastfm:genres.checked,featuring:featuring.checked};
  }
  const mapActions=actions(mapper), mapBody=div(mapper);
  const statuses={pending:'Offen',outside:'Nur im Dateisystem',queued:'Vorgemerkt',done:'Geprüft',existing:'Bereits erfasst',failed:'Fehler'};
  async function mapping(page=1,route='state',options={}){
    const data=await ask('mapper.'+route,{page,...options});
    mapBody.replaceChildren();
    help(mapBody,[data.total+' Ordner','Prüfung '+date(data.at),'Albumliste '+date(data.cache),
      ...Object.entries(data.counts).map(([k,v])=>v+' '+statuses[k])].join(' · '));
    if(!data.total)return;
    const payload={confirm:true,revision:data.revision};
    const controls=actions(mapBody);
    if(data.counts.pending||data.counts.outside)button(controls,'Nächsten Stapel vormerken',()=>{
      const approval=beetsBulk.checked?permissions():{};
      if(!approval)return;
      const automatic=beetsBulk.checked&&applyTags.checked;
      if(confirm('Die nächsten offenen Ordner auf die NVMe kopieren und prüfen lassen?'+(automatic?' Bestätigte Tags werden auf weiteren Kopien geändert.':'')))
        return mapping(page,'resume',{...payload,...approval,disk:disk.checked,limit:Number(limit.value),beets:beetsBulk.checked,automatic});
    });
    if(data.counts.queued)button(controls,'Prüfergebnisse abgleichen',()=>mapping(page,'sync',payload));
    if(data.counts.failed)button(controls,'Fehler erneut vormerken',()=>mapping(page,'retry',payload));
    if(data.rows.some(row=>row.beets?.state==='waiting'))button(controls,'Geplante Beets-Prüfungen stoppen',()=>mapping(page,'cancel',payload));
    download(controls,'Ordnerprüfung-Seite-'+page,data);
    pages(mapBody,data,50,mapping);
    for(const row of data.rows){
      const box=pane(mapBody,row.folder+' · '+statuses[row.state]);
      help(box,[row.count+' Dateien',row.reason,row.scan?'Lidarr-Auftrag '+row.scan:''].filter(Boolean).join(' · '));
      if(row.local)help(box,'Nur im Dateisystem gefunden. Für Kopien die Musikverzeichnis-Prüfung wählen. Die Originale bleiben unverändert.');
      if(row.beets){
        const status={waiting:'Beets geplant',asking:'Aufruf offen',failed:'Beets-Prüfung fehlgeschlagen',cancelled:'Gestoppt',preview:'Vorschau bereit',corrections:'Korrekturen vorgemerkt'};
        help(box,[status[row.beets.state],row.beets.reason,row.beets.count!=null?row.beets.count+' Vorschläge':''].filter(Boolean).join(' · '));
        if(row.beets.count){
          const suggestions=div(box);
          button(box,'Änderungen anzeigen',async()=>{
            const result=await ask('mapper.suggestions',{group:row.group,revision:data.revision});
            suggestions.replaceChildren();
            for(const item of result.items)changes(suggestions,item,item.proposal,row.beets.state==='corrections');
          });
        }
      }
      if(!row.scan)button(box,'Diesen Ordner in Lidarr neu einlesen',()=>{
        if(confirm('Nur diesen Musikordner an Lidarr zur erneuten Prüfung übergeben?'))
          return mapping(page,'rescan',{...payload,folder:row.folder});
      });
    }
  }
  button(mapActions,'Stand laden',()=>mapping());
  button(mapActions,'Vorschau erstellen',()=>mapping(1,'scan',{disk:disk.checked,refresh:refresh.checked}));
  const rescanBody=div(mapper);
  async function rescans(route='rescans',params={}){
    const report=await ask('mapper.'+route,params);
    rescanBody.replaceChildren();
    const states={waiting:'Vorgemerkt',sending:'Übergabe unbestätigt',sent:'Übermittelt',unknown:'Antwort fehlt',
      completed:'Abgeschlossen',cancelled:'Abgebrochen',changed:'Datei oder Ordner geändert',failed:'Fehlgeschlagen'};
    if(!report.rows.length)help(rescanBody,'Keine Nachprüfungen im aktuellen Musikprofil.');
    for(const row of report.rows) {
      const box=pane(rescanBody,row.folder+' · '+states[row.state]);
      help(box,[date(row.at),row.count+' bestätigte Importe',row.command?'Lidarr-Auftrag '+row.command:'',
        row.state==='waiting'?'Frühestens '+date(row.after):''].filter(Boolean).join(' · '));
      const key={folder:row.folder,revision:row.revision};
      if(row.state==='sent')button(box,'Auftrag prüfen',()=>rescans('scan_status',key));
      if(row.state==='waiting')button(box,'Nachprüfung abbrechen',()=>{
        if(confirm('Die Nachprüfung des Zielordners abbrechen? Die Importe bleiben erhalten.'))return rescans('scan_cancel',{...key,confirm:true});
      });
    }
  }
  button(mapActions,'Nachprüfungen nach dem Import',()=>rescans());

  const compare=pane(host,'Diskografie vergleichen und Beets-Tags vorschlagen');
  help(compare,'Für eine geprüfte Kopie eine Lidarr-Künstlernummer eingeben oder das Feld für die KI-Erkennung leer lassen. Bei Importfehlern ist sie bereits hinterlegt. Eine neue Zuordnung benötigt die Prüfung durch Lidarr.');
  const sources=div(compare);
  button(compare,'Arbeitskopien und Importfehler laden',()=>showSources(1));
  async function showSources(page,job){
    const data=await ask('sources',{page,job});
    sources.replaceChildren();
    if(data.total>4)pages(sources,data,4,showSources);
    const items=[...data.entries,...data.jobs.flatMap(job=>job.files.map((name,index)=>({job:job.id,index,artist:job.artist,name:job.title+' · '+name})))];
    if(!items.length){help(sources,'Noch keine passenden Arbeitskopien oder Importfehler.');return;}
    const input=div(sources,'schedule-fields');
    const source=select(input,'Eingang',items.map(r=>(r.job?'Importfehler · ':'Kopie · ')+r.name));
    const artist=field(input,'Künstlernummer','','number');
    const ai=field(input,'KI-Einschätzung anfordern',false,'checkbox');
    const controls=actions(sources), results=div(sources);
    const lookup=pane(sources,'Künstlernummer suchen');
    const query=field(lookup,'Name oder Veröffentlichungsbezeichnung','','search'),artists=actions(lookup);
    button(lookup,'In Lidarr suchen',async()=>{
      const {artists:rows}=await ask('artists',{term:query.value});
      artists.replaceChildren();
      if(!rows.length)help(artists,'Keine Treffer.');
      for(const row of rows) {
        const label=row.name+' · '+row.id;
        if(row.protected)help(artists,label+' · geschützt');
        else button(artists,label,()=>{artist.value=row.id;results.replaceChildren();lookup.open=false;});
      }
    });
    button(controls,'Mit Diskografie vergleichen',async()=>{
      const ref=items[Number(source.value)];
      const target=Number(artist.value);
      results.replaceChildren();
      const report=await ask('resolve',{artist:target,job:ref.job,id:ref.id,index:ref.index,ai:ai.checked});
      help(results,report.title+' · '+report.choices.length+' Vergleichstitel');
      if(!target&&report.artist_id)help(results,'Vorgeschlagene Künstlernummer in Lidarr · '+report.artist_id);
      for(const warning of report.warnings||[])help(results,warning);
      if(report.quality)help(results,report.quality);
      if(report.folder_match)help(results,'Nur anhand von Ordner und Laufzeit vorgeschlagen. Vor der Freigabe den Titel prüfen. Keine KI-Anfrage.');
      else if(report.filename)help(results,'Titel nur aus dem Dateinamen abgeleitet. Vor der Übernahme die Metadaten prüfen.');
      if(report.ai)assessment(results,report.ai);
      for(const c of report.choices) {
        const panel=choice(results,c);
        if(c.existing||c.conflict||ref.job)continue;
        const body={id:ref.id,artist:target||report.artist_id,album:c.album_id,track:Number(c.id)};
        if(!ref.parent)button(panel,'Metadaten vergleichen',async()=>{
          const params={...body,ids:[body.id]};
          changes(panel,await call('batch_preview',params),params);
        });
        if(ref.local||ref.source==='library'&&!ref.parent)continue;
        button(panel,'Import prüfen',async()=>{
          const plan=await call('metadata_preview',body);
          help(panel,[plan.artist,plan.album,plan.actions[0].tags.title,plan.reimport?.directory].filter(Boolean).join(' · '));
          const rescan=plan.reimport&&field(panel,'Nach dem bestätigten Import den Zielordner in Lidarr neu einlesen',false,'checkbox');
          button(panel,'Import freigeben',async()=>{
            if(!confirm('Diese Arbeitskopie in die bestätigte Lücke importieren und das Original behalten?'))return;
            await call('metadata_submit',{...body,revision:plan.revision,reimport:!!plan.reimport,rescan:!!rescan?.checked});
            help(panel,'Im Importverlauf vorgemerkt.');
          });
        });
      }
    });
    const stage=button(controls,'Einzeldatei zur Korrektur vormerken',async()=>{
      const {job,index}=items[Number(source.value)];
      if(!confirm('Diese Datei aus dem abgeschlossenen Download zur Prüfung auf die NVMe kopieren?'))return;
      const res=await ask('stage',{job,index,confirm:true});
      help(results,res.added?'Vorgemerkt. Nach der Prüfung die Arbeitskopien neu laden.':'Bereits erfasst.');
    });
    const beet=button(controls,'Beets-Vorschau',async()=>{
      const row=items[Number(source.value)];
      const approval=permissions();
      if(!approval)return;
      const res=await ask('mapper.preview',{id:row.id,...approval});
      results.replaceChildren();
      help(results,res.count+' geprüfte Titel · '+res.items.length+' Änderungen vorgeschlagen.');
      for(const suggestion of res.items)changes(results,suggestion,suggestion.proposal);
    });
    source.onchange=()=>{
      const item=items[Number(source.value)];
      artist.disabled=!!item.job; artist.value=item.artist||'';
      lookup.hidden=!!item.job;stage.hidden=!item.job;beet.hidden=!!(item.job||item.parent);results.replaceChildren();
    };
    source.onchange();
  }
  if(workflow?.job){
    compare.open=true;
    await showSources(1,workflow.job);
    compare.scrollIntoView?.({block:'start'});
  }
};
