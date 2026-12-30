/* One native control surface. Reads only upon explicit refresh. */
window.BAimports25 = function(host, ui) {
  'use strict';
  const {ask,el,div,help,date,split,pane,button,field,select,pages,download}=ui;
  const care=(route,p={})=>ask('care.'+route,p);
  const label={
    interval:'Intervall (Sekunden, 0 aus, mindestens 300)',dry:'Zeitplan nur simulieren',scope:'Umfang',workers:'Parallele Ordnerprüfungen',limit:'Aktionen pro Lauf',pause:'Pause je Aktion (s)',
    watch:'Beobachtete Downloadordner',handoff:'Übergabeordner',blackhole:'Blackhole',failed:'Fehlerordner',trash:'Exklusiver Papierkorb',
    retention:'Aufbewahrung (Tage)',prune:'Abgelaufene Einträge im produktiven Zeitplan endgültig löschen',
    purge_filtered:'Neu gefilterte Ordner nach erneuter Prüfung sofort endgültig löschen. Die Aufbewahrungsfrist entfällt für diese Ordner.',
    agent_remove:'Importarr darf eine geklärte Fehlveröffentlichung zur Sperre und Listenentfernung vorschlagen. Ausführung nur nach Einzelbestätigung.',
    move_released:'Auch vollständige Torrent-Originale verschieben, sobald sämtliche Clients den Auftrag freigegeben haben',
    rename_tracks:'Dateinamen aus eindeutigen Tags bilden (01-02 - Titel, nur freie Eingangsordner)',
    beets_write:'Bestätigte Albumtags mit Beets auf MP3- und FLAC-Arbeitskopien schreiben',
    rename:'Punkte und Leerzeichen am Ordnerende entfernen',junk:'Begleitdateien (z. B. *.sfv, *.url)',empty:'Leere Ordner entfernen',depth:'Suchtiefe',age:'Mindestalter (s)',leftover:'Pause vor Blackhole (s)',
    filtered:'Gefilterte Ordner',settle:'Vorsprung für Soularr (s)',soularr:'Soularr-Adresse',soul_remote:'Soularr entfernt',soul_local:'Soularr lokal',soul_clear:'Erledigte Soularr-Fehler bereinigen',tidy:'Verwaiste slskd-Transfers entfernen',
    retry_nzb:'Fehlgeschlagene NZBs einmal wiederholen',delete_nzb:'Abgelaufene NZBGet-Fehler löschen',nzb_age:'Wartezeit vor Löschung (s)',
    dashboard:'Dashboard-Basisadresse',block_policy:'Defekte und niedrige Treffer',held_policy:'Zurückgestellte Einträge',filtered_policy:'Gefilterte Einträge',when:'Weitere Importfehler',
    low_score:'Album-Trefferschwelle (%, 0 aus)',skip_source:'Schutz ab Herkunft (0 aus, 1 RSS, 2 Suche, 3 Nutzer, 4 interaktiv)',indexers:'Indexer (leer für alle)',
    remove_client:'Bei Entfernen auch Client und Daten löschen',seed:'Torrents weiter verteilen',replace:'Ersatz für belegte Defekte suchen',missing_folder:'Fehlende Downloadordner zweifach prüfen und Einträge entfernen',missing_age:'Wartezeit vor zweiter Prüfung (s)',
    convert_extra:'Weitere Audioformate prüfen und unverändert übernehmen',log:'Protokollstufe',notify_all:'Jeden Ausgang melden',move_verified:'Belegte Usenet-Originale in den Papierkorb verschieben',
    names_ai:'Dateiname und relativen Pfad für KI freigeben',full_list:'Alle Kandidaten in Gruppen prüfen',exhausted:'Nach ausgeschöpften Versuchen KI fragen',
    journal:'Zusätzliche Entscheidungsdatenbank in decisions25 (z. B. musik.sqlite)',
    stage:'Übergabe',queue:'Warteschlange',both:'Beides',folders:'Ordner',clients:'Downloadprogramme',hold:'Behalten',remove:'Entfernen',block:'Nur in Books & Audio sperren, Warteschlange und Client behalten',
    off:'Aus',always:'Alle Fehler',missing:'Fehlende Titel',metadata:'Fehlende Metadaten',move_after:'Original nach Import verschieben',
    write:'Tags in Bibliothek übernehmen (mit Sicherung)',mark:'Erfolgreiche Ordner mit .beets_done markieren',rescan:'Bibliothek anschließend neu einlesen',
    cover:'Lokales Cover einbetten',genres:'Genre über Last.fm',featuring:'Gastkünstler in den Titel',lyrics:'Liedtext über LRCLIB',synced:'Synchronisierte Texte',genius:'Zusätzlich Genius',tekstowo:'Zusätzlich Tekstowo',as_is:'Unklare Ergebnisse unverändert übernehmen'
  };
  const names={failed:'In Fehlerordner',filtered:'In Papierkorb',junk:'Begleitdatei entfernen',empty:'Leerordner entfernen',rename:'Ordner umbenennen',queue:'Listenaktion',blackhole:'Blackhole-Übergabe'};
  const human=x=>names[x]||label[x]||x;
  const panel=pane(host,'Downloadpflege, Papierkorb und Importläufe'), body=div(panel);
  const mapper=pane(host,'Bibliotheksabgleich und Beets-Stapellauf'), view=div(mapper);
  const reports=pane(host,'Importberichte und Abschlussnachweise'), reportBox=div(reports);
  const all=pane(host,'Gesamtlauf für Musikimporte'), include=field(all,'Beets-Bestandsprüfung ohne Rückschreiben einplanen',false,'checkbox'), planBox=div(all);
  help(all,'Prüft Downloadprogramme, Warteschlange, freie Ordner, freigegebene Eingänge und Wiedervorlagen. Vorgemerkt werden nur die für die Automatik erlaubten Pflegeaktionen. Bei einzelnen Importen gelten die jeweiligen Eingangseinstellungen.');
  include.onchange=()=>planBox.replaceChildren();
  button(all,'Gesamtlauf simulieren',async()=>{
    planBox.replaceChildren();
    const data=await care('pipeline.preview',{mapper:include.checked});
    help(planBox,[data.findings+' Pflegehinweise',data.planned+' Aktionen',data.rechecks+' Wiedervorlagen',data.tasks+' Prüfkopien',data.mapper+' Beets-Alben'].join(' · '));
    for(const input of data.inputs)help(planBox,input.name+' · '+input.added+' neue von '+input.total);
    for(const row of data.changes)help(planBox,[row.purge_filtered?'Endgültig löschen':human(row.action),row.path||row.title,row.client_delete?'Clientdaten löschen':'',row.mode].filter(Boolean).join(' · '));
    button(planBox,'Geprüften Gesamtlauf vormerken',async()=>{
      if(!confirm('Gezeigte Aktionen und aktive Eingangsregeln einschließlich ihrer Löschrechte anwenden?'))return;
      if(data.mapper_enabled&&!confirm('Beets darf die zu prüfenden Metadaten an MusicBrainz übermitteln?'))return;
      await care('pipeline.start',{token:data.token,confirm:true,external:data.mapper_enabled});
      planBox.replaceChildren();
      help(planBox,'Vorgemerkt. Den Fortschritt in den jeweiligen Laufberichten prüfen.');
    });
  });
  button(reports,'Berichte und Prüfungen laden',async()=>{
    const data=await care('results');
    reportBox.replaceChildren();
    help(reportBox,data.total+' Einträge aus dem aktuellen Musikprofil (bis zu 200)');
    if(!data.total)return;
    download(reportBox,'importberichte',data);
    for (const [label,count] of Object.entries(data.counts))help(reportBox,label+' · '+count);
    for(const row of data.rows){
      const box=pane(reportBox,[date(row.at),row.kind,row.title,row.outcome].filter(Boolean).join(' · '));
      help(box,[row.ref,row.dry?'Nur Prüfung':'',row.classification,row.count==null?'':row.count+' Dateien',row.selection].filter(Boolean).join(' · '));
      if(row.tools.length)help(box,'Schritte · '+row.tools.join(' → '));
      if(row.proof)help(box,'Auftragsstand · '+row.proof+' · '+date(row.updated));
    }
  });
  const assign=pane(host,'Künstler, Album und Ausgabe neu zuordnen'), modes=div(assign);
  button(assign,'Geprüfte Arbeitskopien laden',async()=>{
    const {items}=await care('assign.sources');
    modes.replaceChildren();
    if(!items.length){help(modes,'Keine unbearbeiteten MP3- oder FLAC-Kopien verfügbar.');return;}
    const src=select(modes,'Arbeitskopie',items.map(i=>[i.artist,i.album,i.title,i.name].filter(Boolean).join(' · ')));
    const actor=field(modes,'Künstlername',items[0].artist||'');
    const section=div(modes);
    src.onchange=()=>{section.replaceChildren();actor.value=items[Number(src.value)].artist||'';};
    actor.oninput=()=>section.replaceChildren();
    button(modes,'Passende Künstler suchen',async()=>{
      const id=items[Number(src.value)].id;
      const {artists}=await ask('artists',{term:actor.value});
      section.replaceChildren();
      const available=artists.filter(a=>!a.protected);
      if(!available.length){help(section,'Keine passenden freigegebenen Künstler.');return;}
      const person=select(section,'Künstler',available.map(a=>a.name+' · ID '+a.id)), albums=div(section);
      person.onchange=()=>albums.replaceChildren();
      button(section,'Alben und Ausgaben laden',async()=>{
        albums.replaceChildren();
        const artist=available[Number(person.value)].id;
        const list=(await care('assign.albums',{artist})).albums;
        if(!list.length){help(albums,'Keine passende Ausgabe gefunden.');return;}
        const album=select(albums,'Album',list.map(r=>[r.title,r.year,'Album '+r.id,r.edition?'Ausgabe '+r.edition:''].filter(Boolean).join(' · ')));
        const tracks=div(albums);
        album.onchange=()=>tracks.replaceChildren();
        button(albums,'Freie Positionen prüfen',async()=>{
          tracks.replaceChildren();
          const ref={id,artist,album:list[Number(album.value)].id};
          const found=await care('assign.tracks',ref);
          help(tracks,found.source_name+' → '+found.artist+' · '+found.album+' · Ausgabe '+found.edition+' · '+found.mbid);
          for(const row of found.tracks.filter(t=>t.reasons.length))help(tracks,[row.disc,row.number,row.title,row.reasons.join(', ')].join(' · '));
          const eligible=found.tracks.filter(t=>!t.reasons.length);
          if(!eligible.length){help(tracks,'Keine freie passende Titelposition.');return;}
          const track=select(tracks,'Titel',eligible.map(r=>[r.disc,r.number,r.title,r.same?'gleiche Aufnahme':'',r.delta+' ms'].filter(Boolean).join(' · '))), preview=div(tracks);
          track.onchange=()=>preview.replaceChildren();
          button(tracks,'Änderungen anzeigen',async()=>{
            preview.replaceChildren();
            const data=await care('assign.preview',{...ref,track:eligible[Number(track.value)].id,edition:found.edition,mbid:found.mbid});
            help(preview,data.name+' → '+data.title+' · '+data.recording);
            for(const [key,value] of Object.entries(data.after))help(preview,key+' · '+(data.before[key]||'–')+' → '+value);
            if(data.switch)help(preview,'Dieselbe Aufnahme wird einer anderen Ausgabe zugeordnet. Die ursprüngliche Fassung bleibt erhalten.');
            button(preview,'Korrektur und Import vormerken',async()=>{
              if(!confirm('Geprüfte Arbeitskopie verwenden und den Titel an Lidarr übergeben?'))return;
              if(data.switch&&!confirm('Andere Ausgaben- und Titel-ID für diese Aufnahme auf der Kopie übernehmen?'))return;
              await care('assign.apply',{ticket:data.ticket,confirm:true,change:data.switch});
              preview.replaceChildren();help(preview,'Vorgemerkt. Den Importbeleg im Verlauf prüfen.');
            });
          });
        });
      });
    });
  });
  const assignLog=div(assign);
  button(assign,'Verlauf der Neuzuordnungen',async()=>{
    const data=await care('assign.report');
    assignLog.replaceChildren();
    download(assignLog,'titelzuordnungen',data);
    for (const row of data.rows)help(assignLog,[date(row.at),row.item.name,row.item.album,row.status,row.reason].filter(Boolean).join(' · '));
  });
  const diagnoses=pane(host,'Offene Zuordnungen und konkurrierende Downloads');
  const q=field(diagnoses,'Titel oder Statusmeldung',''), only=field(diagnoses,'Nur fehlende Künstler oder Alben',false,'checkbox'), results=div(diagnoses);
  async function diagnose(page=1) {
    const data=await care('review.rows',{page,query:q.value.trim(),unknown:only.checked});
    results.replaceChildren();
    help(results,data.total+' Einträge aus der aktuellen Lidarr-Warteschlange');
    pages(results,data,20,diagnose);
    for (const row of data.rows){
      const card=pane(results,row.title+' · '+(row.state||'Status prüfen'));
      help(card,[row.client,row.quality,row.artist?'Künstler '+row.artist:'Künstler fehlt',row.album?'Album '+row.album:'Album fehlt'].filter(Boolean).join(' · '));
      for (const message of row.issues)help(card,message);
      if(row.comparison)help(card,'Qualitätsvergleich · '+row.comparison.map(c=>'Nr. '+c.queue_id+' '+(c.quality||'Unbekannt')+' ('+c.rank+')').join(' · '));
      const ref={id:row.id,proof:row.proof};
      const query=field(card,'Anderer Künstlername (optional)',''), suggestions=div(card);
      button(card,'Künstler aus Veröffentlichung ermitteln',async()=>{
        const found=await care('review.suggest',{...ref,query:query.value.trim()});
        suggestions.replaceChildren();
        if(found.recognition)help(suggestions,found.recognition);
        help(suggestions,found.count+' mögliche Künstler');
        for(const candidate of found.artists)help(suggestions,candidate.name+' · ID '+candidate.id+(candidate.protected?' · geschützt':''));
      });
      if(row.can_stage)button(card,'Dateien vor der Zuordnung prüfen',async()=>{
        const data=await care('review.files',ref);
        const files=div(card);
        for(const item of data.items)button(files,'Prüfkopie für '+item.path,async()=>{
          if(!confirm('Diese Datei auf der NVMe prüfen? Der ursprüngliche Download bleibt erhalten.'))return;
          const result=await care('review.stage',{...ref,key:item.key,confirm:true});
          help(files,result.added?'Vorgemerkt. Nach der Prüfung die Kopie für die Zuordnung auswählen.':'Bereits erfasst.');
        });
      });
    }
  }
  button(diagnoses,'Zuordnungen laden',()=>diagnose());
  const rootsPane=pane(host,'Weitere schreibgeschützte Tag-Quellen'), rootsBox=div(rootsPane);
  button(rootsPane,'Eingebundene Quellen laden',async()=>{
    rootsBox.replaceChildren();
    const {roots}=await care('review.roots');
    if(!roots.length){help(rootsBox,'Je Quelle in Compose einen eigenen schreibgeschützten Ordner unter /music-tag-roots/NAME einbinden.');return;}
    const src=select(rootsBox,'Quelle',roots), file=field(rootsBox,'Relativer Dateipfad','');
    button(rootsBox,'Datei prüfen und Kopie vormerken',async()=>{
      const ref={alias:roots[Number(src.value)],name:file.value.trim()};
      const {size,proof}=await care('review.read',ref);
      if(!confirm('Datei mit '+pretty(size)+' für die Tagprüfung auf die NVMe kopieren?'))return;
      const result=await care('review.read',{...ref,proof,confirm:true});
      help(rootsBox,result.added?'Prüfkopie vorgemerkt.':'Bereits erfasst.');
    });
  });
  const pretty=n=>Number(n||0).toLocaleString('de-DE')+' Byte';
  function activity(box,run,total,done,refresh) {
    const bar=el(box,'progress'); bar.max=total||1; bar.value=done;
    help(box,done+' von '+total+' · Start '+date(run.started)+(run.finished?' · Ende '+date(run.finished):''));
    if(!run.finished) setTimeout(()=>{if(bar.isConnected&&panel.isConnected&&(box===view?mapper:panel).open)refresh().catch(e=>help(box,e.message));},10000);
  }
  function preview(box,plan,limit) {
    box.replaceChildren();
    const selected=new Set();
    help(box,plan.rows.length+' Ergebnisse bis '+date(plan.until)+' · '+pretty(plan.rows.reduce((s,r)=>s+(r.bytes||0),0)));
    if(!plan.approved)help(box,'Nur Vorschau. Testimport, Automatik und alle zuständigen Clients müssen bestätigt sein.');
    download(box,'pflege-vorschau',plan.rows);
    const list=div(box);
    function show(page) {
      list.replaceChildren();
      pages(list,{page,total:plan.rows.length},40,show);
      plan.rows.slice((page-1)*40,page*40).forEach(row=>{
        const item=div(list,'card');
        const text=[row.purge_filtered?'ACHTUNG · Endgültig löschen':human(row.action),row.title,row.client_delete?'ACHTUNG · Clientdaten löschen':'',row.mode?label[row.mode]:''].filter(Boolean).join(' · ');
        if(row.action==='hold'||!plan.approved)el(item,'strong',text);
        else {
          const choose=field(item,text,selected.has(row.key),'checkbox');
          choose.onchange=()=>choose.checked?selected.add(row.key):selected.delete(row.key);
        }
        help(item,[row.reason,row.path,row.target&&'→ '+row.target,pretty(row.bytes)].filter(Boolean).join(' · '));
        for(const c of row.changes||[])help(item,c.old+' → '+c.new);
        if(row.job&&['hold','queue'].includes(row.action))button(item,'In der Warteschlange behalten',async()=>{
          await care('keep',{keys:[row.key],token:plan.token,confirm:true});await load();
        });
      });
    }
    show(1);
    if(plan.approved)button(box,'Auswahl vormerken',async()=>{
      if(!selected.size||selected.size>limit)throw Error('Bitte 1 bis '+limit+' Aktionen auswählen.');
      if(!confirm(selected.size+' ausgewählte Aktionen mit den angezeigten Lösch- und Sperrregeln ausführen?'))return;
      await care('apply',{keys:[...selected],token:plan.token,confirm:true}); await load();
    });
    button(box,'Vorschau verwerfen',async()=>{await care('reset',{confirm:true,token:plan.token});await load();});
  }
  async function load() {
    const status=await care('status'), cfg=status.config;
    body.replaceChildren();
    const {running:run,revision}=status;
    if(status.journal_error)help(body,'Zusatzdatenbank konnte nicht aktualisiert werden. Das Hauptjournal ist erhalten. Pfad und Rechte prüfen und das Profil erneut speichern.');
    const c=status.counts;
    help(body,'Eingang '+status.inbox+' · Nächster Lauf '+date(status.next)+' · '+(Object.entries(c).map(([k,v])=>k+' '+v).join(' · ')||'Kein Warteschlangenbericht'));
    const appearance=document.getElementById?.('theme24');
    if(appearance)button(body,'Farbschema umschalten',()=>{appearance.value=appearance.value==='dark'?'light':'dark';appearance.onchange();});
    if(run.started) {
      activity(body,run,run.total,run.rows.length,load);
      download(body,'pflege-lauf',run);
      button(body,'Weitere Aktionen stoppen',async()=>{await care('stop',{started:run.started});await load();});
      return;
    }
    const reader={},profiles={},links={};
    function control(parent,name) {
      const current=cfg[name], options=status.choices[name];
      if(options) {
        const input=select(parent,label[name],options.map(o=>o==='both'&&name!=='scope'?'Entfernen und sperren':name==='scope'&&o==='both'?'Alle Bereiche':name==='filtered'?human(o):label[o]||o));
        input.value=String(options.indexOf(current));
        reader[name]=()=>options[Number(input.value)];return;
      }
      const kind=typeof current==='boolean'?'checkbox':typeof current==='number'?'number':'text';
      const input=field(parent,label[name],Array.isArray(current)?current.join(', '):current,kind);
      if(status.limits[name])[input.min,input.max]=status.limits[name];
      reader[name]=()=>kind==='checkbox'?input.checked:kind==='number'?Number(input.value):Array.isArray(current)?split(input.value):input.value.trim();
    }
    const schedules=pane(body,'Zeitplan und Zuständigkeit');
    Object.entries({
      'Lauf und Berichte':'interval dry scope workers limit pause log notify_all',
      'Downloadordner und Filter':'watch handoff blackhole failed filtered age leftover rename rename_tracks junk empty depth convert_extra beets_write',
      'Aufbewahrung':'trash retention prune move_verified move_released purge_filtered agent_remove',
      'Downloadprogramme':'settle soularr soul_local soul_remote soul_clear tidy retry_nzb delete_nzb nzb_age dashboard',
      'Warteschlange':'block_policy held_policy filtered_policy when low_score skip_source indexers remove_client seed replace missing_folder missing_age',
      'KI für Importaufträge':'names_ai full_list exhausted journal'
    }).forEach(([title,names])=>{
      const section=pane(schedules,title);
      if(title==='Warteschlange')help(section,'Lokale Sperren gelten in Books & Audio für die aktuelle Lidarr-Adresse. Der Eintrag bleibt in Lidarr und im Client erhalten. Diese Aktion startet keine Ersatzsuche. Unter „Importfreigaben und Bereinigung in Arr“ kannst du einzelne Einträge entsperren.');
      names.split(' ').forEach(name=>control(section,name));
    });
    help(schedules,'Pfade relativ zur Sicht von Lidarr als vollständige Unterpfade angeben. Listen mit Kommas trennen. Zeitplan und Vorschau verwenden gespeicherte Regeln.');
    help(schedules,'Beets verwendet die von Lidarr bestätigte Ausgabe lokal. Beim Import ergänzt es nur fehlende Tags, wenn das Musikprofil dies zulässt. Ausdrücklich freigegebene Albumkorrekturen dürfen bestehende Tags auf einer neuen Kopie ersetzen. Bei abweichendem Toninhalt oder unklaren Kennungen stoppt die Übergabe.');
    const apps=pane(schedules,'Verbindungen und externe Pfade');
    for(const obj of [...status.profiles,{name:'Lidarr',link:status.lidarr},{name:'Beets'},{name:'Soularr'}]) {
      const row=pane(apps,obj.name);
      if(obj.link){const a=el(row,'a','Öffnen');a.href=obj.link;a.rel='noreferrer noopener';a.target='_blank';}
      if(obj.kind){
        help(row,obj.kind+' · '+obj.remote+' · geprüft '+date(obj.checked));
        const values=cfg.clients[obj.name]||{};
        const enabled=field(row,'Aktiv',values.enabled,'checkbox'),folder=field(row,'Lokaler Pfad',values.folder),post=field(row,'Kategorie nach Import',values.post);
        profiles[obj.name]=()=>folder.value.trim()||enabled.checked?{enabled:enabled.checked,folder:folder.value.trim(),post:post.value.trim()}:null;
      }
      links[obj.name]=field(row,'Eigener Link',cfg.links[obj.name]);
    }
    const allow=pane(schedules,'Für den produktiven Zeitplan freigegebene Aktionen');
    const auto=status.actions.map(key=>[key,field(allow,human(key),cfg.auto.includes(key),'checkbox')]);
    async function save(config) {
      const production=config.interval&&!config.dry||config.prune||config.move_verified;
      if(!confirm(production?'Produktive Regeln einschließlich ausgewählter Löschungen und Aufbewahrung freigeben?':'Pflegeprofil speichern?'))return;
      const rights=[config.purge_filtered?'gefilterte Ordner sofort endgültig löschen':'',config.move_released?'freigegebene Torrent-Originale verschieben':'',config.agent_remove?'KI-Sperrvorschläge mit Einzelbestätigung zulassen':''].filter(Boolean);
      if(rights.length&&!confirm('Gesondert freigeben für das aktuelle Profil · '+rights.join(' · ')+'?'))return;
      await care('save',{revision,config,confirm:true,auto_confirm:!!production,extra_confirm:!!rights.length}); await load();
    }
    button(schedules,'Pflegeprofil speichern',async()=>{
      const config=Object.fromEntries(Object.entries(reader).map(([k,read])=>[k,read()]));
      config.links=Object.fromEntries(Object.entries(links).map(([k,v])=>[k,v.value.trim()]).filter(p=>p[1]));
      config.clients=Object.fromEntries(Object.entries(profiles).map(([k,read])=>[k,read()]).filter(p=>p[1]));
      config.auto=auto.filter(p=>p[1].checked).map(p=>p[0]);
      await save(config);
    });
    const restore=pane(body,'Gesicherte Einstellungen');
    const names=pane(body,'Umbenannte Alben');
    button(names,'Namensverlauf laden',async()=>{
      const report=await care('names');
      download(names,'dateinamen',report);
      for(const row of report.rows){
        const area=pane(names,row.folder+' · '+row.processed+' von '+row.changes.length);
        for(const c of row.changes)help(area,c.old+' → '+c.new);
      }
    });
    download(restore,'pflege-regeln',cfg);
    for(const backup of status.backups){
      const section=pane(restore,date(backup.at));
      el(section,'pre',JSON.stringify(backup.config,null,2));
      button(section,'Regeln wiederherstellen',()=>save(backup.config));
    }
    const legacy=pane(body,'Bisherige Konfiguration');
    button(legacy,'Konfiguration aus /scripts prüfen',async()=>{
      const info=await care('legacy.inspect');
      el(legacy,'pre',JSON.stringify(info,null,2));
      button(legacy,'Einstellungen als Trockenlauf übernehmen',async()=>{
        if(!confirm('Geprüfte Regeln übernehmen und automatische Änderungen deaktivieren?'))return;
        await care('legacy.apply',{revision,proof:info.proof,confirm:true}); await load();
      });
    });
    const holds=pane(body,'Zurückgestellte Originalordner');
    const heldFile=field(holds,'held_items.json','','file');
    heldFile.accept='.json';
    const checked=div(holds);
    async function showHeld() {
      const state=await care('held.status');
      checked.replaceChildren();
      help(checked,state.items.length+' bestätigte Ordner');
      const boxes=[];
      for(const group of state.groups)help(checked,group.label+' · '+group.count+' · '+pretty(group.bytes));
      for(const row of state.items){
        const selected=field(checked,[row.path,row.reason,pretty(row.bytes)].join(' · '),false,'checkbox');
        boxes.push([row.path,selected]);
      }
      for(const [op,title] of [['release','Auswahl erneut prüfen lassen'],['trash','Auswahl in den Papierkorb verschieben']]){
        button(checked,title,async()=>{
          const paths=boxes.filter(pair=>pair[1].checked).map(pair=>pair[0]);
          if(!paths.length||paths.length>50)throw Error('1 bis 50 Ordner auswählen.');
          if(!confirm(title+'? '+paths.length+' Ordner'))return;
          await care('held.'+op,{paths,proof:state.proof,confirm:true});await load();
        });
      }
    }
    button(holds,'Bestand anzeigen',showHeld);
    button(holds,'Altdatei prüfen',async()=>{
      const file=heldFile.files?.[0];
      if(!file||file.size>5242880)throw Error('Eine JSON-Datei bis 5 MiB auswählen.');
      const {items}=JSON.parse(await file.text());
      const filtered={};
      for(const [path,v] of Object.entries(items||{})){
        if(!path.startsWith('/'))continue;
        const {folder,first_held,last_checked,reason,retries,signature}=v;
        filtered[path]={folder,first_held,last_checked,reason:String(reason||'').slice(0,180),retries,signature};
      }
      const preview=await care('held.inspect',{items:filtered});
      checked.replaceChildren();
      help(checked,preview.items.length+' passende Ordner · '+preview.skipped+' übersprungen');
      for(const v of preview.items)help(checked,v.path+' · '+pretty(v.bytes));
      if(preview.items.length)button(checked,'Bestätigte Altordner zurückstellen',async()=>{
        await care('held.inspect',{items:filtered,proof:preview.proof,confirm:true});await showHeld();
      });
    });
    const target=field(body,'Nur diesen Titel oder Pfad prüfen (optional)');
    const results=div(body);
    button(body,'Vorschau erstellen',async()=>preview(results,await care('preview',{target:target.value.trim()}),cfg.limit));
    button(body,'Entscheidungen zum Behalten zurücksetzen',async()=>{
      if(confirm('Bei der nächsten Prüfung auch bisher geschützte Warteschlangenaufträge neu betrachten?')){
        await care('clear_keep',{confirm:true,revision});await load();
      }
    });
    const trash=pane(body,'Papierkorb · '+status.trash.length+' · '+pretty(status.trash.reduce((s,v)=>s+v.bytes,0)));
    for(const rec of status.trash){
      const item=pane(trash,rec.original+' · '+date(rec.when));
      help(item,rec.state+' · '+pretty(rec.bytes)+' · Fristende '+date(rec.when+cfg.retention*86400));
      for(const op of ['restore','purge']){
        if(op==='purge'&&Date.now()/1000<rec.when+cfg.retention*86400)continue;
        button(item,op==='restore'?'Zurückholen':'Endgültig löschen',async()=>{
          if(!confirm((op==='restore'?'Wiederherstellen? ':'Unwiderruflich löschen? ')+rec.original))return;
          await care(op,{id:rec.id,revision,confirm:true});await load();
        });
      }
    }
    const history=pane(body,'Laufberichte');
    for(const r of status.history){
      const box=pane(history,date(r.started)+(r.dry?' · Vorschau':'')+' · '+r.rows.length);
      for(const line of r.rows)help(box,[line.title||line.id,human(line.action),line.state,line.reason].filter(Boolean).join(' · '));
      download(box,'pflege-'+r.started,r);
    }
  }
  async function scan() {
    const state=await care('mapper.status');
    view.replaceChildren();
    const {revision}=state;
    const undo=pane(view,'Änderungen an Bibliotheksdateien zurücknehmen');
    button(undo,'Sicherungen laden',async()=>{
      const {items}=await care('mapper.backup_list');
      help(undo,items.length+' Sicherungen im aktuellen Profil');
      for(const row of items){
        const section=pane(undo,row.folder+' · '+row.count+' Dateien');
        if(row.restored)help(section,row.restored==='running'?'Rücknahme unbestätigt':'Zurückgenommen am '+date(row.restored));
        else button(section,'Originaldateien wiederherstellen',async()=>{
          if(!confirm('Geprüfte Originale wiederherstellen und aktuelle Tagänderungen rückgängig machen?'))return;
          await care('mapper.restore',{id:row.id,proof:row.proof,confirm:true});await scan();
        });
      }
    });
    if(state.active){
      activity(view,state,state.total,state.complete,scan);
      button(view,'Stapel anhalten',async()=>{await care('mapper.stop',{revision});await scan();});
    } else {
      const refresh=field(view,'Lidarr-Albenliste erneuern',false,'checkbox');
      const settings=pane(view,'Wirksame Beets-Konfiguration'), text=el(settings,'pre');
      const choices={};
      button(settings,'YAML und Genreliste anzeigen',async()=>{
        const flags=Object.fromEntries(Object.entries(choices).map(([k,v])=>[k,v.checked]));
        const data=await care('mapper.settings',Object.keys(flags).length?{flags}:{});
        text.textContent=data.text+(data.whitelist?.length?'\n# Genre-Auswahl\n'+data.whitelist.map(x=>'# '+x).join('\n'):'');
      });
      if(state.rows?.some(row=>row.state==='running')){
        button(view,'Unterbrechung bestätigen und Album auslassen',async()=>{
          if(!confirm('Sicherung und Album überprüft? Die unterbrochene Änderung wird nicht wiederholt.'))return;
          await care('mapper.interrupt_ack',{revision,confirm:true});await scan();
        });
      }
      button(view,'Ordner prüfen und Stapel vorbereiten',async()=>{await care('mapper.preview',{refresh:refresh.checked});await scan();});
      if(!state.available)return;
      help(view,state.complete+' von '+state.total+' abgeschlossen · '+date(state.at));
      const controls=pane(view,'Optionen und Musikdienste');
      for(const [key,value] of Object.entries(state.flags||state.defaults))choices[key]=field(controls,label[key],value,'checkbox');
      const retry=field(controls,'Fehlgeschlagene Prüfungen ohne Sicherung wiederholen',false,'checkbox');
      const template=el(controls,'textarea'); template.placeholder='Mapper-Vorlage (YAML)';
      button(controls,'Vorlage prüfen und Optionen ausfüllen',async()=>{
        const result=await care('mapper.template',{text:template.value});
        for(const [key,val] of Object.entries(result.flags))choices[key].checked=val;
        el(controls,'pre',result.template);help(controls,'Weitere Werte über die Mapper-Regeln speichern.');
      });
      button(view,'Offene Ordner abarbeiten',async()=>{
        const flags=Object.fromEntries(Object.entries(choices).map(([k,v])=>[k,v.checked]));
        if(!confirm('Albumdaten an MusicBrainz und ausgewählte Metadatendienste senden?'))return;
        const write=flags.write||flags.mark;
        if(write&&!confirm('Markierungen oder bestätigte Tags direkt in der Musikbibliothek schreiben?'))return;
        await care('mapper.resume',{revision,flags,retry:retry.checked,refresh:refresh.checked,external:true,confirm:true,write_confirm:write});await scan();
      });
    }
    for(const row of state.rows)help(view,[row.folder,row.state,row.reason,row.backup].filter(Boolean).join(' · '));
    if(state.reason)help(view,state.reason);
    if(!state.active&&state.available)button(view,'Textprotokolle auf der NVMe ablegen',async()=>{
      if(!confirm('Lauf- und Beets-Protokolle mit Ordnernamen im privaten Arbeitsbereich speichern?'))return;
      const saved=await care('mapper.archive',{revision,confirm:true});
      help(view,saved.folder+' · '+saved.logs.join(', '));
    });
    button(view,'Protokolle anzeigen',async()=>{
      const data=await care('mapper.logs');
      for(const [name,text] of Object.entries(data.files)){
        const box=pane(view,name);
        el(box,'pre',text);
        button(box,'Textdatei herunterladen',()=>{
          const a=document.createElement('a'),url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
          a.download=name;a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
        });
      }
    });
  }
  button(panel,'Pflege öffnen oder aktualisieren',load);
  button(mapper,'Stapel öffnen oder aktualisieren',scan);
};
