/* Each provider is queried only after an explicit selection. */
window.BAmusicDiscovery=async function(root, call){
  'use strict';
  let data=await call('list');
  function add(parent,tag,text='',cls=''){
    const e=document.createElement(tag);e.className=cls;e.textContent=text;parent.append(e);return e;
  }
  const block=(parent,cls='')=>add(parent,'div','',cls);
  const note=(parent,text)=>add(parent,'p',text,'help');
  const bar=parent=>block(parent,'card-actions');
  function button(parent,title,fn,cls='secondary'){
    const b=add(parent,'button',title,cls);b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      try{await fn();}catch(e){add(parent,'p',e.message||'Anfrage fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(parent,label,value='',options){
    const l=add(parent,'label',label), f=add(l,options?'select':'input');
    if(options)for(const [k,v] of Object.entries(options))add(f,'option',v).value=k;
    f.value=value;
    return f;
  }
  function download(content,csv=false){
    const file=URL.createObjectURL(new Blob([content],{type:csv?'text/csv;charset=utf-8':'audio/x-mpegurl;charset=utf-8'}));
    const a=document.createElement('a');a.href=file;a.download=csv?'Bibliothek.csv':'Books-and-Audio.m3u8';a.click();
    setTimeout(()=>URL.revokeObjectURL(file),2000);
  }
  function releaseButton(parent,row){
    if(!row.localId)return;
    const matches=block(parent);
    button(parent,'Anbieter für dieses Album prüfen',async()=>{
      const payload={id:row.id,localId:row.localId};
      const preview=await call('release_preview',payload);
      const title=preview.record.artist+' · '+preview.record.title;
      if(!window.confirm(title+'\nLidarr sendet die Suche an seine aktiven Anbieter, darunter '+preview.indexers.join(', ')+'.\nNoch '+preview.remaining+' Suchen verfügbar. Nur Treffer anzeigen? Es wird kein Download gestartet.'))return;
      matches.replaceChildren();
      const result=await call('releases',{...payload,key:preview.key});
      note(matches,result.rows.length+' Treffer · maximal 50 · ohne Download');
      for(const row of result.rows){
        const size=row.size==null?'':(row.size/1048576).toFixed(1)+' MiB';
        note(matches,[row.title,row.indexer,row.quality,size,row.approved?'Von Lidarr akzeptiert':'Prüfung erforderlich'].filter(Boolean).join(' · '));
      }
    });
  }
  function lookup(parent,record) {
    parent.replaceChildren();
    const fields=block(parent,'schedule-fields');
    const type=field(fields,'In Lidarr suchen',record.kind==='artist'?'artist':'album',{artist:'Künstler',album:'Album'});
    const term=field(fields,'Suchbegriff',[record.artist,record.album||record.title].filter((v,i,a)=>v&&a.indexOf(v)===i).join(' '));
    type.onchange=()=>{term.value=type.value==='artist'?(record.artist||record.title):(record.album||record.title);};
    note(parent,'Der Suchbegriff wird erst beim Abruf an Lidarr gesendet. Neue Einträge bleiben unbeobachtet.');
    const output=block(parent);
    button(parent,'Lidarr-Treffer abrufen',async()=>{
      output.replaceChildren();
      const p={term:term.value,kind:type.value};
      const found=await call('lookup',p);
      if(!found.options.length){note(output,'Kein eindeutiger Katalogtreffer.');return;}
      const profiles=block(output,'schedule-fields');
      const select=(title,rows)=>field(profiles,title,rows[0]?.id,Object.fromEntries(rows.map(r=>[r.id,r.name])));
      const q=select('Qualitätsprofil',found.quality), m=select('Metadatenprofil',found.metadata);
      for(const row of found.options){
        const item=block(output,'review-file');
        add(item,'strong',[row.artist,row.title,row.year].filter(Boolean).join(' · '));
        note(item,row.id);
        if(row.exists){note(item,'Bereits in Lidarr.');if(row.kind==='album')releaseButton(item,row);continue;}
        button(item,'Aufnahme prüfen',async()=>{
          const payload={...p,id:row.id,quality:Number(q.value),metadata:Number(m.value)};
          const preview=await call('preview',payload);
          const artist=preview.body.artist||preview.body;
          const what=preview.kind==='album'?(preview.newArtist?'Neuer Künstler und neues Album':'Neues Album'):'Neuer Künstler';
          const summary=[what,row.artist,row.title,row.year,artist.rootFolderPath,artist.qualityProfileId?'Qualitätsprofil '+artist.qualityProfileId:'',
            artist.metadataProfileId?'Metadatenprofil '+artist.metadataProfileId:'','Unbeobachtet, ohne Suche'].filter(Boolean).join(' · ');
          if(!window.confirm(summary+'\nJetzt in Lidarr aufnehmen?'))return;
          const result=await call('add',{...payload,key:preview.key});
          item.replaceChildren();note(item,'Lidarr hat den Eintrag mit ID '+result.id+' bestätigt.');
          if(row.kind==='album')releaseButton(item,{...row,localId:result.id});
        });
      }
    });
  }
  function results(parent,response,source){
    parent.replaceChildren();
    if(!response.rows.length){note(parent,'Keine passenden Einträge gefunden.');return;}
    const selected=new Set();
    const payload=()=>({ids:[...selected],batch:response.batch});
    for(const row of response.rows){
      const line=block(parent,'issue-row'),label=add(line,'label','','checkbox-label');
      const box=add(label,'input');box.type='checkbox';
      add(label,'span',[row.artist,row.title,row.album].filter((v,i,a)=>v&&a.indexOf(v)===i).join(' · '));
      box.onchange=()=>box.checked?selected.add(row.id):selected.delete(row.id);
      if(data.enabled)button(line,'In Lidarr prüfen',()=>lookup(target,row),'quiet');
      if(data.enabled&&row.kind==='track'&&row.ref&&['spotify','youtube','web','subsonic','slskd'].includes(source)){
        button(line,'Original prüfen',async()=>{
          const args={batch:response.batch,ids:[row.id]};
          if(['spotify','youtube'].includes(source)&&!window.confirm('Die Titel-ID an den eigenen Musik-Webdienst senden und das dort hinterlegte Original prüfen?'))return;
          const check=await call('transfer_preview',args);
          const prompt=[check.title,check.host,check.peer,check.ext.toUpperCase(),(check.size/1048576).toFixed(2)+' MiB'].filter(Boolean).join(' · ');
          if(!window.confirm(prompt+'\nIch bin zur Übertragung dieses Originals berechtigt. Jetzt eine Kopie zur Einzelprüfung anfordern?'))return;
          const receipt=await call('transfer_confirm',{...args,key:check.key,authorized:true});
          note(line,receipt.reason+' · '+receipt.id);
          await showTransfers();
        },'quiet');
      }
    }
    const grid=block(parent,'schedule-fields');
    const prompt=field(grid,'Stimmung, Genre oder Playlist-Name','Meine Auswahl');
    const actions=bar(parent),target=block(parent);
    if(source!=='spotify')for(const [title,playlist] of [['KI-Empfehlung',false],['Playlist beschreiben',true]]){
      if(playlist&&!data.playlist)continue;
      button(actions,title,async()=>{
        const result=await call('ai',{...payload(),playlist,prompt:prompt.value});
        const item=response.rows.find(r=>r.id===result.candidate_id);
        target.replaceChildren();
        if(item)add(target,'strong',item.title);
        note(target,result.reason||'Keine Empfehlung verfügbar.');
      });
    }
    if(!data.playlist){note(target,'Für Playlists die Funktion in den Musikregeln aktivieren.');return;}
    if(data.enabled)button(actions,'Lokale M3U8 erstellen',async()=>{
      const result=await call('m3u',payload());
      target.replaceChildren();
      note(target,result.count+' Titel eindeutig vorhanden · '+result.skipped.length+' ausgelassen');
      if(result.skipped.length)note(target,result.skipped.join(' · '));
      if(result.count)download(result.playlist);
    });
    if(source==='plex')button(actions,'Plex-Playlist prüfen',async()=>{
      const args={...payload(),title:prompt.value};
      const preview=await call('plex_preview',args);
      if(!window.confirm('„'+preview.title+'“ mit '+preview.count+' Titeln in Plex erstellen?'))return;
      await call('plex_create',{...args,key:preview.key});
      target.replaceChildren();note(target,'Plex hat die neue Playlist bestätigt.');
    });
  }
  async function careEditor(){
    let settings=await call('care_list');
    const card=add(root,'details','','panel podcast-settings');
    add(card,'summary','Bibliothekspflege und Speicherprognosen');
    note(card,'Diese Profile lesen ausschließlich Status- und Katalogdaten. Die Analyse verändert keine Warteschlangen, Dateien oder Beobachtungseinstellungen. Die Tagesprognose entsteht aus den hier abgerufenen Speicherwerten.');
    const source=field(card,'Dienst','sonarr',settings.services),body=block(card);
    function edit(){
      body.replaceChildren();
      const service=source.value, cfg=settings.profiles[service];
      const grid=block(body,'schedule-fields');
      const url=field(grid,'Adresse',cfg?.url), key=field(grid,cfg?'Schlüssel hinterlegt · leer lassen zum Behalten':'Schlüssel oder Token');
      key.type='password';key.autocomplete='new-password';
      const scope=settings.scopes[service]?field(grid,settings.scopes[service],cfg?.scope):null;
      const tags=field(grid,'Geschützte Tag-IDs, mit Komma trennen',cfg?.tags?.join(', '));
      const users=field(grid,'Geschützte Nutzer-IDs, mit Komma trennen',cfg?.users?.join(', '));
      const days=field(grid,'Speicherwarnung ab Restlaufzeit in Tagen',cfg?.days||14);
      days.type='number';days.min=1;days.max=365;
      const actions=bar(body), base={service,revision:cfg?.revision};
      const split=f=>f.value.split(',').map(s=>s.trim()).filter(Boolean);
      button(actions,'Leseprofil speichern',async()=>{
        settings=await call('care_save',{...base,url:url.value,key:key.value,scope:scope?.value||'',tags:split(tags),users:split(users),days:Number(days.value)});
        key.value='';edit();
      });
      if(!cfg)return;
      button(actions,'Profil entfernen',async()=>{
        if(window.confirm('Leseprofil, lokale Sicherung und Speicherverlauf von '+settings.services[service]+' entfernen?')){
          settings=await call('care_save',{...base,remove:true});edit();
        }
      },'quiet danger');
      const snap=cfg.snapshot;
      button(actions,snap?'Sicherung aktualisieren':'Leseprofil sichern',async()=>{
        if(snap&&!window.confirm('Bisherige lokale Profilsicherung ersetzen?'))return;
        settings=await call('care_backup',{...base,snapshot:snap?.revision});edit();
      });
      if(snap){
        note(body,'NVMe-Sicherung · '+new Date(snap.stamp*1000).toLocaleString('de-DE')+' · '+snap.url);
        button(actions,'Profil wiederherstellen',async()=>{
          if(!window.confirm('Gesichertes Profil für '+snap.url+' einsetzen? Die aktuelle Verbindung wird als Sicherung erhalten.'))return;
          settings=await call('care_restore',{...base,snapshot:snap.revision});edit();
        });
      }
      const view=field(body,'Prüfung','status',settings.actions[service]);
      note(body,'Die Auswertung berücksichtigt bis zu 100 Einträge. Schutzregeln greifen bei den vom Dienst mitgelieferten Kennungen. Geschützte Einträge sind für die KI gesperrt.');
      const access=bar(body),out=block(body);
      const selected=new Set();
      view.onchange=()=>{selected.clear();out.replaceChildren();};
      button(access,'Prüfen',async()=>{
        const result=await call('care_read',{service,view:view.value});
        selected.clear();out.replaceChildren();
        add(out,'h3',result.summary);
        if(view.value==='packages'){
          note(out,'Die Gruppenentscheidung bleibt als Vorschlag in Books & Audio. Warteschlangen und Dateien bleiben erhalten. Bei einer Änderung des Pakets ist eine neue Prüfung nötig.');
          const grid=block(out,'schedule-fields');
          const choice=field(grid,'Auswahl vormerken','review',{keep:'Behalten',review:'Manuell prüfen',isolate:'Zur Isolierung prüfen',remove:'Zur Löschung prüfen'});
          const reason=field(grid,'Begründung');
          button(out,'Ausgewählte Pakete vormerken',async()=>{
            const saved=await call('care_mark',{...base,selection:[...selected],decision:choice.value,reason:reason.value});
            note(out,saved.saved+' Entscheidungen gespeichert.');
          });
        }
        for(const row of result.tracks){
          const line=block(out,'review-file');
          if(row.ref){
            const label=add(line,'label','','checkbox-label'), check=add(label,'input');check.type='checkbox';
            check.onchange=()=>check.checked?selected.add(row.ref):selected.delete(row.ref);
            add(label,'span',row.title);
          }else add(line,'strong',row.title);
          note(line,[row.decision,row.count?'Anzahl '+row.count:'',row.version,row.status,row.date,row.id?'ID '+row.id:'',row.score!==undefined?'Prüfbedarf '+row.score+'/100':'',
            ...row.evidence||[]].filter(Boolean).join(' · '));
          if(row.total){
            const gib=n=>(n/1073741824).toLocaleString('de-DE',{maximumFractionDigits:2})+' GiB';
            note(line,gib(row.free)+' frei von '+gib(row.total)+' · '+row.days+' Messtage');
            if(Number.isFinite(row.bytesPerDay))note(line,'Nettoverbrauch pro Tag '+gib(row.bytesPerDay));
            const meter=add(line,'meter');meter.max=row.total;meter.value=row.total-row.free;
            meter.setAttribute('aria-label','Belegter Speicher');
            const history=add(line,'details');add(history,'summary','Speicherverlauf');
            for(const point of row.trend||[])note(history,new Date(point.day*86400000).toISOString().slice(0,10)+' · '+gib(point.free)+' frei');
          }
        }
      },'primary');
      button(access,'CSV herunterladen',async()=>{
        const result=await call('care_csv',{service,view:view.value});
        download('\ufeff'+result.csv,true);
      });
      button(access,'KI-Zweitmeinung',async()=>{
        const response=await call('care_ai',{service,view:view.value,selection:[...selected]});
        note(out,response.reason||'Keine Bewertung verfügbar.');
      });
    }
    source.onchange=edit;edit();
  }
  await careEditor();
  const section=add(root,'details','','panel podcast-settings');
  add(section,'summary','Musik entdecken und Playlists erstellen');
  note(section,'Quellen einzeln einrichten. Abrufe und Änderungen sind nur bei freigegebenen Laufwerken möglich. Die Quelle erhält den eingegebenen Suchbegriff.');
  const transfers=add(section,'details');
  add(transfers,'summary','Eigene Originale übernehmen und Aufträge prüfen');
  note(transfers,'Nur für eigene oder freigegebene MP3 und FLAC. Spotify und YouTube liefern ausschließlich die Kennungen für deinen eigenen Webbestand. OpenSubsonic und slskd erfordern eine Downloadberechtigung. Jede Übertragung braucht eine eigene Bestätigung.');
  const transferBody=block(transfers);
  async function showTransfers(){
    const state=await call('transfer_status'),cfg=state.settings;
    transferBody.replaceChildren();
    const choices=block(transferBody,'schedule-fields'),boxes={};
    for(const source of state.sources){
      const label=add(choices,'label','','checkbox-label');
      boxes[source]=add(label,'input');boxes[source].type='checkbox';
      boxes[source].checked=cfg.enabled.includes(source);add(label,'span',data.sources[source].title);
    }
    const count=field(choices,'Anzahl (1–25)',cfg.count),seconds=field(choices,'Zeitraum in Sekunden (300–86.400)',cfg.seconds);
    const mb=field(choices,'MiB pro Datei (1–1.024)',cfg.mb),folder=field(choices,'slskd-Ordner relativ zum Downloadstamm',cfg.folder);
    count.type=seconds.type=mb.type='number';
    button(transferBody,'Übertragungsregeln speichern',async()=>{
      await call('transfer_settings',{enabled:state.sources.filter(k=>boxes[k].checked),count:+count.value,seconds:+seconds.value,mb:+mb.value,folder:folder.value});
      await showTransfers();note(transferBody,'Gespeichert. Wähle bei einem Suchtreffer „Original prüfen“.');
    });
    for(const job of state.jobs){
      const row=block(transferBody,'review-file');
      add(row,'strong',data.sources[job.source].title+' · '+job.title);
      note(row,job.reason+' · '+job.id+(job.entry?' · Beets '+job.entry:''));
      if(job.state==='review'&&!job.entry)button(row,job.source==='slskd'?'Batchstatus erneut prüfen':'Original erneut abrufen',async()=>{
        if(!window.confirm('Diesen Auftrag erneut prüfen?'))return;
        await call('transfer_check',{id:job.id});await showTransfers();
      });
    }
  }
  button(transfers,'Regeln und Aufträge laden',showTransfers);
  if(data.enabled&&data.recommendations){
    const native=add(section,'details');
    add(native,'summary','Lidarr direkt durchsuchen und Lücken prüfen');
    lookup(block(native),{kind:'album'});
    const grid=block(native,'schedule-fields');
    const count=field(grid,'Interaktive Suchen je Zeitraum (1–10)',data.limits.count);
    const seconds=field(grid,'Zeitraum in Sekunden (300–86.400)',data.limits.seconds);
    count.type=seconds.type='number';
    const status=block(native);
    button(native,'Suchlimits speichern',async()=>{
      data=await call('limits',{count:Number(count.value),seconds:Number(seconds.value)});
      status.replaceChildren();note(status,'Gespeichert. Dies gilt für die hier bestätigten Suchen, auch nach einer Zeitüberschreitung.');
    });
    const kind=field(native,'Beobachtete Alben','missing',{missing:'Fehlende Alben',cutoff:'Qualitätsziel verfehlt'});
    const list=block(native);
    async function wanted(page){
      const result=await call('wanted',{kind:kind.value,page});
      list.replaceChildren();note(list,'Seite '+result.page+' · '+result.skipped+' geschützte oder unklare Alben übersprungen');
      for(const row of result.rows){
        const card=block(list,'review-file');
        add(card,'strong',[row.artist,row.title,row.year].filter(Boolean).join(' · '));
        if(row.total)note(card,(row.tracks||0)+' von '+row.total+' Titeln vorhanden');
        releaseButton(card,row);
      }
      const nav=bar(list);
      if(page>1)button(nav,'Zurück',()=>wanted(page-1));
      if(result.more)button(nav,'Weiter',()=>wanted(page+1));
    }
    kind.onchange=()=>list.replaceChildren();
    button(native,'Liste aus Lidarr abrufen',()=>wanted(1));
  }
  const more=add(root,'details','','panel podcast-settings');
  add(more,'summary','Cover und Liedtexte von externen Quellen');
  const extra=block(more);
  button(more,'Einstellungen laden',async()=>{
    extra.replaceChildren();
    const settings=await call('enrichment'),cfg=settings.config, fields=block(extra,'schedule-fields');
    const options={true:'Erlauben',false:'Aus'};
    const art=field(fields,'Cover Art Archive',String(cfg.cover),options), lyrics=field(fields,'LRCLib',String(cfg.lyrics),options);
    const limit=field(fields,'Liedtexte pro Paket (1–25)',cfg.limit);limit.type='number';
    note(extra,'Cover Art Archive erhält die MusicBrainz-Ausgaben-ID. LRCLib erhält Künstler, Album, Titel und Laufzeit. Nur bei aktivierter Funktion in den Musikregeln. Lokale Daten haben Vorrang. Ein Verbindungswechsel erfordert eine neue Freigabe.');
    if(settings.last.stamp)note(extra,'Zuletzt · '+new Date(settings.last.stamp*1000).toLocaleString('de-DE')+' · Cover '+(settings.last.cover?'gefunden':'offen')+' · '+settings.last.lyrics+' Liedtexte · '+settings.last.unavailable+' Abruffehler');
    button(extra,'Quellen speichern',async()=>{
      const config={cover:art.value==='true',lyrics:lyrics.value==='true',limit:Number(limit.value)};
      const consent=(config.cover||config.lyrics)&&window.confirm('Die aufgeführten Daten bei künftigen Importen an die gewählten Quellen senden?');
      if(!consent&&(config.cover||config.lyrics))return;
      await call('enrich_save',{config,consent,revision:settings.revision});
      extra.replaceChildren();note(extra,'Freigabe gespeichert.');
    });
  });
  const merge=add(section,'details');
  add(merge,'summary','MetaMix · Kataloglücken mit Deezer und Discogs prüfen');
  note(merge,'MusicBrainz erhält die Künstler-ID. Pro eingerichteter Quelle werden bis zu 100 Alben des verknüpften Künstlers mit Lidarr verglichen. Der gleiche Titel kann mehrere Ausgaben bezeichnen.');
  const artist=field(merge,'MusicBrainz-ID eines vorhandenen Künstlers'),diff=block(merge);
  button(merge,'Kataloge vergleichen',async()=>{
    const result=await call('metamix',{artist:artist.value});
    diff.replaceChildren();note(diff,result.rows.length+' Ergebnisse');
    for(const msg of result.notes)note(diff,msg);
    for(const row of result.rows){
      const card=block(diff,'review-file');add(card,'strong',row.title);
      note(card,[row.artist,row.year,row.provider,row.ref,row.status].filter(Boolean).join(' · '));
      const target=block(card);
      button(card,'In Lidarr prüfen',()=>lookup(target,row));
    }
  });
  const smart=add(section,'details');
  add(smart,'summary','Dynamische Plex-Playlist nach Genre und Stimmung');
  note(smart,'Die konfigurierte Bibliothek muss das gewünschte Genre oder die Stimmung führen. Plex aktualisiert die Treffer der gespeicherten Regel.');
  const filter=block(smart,'schedule-fields'),name=field(filter,'Playlist-Name'),genre=field(filter,'Genre'),mood=field(filter,'Stimmung'),max=field(filter,'Höchstzahl (1–100)',25),preview=block(smart);
  filter.oninput=()=>preview.replaceChildren();
  button(smart,'Dynamische Liste prüfen',async()=>{
    preview.replaceChildren();
    const p={title:name.value,genre:genre.value,mood:mood.value,limit:Number(max.value)};
    const reply=await call('smart_preview',p);
    for(const title of reply.titles)note(preview,title);
    button(preview,'Regel in Plex speichern',async()=>{
      if(!window.confirm('Diese dynamische Playlist in Plex anlegen?'))return;
      await call('smart_create',{...p,key:reply.key});preview.replaceChildren();note(preview,'Plex hat die dynamische Playlist bestätigt.');
    });
  });
  const health=block(section);
  button(section,'Tubifarry und Anbieter in Lidarr prüfen',async()=>{
    const result=await call('capabilities');
    health.replaceChildren();
    add(health,'h3','Lidarr '+result.version);
    for(const [name,entry] of Object.entries(result.features)){
      const mode=entry.enabled.length?'Aktiv':entry.configured.length?'Eingerichtet':entry.available.length?'Verfügbar':'Kein Nachweis';
      note(health,[name,mode,entry.available.join(', ')].filter(Boolean).join(' · '));
    }
    if(result.unknown.length)note(health,'Schnittstellen ohne auswertbare Antwort · '+result.unknown.join(', '));
    note(health,'Die Prüfung liest nur registrierte Anbieter und deren verfügbare Funktionen. Eine erfolgreiche Übertragung muss separat bestätigt werden.');
  });
  const source=field(section,'Quelle','lastfm',Object.fromEntries(Object.entries(data.sources).map(([k,s])=>[k,s.title])));
  const box=block(section);
  function editor(){
    box.replaceChildren();
    const key=source.value, cfg=data.sources[key];
    const grid=block(box,'schedule-fields');
    const url=field(grid,'Dienstadresse',cfg.url);url.disabled=cfg.fixed;
    const token=field(grid,cfg.secret?'Schlüssel hinterlegt · leer lassen zum Behalten':'Schlüssel oder Token');
    token.type='password';token.autocomplete='new-password';
    const scope=cfg.scopeLabel?field(grid,cfg.scopeLabel,cfg.scope):null;
    const actions=bar(box);
    button(actions,'Quelle speichern',async()=>{
      data=await call('save',{source:key,url:url.value,key:token.value,scope:scope?.value||''});
      token.value='';editor();
    });
    if(!cfg.configured)return;
    button(actions,'Verbindung entfernen',async()=>{
      if(!window.confirm('Verbindung und Schlüssel für '+cfg.title+' entfernen?'))return;
      data=await call('save',{source:key,forget:true});editor();
    },'quiet danger');
    if(!data.recommendations){note(box,'Zuerst Empfehlungen in den Musikregeln aktivieren.');return;}
    const search=block(box,'schedule-fields');
    const mode=Object.keys(cfg.modes).length>1?field(search,'Abfrage','default',cfg.modes):null;
    const query=field(search,mode?'Suchbegriff oder Kennung':cfg.hint), limit=field(search,'Ergebnisse (1–50)','20');
    if(mode)mode.onchange=()=>{query.value='';out.replaceChildren();};
    if(key==='spotify')note(box,'Die Spotify-Suche zeigt bis zu zehn Einträge. Für Playlists sind bis zu 50 möglich.');
    limit.type='number';limit.min=1;limit.max=50;
    const submit=bar(box),out=block(box);
    button(submit,cfg.title+' abrufen',async()=>{
      out.replaceChildren();
      results(out,await call('fetch',{source:key,query:query.value,mode:mode?.value||'default',limit:Number(limit.value)}),key);
    },'primary');
  }
  source.onchange=editor;editor();
};
