/* Each provider is queried only after an explicit selection. */
window.BAmusicDiscovery=async function(root, call, toolsOnly, openAccounts){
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
    note(parent,'Der Suchbegriff wird erst beim Abruf an Lidarr gesendet. Neue Einträge bleiben standardmäßig unbeobachtet.');
    const output=block(parent);
    button(parent,'Lidarr-Treffer abrufen',async()=>{
      output.replaceChildren();
      const p={term:term.value,kind:type.value};
      const found=await call('lookup',p);
      if(!found.options.length){note(output,'Kein eindeutiger Katalogtreffer.');return;}
      const profiles=block(output,'schedule-fields');
      const select=(title,rows)=>field(profiles,title,rows[0]?.id,Object.fromEntries(rows.map(r=>[r.id,r.name])));
      const q=select('Qualitätsprofil',found.quality), m=select('Metadatenprofil',found.metadata);
      const artistOpts={};
      if(p.kind==='artist'&&found.roots?.length){
        artistOpts.root=field(profiles,'Zielordner in Lidarr',found.defaultRoot,Object.fromEntries(found.roots.map(r=>[r,r])));
        artistOpts.monitor=field(profiles,'Alben überwachen','none',{none:'Keine',all:'Alle',future:'Zukünftige',missing:'Fehlende',existing:'Vorhandene',first:'Erstes Album',latest:'Neuestes Album'});
        artistOpts.tag=field(profiles,'Künstler-Tag (optional, wird bei Bedarf erstellt)');
        artistOpts.search=field(profiles,'Fehlende Alben nach Aufnahme suchen');artistOpts.search.type='checkbox';
      }
      for(const row of found.options){
        const item=block(output,'review-file');
        add(item,'strong',[row.artist,row.title,row.year].filter(Boolean).join(' · '));
        note(item,row.id);
        if(row.exists){note(item,'Bereits in Lidarr.');if(row.kind==='album')releaseButton(item,row);continue;}
        button(item,'Aufnahme prüfen',async()=>{
          const payload={...p,id:row.id,quality:Number(q.value),metadata:Number(m.value)};
          for(const [key,f] of Object.entries(artistOpts))payload[key]=f.type==='checkbox'?f.checked:f.value;
          const preview=await call('preview',payload);
          const artist=preview.body.artist||preview.body;
          const what=preview.kind==='album'?(preview.newArtist?'Neuer Künstler und neues Album':'Neues Album'):'Neuer Künstler';
          const summary=[what,row.artist,row.title,row.year,artist.rootFolderPath,artist.qualityProfileId?'Qualitätsprofil '+artist.qualityProfileId:'',
            artist.metadataProfileId?'Metadatenprofil '+artist.metadataProfileId:'',artist.monitored?'Überwachung · '+artist.addOptions.monitor:'Unbeobachtet',artist.addOptions?.searchForMissingAlbums?'Sofort suchen':'Ohne Suche',preview.tag?'Tag · '+preview.tag:''].filter(Boolean).join(' · ');
          if(!window.confirm(summary+'\nJetzt in Lidarr aufnehmen?'))return;
          const result=await call('add',{...payload,key:preview.key});
          item.replaceChildren();note(item,'Lidarr hat den Eintrag mit ID '+result.id+' bestätigt.');
          if(row.kind==='album')releaseButton(item,{...row,localId:result.id});
        });
      }
    });
  }

  function portrait(line,artist){
    if(!artist)return;
    const target=block(line);
    button(line,'Künstlerbild laden',async()=>{
      if(!window.confirm('Künstlernamen „'+artist+'“ an Last.fm senden und das öffentliche Bild laden?'))return;
      const result=await call('lastfm_portrait',{artist,consent:true});
      const row=result.samples[0];
      target.replaceChildren();
      if(row.picture){
        const img=add(target,'img');img.src=row.picture;img.alt=artist;img.width=120;
        img.onerror=()=>{target.replaceChildren();note(target,'Bild nicht verfügbar.');};
      }else note(target,row.failed?'Bildquelle nicht erreichbar.':'Kein öffentliches Künstlerbild verfügbar.');
    });
  }
  function proxyRows(parent,artists){
    note(parent,artists.rows.length+' Künstler · '+artists.source+(artists.cached?' · Zwischenspeicher':''));
    for(const row of artists.rows){
      const line=block(parent,'issue-row');add(line,'strong',row.artist);note(line,row.ref);
      if(artists.source==='lastfm')portrait(line,row.artist);
      if(data.enabled)button(line,'Künstler in Lidarr prüfen',()=>lookup(line,row));
    }
  }
  function results(parent,response,source){
    parent.replaceChildren();
    if(response.artists)proxyRows(parent,response.artists);
    if(response.artist_error)note(parent,'Zusätzliche Künstlersuche ausgesetzt. Verbindung prüfen.');
    if(!response.rows.length){note(parent,'Keine passenden Einträge gefunden.');return;}
    const selected=new Set();
    const payload=()=>({ids:[...selected],batch:response.batch});
    for(const row of response.rows){
      if(row.kind==='playlist'||row.kind==='recording'){
        const line=block(parent,'issue-row');add(line,'strong',row.title);
        if(row.kind==='playlist')button(line,'Playlist öffnen',async()=>{
          results(parent,await call('fetch',{source,query:row.ref,limit:50}),source);
        });
        else button(line,'In MusicBrainz prüfen',async()=>{
          if(!window.confirm('Die Aufnahme-ID zur Titelabfrage an MusicBrainz übermitteln?'))return;
          const item=await call('recording',{ids:[row.id],batch:response.batch,consent:true});
          const selected=block(line);note(selected,item.artist+' – '+item.title);
          if(data.enabled)for(const album of item.albums)button(selected,album,()=>lookup(target,{...item,album,kind:'album'}));
        });
        continue;
      }
      const line=block(parent,'issue-row'),label=add(line,'label','','checkbox-label');
      const box=add(label,'input');box.type='checkbox';
      add(label,'span',[row.priority?'Priorität '+row.priority:'',row.artist,row.title,row.album,row.album_count?row.album_count+' Audiodateien im Ordner':'',row.not_before>Date.now()/1000?'Frühestens '+new Date(row.not_before*1000).toLocaleDateString('de-DE'):'',row.provider,row.country,row.release_date,row.tracks?row.tracks+' Titel':'',row.bit_depth?row.bit_depth+' Bit':''].filter((v,i,a)=>v&&a.indexOf(v)===i).join(' · '));
      box.onchange=()=>box.checked?selected.add(row.id):selected.delete(row.id);
      if(response.name){box.checked=true;selected.add(row.id);}
      if(source==='lastfm'&&row.kind==='artist')portrait(line,row.artist);
      if(row.bitrate||row.queue||row.size)note(line,[row.bitrate?row.bitrate+' kbit/s':'',row.queue?'Warteschlange '+row.queue:'',row.size?(row.size/1048576).toFixed(1)+' MiB':''].filter(Boolean).join(' · '));
      if(source==='sonarr'||source==='radarr'){
        for(const [strong,caption] of [[true,'Soundtrack prüfen'],[false,'Breiter suchen']]){
          button(line,caption,async()=>{
            if(!window.confirm('Titel „'+row.title+'“ mit MusicBrainz abgleichen?'))return;
            const found=await call('soundtrack',{batch:response.batch,ids:[row.id],strong,consent:true});
            target.replaceChildren();
            if(!found.rows.length)note(target,'Keine eindeutigen Soundtrack-Kandidaten.');
            for(const album of found.rows){
              const candidate=block(target,'review-file');
              add(candidate,'strong',album.title);
              note(candidate,[album.artist,album.year,'Titelähnlichkeit '+album.score+' %',album.id].filter(Boolean).join(' · '));
              if(data.enabled){
                const result=block(candidate);
                button(candidate,'In Lidarr prüfen',()=>lookup(result,album));
                button(candidate,'Im nächsten Medienfenster aufnehmen',async()=>{
                  result.replaceChildren();
                  const opts=await call('score_options',{consent:true});
                  const choice=(title,rows)=>field(result,title,rows[0]?.id,Object.fromEntries(rows.map(r=>[r.id,r.name])));
                  const quality=choice('Qualitätsprofil',opts.quality),meta=choice('Metadatenprofil',opts.metadata);
                  button(result,'Mit Lidarr und MusicBrainz prüfen',async()=>{
                    const args={id:album.id,batch:response.batch,ids:[row.id],strong,quality:Number(quality.value),metadata:Number(meta.value),consent:true};
                    const preview=await call('score_preview',args);
                    const artist=preview.body.artist;
                    if(!window.confirm([preview.record.title,preview.record.artist,preview.record.id,
                      artist.rootFolderPath,'Qualität '+artist.qualityProfileId+' · Metadaten '+artist.metadataProfileId,
                      preview.newArtist?'Neuer Künstler und neues Album':'Neues Album',
                      'Nach erneuter Prüfung im nächsten Medienfenster unbeobachtet in Lidarr aufnehmen? Freigabe für 24 Stunden.'].join('\n')))return;
                    await call('score_schedule',{...args,confirm:true,key:preview.key});
                    result.replaceChildren();note(result,'Aufnahme vorgemerkt. Widerruf unter „Geplante Soundtracks“.');
                  });
                });
              }
            }
          },'quiet');
        }
      }
      if(source==='spotify'&&row.kind==='album'&&data.sources.youtube?.configured){
        const comparing=add(line,'details','','podcast-settings');add(comparing,'summary','Album mit YouTube-Playlists vergleichen');
        note(comparing,'Es werden nur Metadaten verglichen. Das Veröffentlichungsjahr einer Playlist kann vom Album abweichen. Ein Treffer ist kein Freigabenachweis.');
        const views=block(comparing);
        button(comparing,'Passende Playlists suchen',async()=>{
          if(!window.confirm('Titel und Künstler dieses Albums zur Suche an YouTube senden?'))return;
          views.replaceChildren();
          const lookup=await call('spotify_compare',{batch:response.batch,ids:[row.id],consent:true});
          note(views,'Spotify · '+(lookup.year||'Jahr offen')+' · '+(lookup.tracks||'?')+' Titel. '+lookup.rows.length+' von '+lookup.attempted+' Playlists passen zu den Grenzen.');
          for(const album of lookup.rows){
            const entry=block(views);
            add(entry,'strong',album.title);
            note(entry,[album.artist,album.release_date||'Jahr offen',(album.tracks||'?')+' Titel',album.complete?'':'Angaben unvollständig'].filter(Boolean).join(' · '));
            button(entry,'Titel der Playlist anzeigen',async()=>{
              const list=await call('fetch',{source:'youtube',mode:'playlist',query:album.ref,limit:50});
              results(parent,list,'youtube');
            });
          }
        });
      }
      if(row.votes)note(line,row.votes+' Empfehlungen · bester Rang '+row.best_rank);
      if(row.similarity)note(line,'Ähnlichkeit in der gewählten Quelle · '+row.similarity+' %');
      if(row.kind==='track'){
        const targets=Object.keys(data.sources).filter(k=>['subsonic','youtube','invidious','spotify','deezer'].includes(k)
            &&source!==k&&data.sources[k].configured);
        if(targets.length){
          const opt=add(line,'details','','podcast-settings');add(opt,'summary','Anderen Katalog abgleichen');
          const dest=field(opt,'Ziel',targets[0],Object.fromEntries(targets.map(k=>[k,data.sources[k].title])));
          const similarity=field(opt,'Titelähnlichkeit in Prozent · 50–100, 100 verlangt auch den exakten Künstler',65);
          similarity.type='number';similarity.min=50;similarity.max=100;
          button(opt,'Titel vergleichen',async()=>{
            if(!window.confirm('Titel und Künstler für die Suche an '+data.sources[dest.value].title+' senden? Treffer ersetzen die aktuelle Auswahl.'))return;
            const response2=await call('lists_cross',{target:dest.value,minimum:Number(similarity.value),ids:[row.id],batch:response.batch,consent:true});
            if(response2.rows.length)results(parent,response2,dest.value);
            else note(opt,'Keine ausreichend ähnlichen Aufnahmen gefunden.');
          });
        }
      }
      if(data.enabled)button(line,'In Lidarr prüfen',()=>lookup(target,row),'quiet');
      if(data.enabled&&row.ref&&['track','album'].includes(row.kind)&&['lucida','streamrip','youtube'].includes(source))
        window.BAownmedia31?.(line,call,source,row,response.batch,{add,block,note,button});
      if(data.enabled&&row.kind==='track'&&row.ref&&['spotify','youtube','web','subsonic','slskd','lucida','triple','invidious','dabmusic'].includes(source)){
        button(line,'Original prüfen',async()=>{
          const args={batch:response.batch,ids:[row.id]};
          if(['spotify','youtube','lucida'].includes(source)&&!window.confirm('Die Titel-ID an den eigenen Musik-Webdienst senden und das dort hinterlegte Original prüfen?'))return;
          const check=await call('transfer_preview',args);
          const prompt=[check.title,check.host,check.peer,check.ext.toUpperCase(),(check.size/1048576).toFixed(2)+' MiB'].filter(Boolean).join(' · ');
          if(!window.confirm(prompt+'\nIch bin zur Übertragung dieses Originals berechtigt. Jetzt eine Kopie zur Einzelprüfung anfordern?'))return;
          const receipt=await call('transfer_confirm',{...args,key:check.key,authorized:true});
          note(line,receipt.reason+' · '+receipt.id);
          if(!toolsOnly)await showTransfers();
        },'quiet');
      }
    }
    const target=block(parent);
    if(response.rows.every(r=>['playlist','recording'].includes(r.kind)))return;
    const grid=block(parent,'schedule-fields');
    const prompt=field(grid,'Stimmung, Genre oder Playlist-Name',response.name||'Meine Auswahl');
    const actions=bar(parent);parent.append(target);
    if(data.enabled&&source==='slskd')button(actions,'Ausgewählte slskd-Originale übernehmen',async()=>{
      const args=payload();
      const plan=await call('transfer_group_preview',args);
      const lines=plan.rows.map(r=>[r.peer,r.title,(r.size/1048576).toFixed(2)+' MiB'].join(' · '));
      if(!window.confirm([plan.folder,...lines,'Ich bin für alle ausgewählten Originale zur Übertragung berechtigt. Alle zur Einzelprüfung vormerken?'].join('\n')))return;
      const result=await call('transfer_group_confirm',{...args,authorized:true,key:plan.key});
      note(target,result.jobs.length+' Originale im Medienfenster vorgemerkt.');
      if(!toolsOnly)await showTransfers();
    });
    if(data.enabled&&deliverySources.includes(source)&&response.rows.some(x=>x.kind==='track'&&x.ref)){
      button(actions,'Auswahl gemeinsam übernehmen',async()=>{
        const args={...payload(),source};
        if(!window.confirm('Auswahl mit dem freigegebenen Medienserver prüfen? Die Quelle erhält die Titel-IDs, bei aktivem SponsorBlock auch dessen Dienst.'))return;
        const result=await call('delivery_preview',args);
        const info=[result.count+' Titel · '+(result.size/1048576).toFixed(2)+' MiB',result.host,result.folder,
          result.cuts?'Zu entfernende Passagen · '+result.cuts:'',result.not_before>Date.now()/1000?'Frühestens '+new Date(result.not_before*1000).toLocaleString('de-DE'):'',
          result.titles.join('\n'),'Ich bin zur Übernahme dieser Dateien berechtigt. Alle zur Audio- und Einzelprüfung vormerken?'];
        if(!window.confirm(info.filter(Boolean).join('\n')))return;
        await call('delivery_confirm',{...args,key:result.key,authorized:true});
        note(target,'Vorgemerkt. Den Fortschritt findest du unter „Stapel und Audioaufbereitung“.');
      });
    }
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
    if(data.enabled)for(const relative of [false,true])button(actions,relative?'M3U8 mit Pfaden ab Musikordner':'Lokale M3U8 erstellen',async()=>{
      const result=await call('m3u',{...payload(),relative});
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
  const deliverySources=['web','subsonic','youtube','invidious','triple','dabmusic','lucida','spotify','streamrip'];
  if(toolsOnly)return {lookup,results};
  async function careEditor(){
    let settings=await call('care_list');
    const card=add(root,'details','','panel podcast-settings');
    add(card,'summary','Bibliothekspflege und Speicherprognosen');
    note(card,'Die Analyse liest Status- und Katalogdaten. Einzelimporte für Serien, Filme und Bücher erfordern eine separate Freigabe. Die Tagesprognose entsteht aus den abgerufenen Speicherwerten.');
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
  note(transfers,'Nur für eigene oder freigegebene MP3 und FLAC. Spotify, YouTube und Lucida liefern Kennungen für deinen eigenen Webbestand. DAB Music, TripleTriple und Invidious unterstützen direkt abrufbare, ungeschützte Originale. OpenSubsonic und slskd erfordern eine Downloadberechtigung. Jede Übertragung braucht eine eigene Bestätigung.');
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
    const options=add(transferBody,'details');
    add(options,'summary','Grenzen, Medienserver und Sperrlisten');
    const inputs=block(options,'schedule-fields');
    const numeric={};
    for(const [k,v] of Object.entries({speed:'KiB/s je Übertragung (0 = offen)',timeout:'Zeitlimit in Sekunden (5–3600)',
        retries:'Wiederholungen vor Kopierbeginn (0–3)',per_peer:'slskd-Aufträge je Anbieter (1–100)',
        peer_retry:'slskd-Wiederholungen nach bestätigtem Fehler ohne Daten (0–10)',peer_hours_limit:'Zeitlimit slskd-Auftrag in Stunden (1–168)',peer_hours:'Zeitraum in Stunden (1–168)',concurrent:'Offene Aufträge je Anbieter (1–25)'})){
      numeric[k]=field(inputs,v,cfg[k]);numeric[k].type='number';
    }
    const codec=field(inputs,'TripleTriple-Codec',cfg.codec,{mp3:'MP3',flac:'FLAC'});
    const subfolder=field(inputs,'slskd-Unterordner vor Auftrags-ID',cfg.subfolder);
    const peer_subdir=field(inputs,'Weitere Verzeichnisebene',cfg.peer_subdir||'',{'':'Keine',date:'Datum',type:'Format',date_type:'Datum / Format',title:'Titel'});
    const cleanup=field(inputs,'Täglich eigene leere slskd-Auftragsordner nach 24 Stunden entfernen');
    cleanup.type='checkbox';cleanup.checked=!!cfg.auto_empty;
    const includePeers=field(inputs,'Auch außerhalb von Books & Audio gestartete slskd-Downloads prüfen');
    includePeers.type='checkbox';includePeers.checked=!!cfg.inclusive;
    const peerRoot=field(inputs,'Absoluter Downloadordner im slskd-Dienst für Pfadzuordnung',cfg.peer_root||'');
    const peerPattern=field(inputs,'Unterordner-Vorlage von slskd für zusätzliche Aufträge',cfg.peer_pattern||'${SOURCE_DIRECTORY}');
    note(options,'Der lokale Stamm ist der relative slskd-Ordner oben. Unterstützte Platzhalter wie ${SOURCE_USERNAME}, ${SOURCE_DIRECTORY}, ${SOURCE_PATH} und ${BATCH_ID} müssen dem Ziel in slskd entsprechen. {} bedeutet direkt im Stamm.');
    const external=field(inputs,'Externe slskd-Adresse für den Auftragslink (optional)',cfg.external||'');
    const ignore=field(inputs,'slskd-Anbieter ignorieren, mit Komma trennen',cfg.ignore);
    const file=field(inputs,'Anbieter aus TXT ergänzen');file.type='file';file.accept='.txt';
    file.onchange=async()=>{
      const f=file.files[0];if(!f||f.size>4000){file.setCustomValidity('Maximal 4000 Bytes.');file.reportValidity();return;}
      file.setCustomValidity('');ignore.value=[ignore.value,...(await f.text()).split(/\r?\n/)].filter(Boolean).join(',');
    };
    note(options,'Weitere Medienadresse nur bei getrenntem Downloadserver freigeben. Direkte Audioanfragen übertragen keine API-Schlüssel.');
    const hosts={},deny={};
    for(const k of ['triple','invidious','dabmusic'])if(data.sources[k])hosts[k]=field(inputs,'Weiterer Medienserver · '+data.sources[k].title,cfg.destination?.[k]||'');
    note(options,'Je Quelle exakte Namen, Titel, Alben oder IDs mit Kommas trennen.');
    for(const k of state.sources)deny[k]=field(inputs,'Sperren · '+data.sources[k].title,cfg.deny?.[k]||'');
    const values=(items,numbers=false)=>Object.fromEntries(Object.entries(items).map(([k,v])=>[k,numbers?Number(v.value):v.value]));
    button(transferBody,'Übertragungsregeln speichern',async()=>{
      await call('transfer_settings',{...values(numeric,true),external:external.value,auto_empty:cleanup.checked,inclusive:includePeers.checked,peer_root:peerRoot.value,peer_pattern:peerPattern.value,peer_subdir:peer_subdir.value,subfolder:subfolder.value,ignore:ignore.value,codec:codec.value,deny:values(deny),destination:values(hosts),enabled:state.sources.filter(k=>boxes[k].checked),count:+count.value,seconds:+seconds.value,mb:+mb.value,folder:folder.value});
      await showTransfers();note(transferBody,'Gespeichert. Wähle bei einem Suchtreffer „Original prüfen“.');
    });
    if(cfg.inclusive&&cfg.enabled.includes('slskd')){
      const local=add(transferBody,'details');add(local,'summary','Weitere abgeschlossene slskd-Downloads');
      note(local,'Es werden nur freigegebene Audioformate geprüft. Lokale Dateien werden auf Wunsch kopiert. In slskd erfolgt keine Änderung.');
      const out=block(local);
      const load=async page=>{
        const result=await call('transfer_local_list',{page});
        out.replaceChildren();
        note(out,[result.total+' verfügbare Dateien',result.skipped+' übersprungen','Seite '+result.page].join(' · '));
        if(page>1)button(out,'Zurück',()=>load(page-1));
        if(result.total>page*50)button(out,'Weiter',()=>load(page+1));
        for(const row of result.rows){
          const line=block(out,'review-file');
          add(line,'strong',row.title);
          note(line,[row.peer,row.rel,(row.size/1048576).toFixed(2)+' MiB'].join(' · '));
          button(line,'Lokale Zuordnung prüfen',async()=>{
            const plan=await call('transfer_local_preview',{id:row.id});
            if(!window.confirm(plan.path+'\nIch bin zur Nutzung dieser Aufnahme berechtigt. Unabhängige Kopie auf der NVMe zur Einzelprüfung anlegen?'))return;
            await call('transfer_local_confirm',{id:row.id,key:plan.key,authorized:true});await showTransfers();
          });
        }
      };
      button(local,'Abgeschlossene Downloads laden',()=>load(1));
    }
    for(const job of state.jobs){
      const row=block(transferBody,'review-file');
      add(row,'strong',data.sources[job.source].title+' · '+job.title);
      note(row,job.reason+' · '+job.id+(job.entry?' · Beets '+job.entry:''));
      if(job.source==='slskd'&&cfg.external){
        const link=add(row,'a','Auftrag in slskd öffnen');
        link.href=cfg.external+'/transfers/downloads';link.target='_blank';link.rel='noopener noreferrer';
      }
      if(job.state==='ready'&&job.source==='slskd'&&job.can_cleanup&&!job.removed_dir)button(row,'Leeren alten Auftragsordner prüfen',async()=>{
        const result=await call('transfer_empty_preview',{id:job.id});
        if(window.confirm('Diesen leeren Ordner entfernen?\n'+result.folder)){
          await call('transfer_empty_confirm',{id:job.id,key:result.key,confirm:true});await showTransfers();
        }
      });
      if(job.state==='review'&&!job.entry)button(row,job.source==='slskd'?'Batchstatus erneut prüfen':'Original erneut abrufen',async()=>{
        if(!window.confirm('Diesen Auftrag erneut prüfen?'))return;
        await call('transfer_check',{id:job.id});await showTransfers();
      });
    }
  }
  button(transfers,'Regeln und Aufträge laden',showTransfers);
  const delivery=add(transfers,'details','','podcast-settings');
  add(delivery,'summary','Stapel und Audioaufbereitung');
  note(delivery,'Zuerst die Quelle und die allgemeinen Übertragungsgrenzen freigeben. Das Profil gilt für Stapel und eigene Aufnahmen. Jede Kopie landet zur Einzelprüfung auf der NVMe.');
  const pick=field(delivery,'Quelle für die Dateiübernahme','subsonic',Object.fromEntries(deliverySources.filter(k=>data.sources[k]).map(k=>[k,data.sources[k].title])));
  const deliveryBody=block(delivery);
  pick.onchange=()=>deliveryBody.replaceChildren();
  function deliveryProfile(src,state){
    deliveryBody.replaceChildren();
    const cfg=state.config,grid=block(deliveryBody,'schedule-fields'),inputs={};
    const set=(key,label,values)=>{const f=field(grid,label,cfg[key],values);inputs[key]=f;
      if(typeof cfg[key]==='number'&&!values)f.type='number';
      if(typeof cfg[key]==='boolean'){f.type='checkbox';f.checked=cfg[key];}
    };
    set('active','Übernahmen als Stapel erlauben');
    if(['lucida','streamrip','youtube'].includes(src)){
      set('own_active','Eigene geprüfte Aufnahmen nach Vorschau übernehmen');
      note(deliveryBody,'Die lokale Übernahme nutzt geprüfte MP3- und FLAC-Uploads und die aktive Beets-Bibliothek. Hierfür genügen die Freigabe der Quelle und diese Option. Die externe Stapelübernahme kann ausgeschaltet bleiben.');
    }
    set('folder','Zwischenordner auf NVMe (leer = Quelle)');
    set('destination','Zielordner unter deliveries auf der NVMe (optional)');
    note(deliveryBody,'Der Zielordner bleibt für die Einzelprüfung erhalten. Gib bis zu fünf Ebenen ein, etwa Musik/Label A. Ohne Angabe bleibt der bisherige Pfad gültig.');
    set('before','Tage vor Erscheinen (0–365, 0 bedeutet ab Veröffentlichung)');
    set('early_unlimited','Keine zeitliche Begrenzung vor der Veröffentlichung');
    set('require_date','Bei unbekanntem Erscheinungsdatum zurückstellen');
    inputs.early_unlimited.onchange=()=>{inputs.before.disabled=inputs.early_unlimited.checked;};
    inputs.early_unlimited.onchange();
    set('parallel','Gleichzeitige Übertragungen (1–4)');
    set('priority','Priorität (0–50)');
    set('retries','Wiederholungen (0–5)');
    set('codec','Ziel', {original:'Original als MP3 oder FLAC',mp3:'MP3',flac:'FLAC aus verlustfreiem Original',...(src==='triple'?{opus:'Opus im Original',eac3:'Dolby Digital Plus (E-AC-3) im Original'}:{})});
    if(src==='triple')note(deliveryBody,'Für Opus und E-AC-3 müssen weitere Importformate erlaubt sein. Die Übernahme prüft die tatsächliche Tonspur.');
    set('bitrate','MP3-Bitrate (64–320 kbit/s)');
    set('id3','MP3-Tags',{3:'ID3v2.3',4:'ID3v2.4'});
    set('media','Weitere erlaubte Medienadresse (optional)');
    if(['youtube','spotify','lucida','streamrip'].includes(src)){
      set('endpoint',src==='youtube'?'Freigegebener Invidious-Server':'Eigener Medienserver mit Freigabe je Original');
      const secret=inputs.media_secret=field(grid,state.media_secret?'Zugangstoken hinterlegt':'Optionaler Zugangstoken (HTTPS)');secret.type='password';
      note(deliveryBody,src==='youtube'?'Für externe Stapel liefert YouTube Katalogdaten. Nur direkt freigegebene Audiodateien vom eingetragenen Invidious-Server werden übertragen.':'Für externe Stapel ist ein Eigentumsnachweis am eingetragenen Medienserver erforderlich. Musikabonnements allein erteilen keine Downloadberechtigung.');
    }
    if(['youtube','invidious'].includes(src)){
      set('proxy','Audiodatei über Invidious anfordern');
      set('sponsor','SponsorBlock-Server (optional, sendet Video-ID und entfernt markierte Sprechpassagen bei Neukodierung)');
    }
    set('chunks','Bytebereiche pro Datei (1–4)');
    set('delay_low','Mindestpause vor Abruf (0–5000 ms)');
    set('delay_high','Höchstpause vor Abruf (0–5000 ms)');
    set('proxy_url','Eigener HTTPS-Proxy (optional, für Audiodateien)');
    const secret=inputs.proxy_secret=field(grid,state.proxy_secret?'Proxy-Zugang hinterlegt':'Proxy-Zugang (Benutzer:Passwort)');secret.type='password';
    const forget=field(grid,'Gespeicherte Proxy- und Medienzugänge dieses Profils entfernen');forget.type='checkbox';
    button(deliveryBody,'Stapelprofil speichern',async()=>{
      const values=Object.fromEntries(Object.entries(inputs).map(([k,f])=>[k,typeof cfg[k]==='boolean'?f.checked:typeof cfg[k]==='number'?Number(f.value):f.value]));
      if(!window.confirm('Stapelprofil für '+data.sources[src].title+' speichern? Offene Aufträge mit abweichenden Freigaben werden angehalten.'))return;
      deliveryProfile(src,await call('delivery_save',{...values,source:src,revision:state.revision,forget:forget.checked,confirm:true}));
    });
    for(const job of state.rows){
      const line=block(deliveryBody,'review-file');add(line,'strong',job.title);
      note(line,[job.note,job.entries.length+' Arbeitskopien',job.tries+' Wiederholungen',job.not_before>Date.now()/1000?'Frühestens '+new Date(job.not_before*1000).toLocaleString('de-DE'):''].filter(Boolean).join(' · '));
      if(job.status==='review'&&!job.entries.length)button(line,'Erneut versuchen',async()=>{
        if(window.confirm('Unveränderte Freigabe erneut prüfen?'))deliveryProfile(src,await call('delivery_retry',{source:src,id:job.id,confirm:true}));
      });
    }
  }
  button(delivery,'Stapelprofil und Fortschritt laden',async()=>{
    const src=pick.value;deliveryProfile(src,await call('delivery_get',{source:src}));
  });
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
  button(section,'Einrichtung in Lidarr prüfen',async()=>{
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
  if(data.enabled){
    const scores=add(section,'details','','podcast-settings');add(scores,'summary','Geplante Soundtracks');
    const list=block(scores);
    function showScores(response){
      list.replaceChildren();
      if(!response.rows.length)note(list,'Keine Soundtracks vorgemerkt. Dazu ein Werk in Sonarr oder Radarr suchen und den Soundtrack prüfen.');
      for(const row of response.rows){
        const line=block(list,'issue-row');add(line,'strong',row.title);
        note(line,[row.source,row.artist,row.status,new Date(row.at*1000).toLocaleString('de-DE')].join(' · '));
        if(row.status==='Freigegeben')button(line,'Widerrufen',async()=>showScores(await call('score_cancel',{id:row.id,revision:response.revision})));
      }
    }
    button(scores,'Geplante Soundtracks anzeigen',async()=>showScores(await call('score_list')));
  }
  const watch=add(section,'details','','podcast-settings');
  add(watch,'summary','Neue Einträge aus gespeicherten Abfragen');
  note(watch,'Der erste Abruf sammelt die aktuelle Auswahl. Danach erscheinen nur neue Titel. Automatische Abfragen senden den Suchbegriff im eingestellten Abstand an die Quelle, sobald das Medienfenster offen ist. Es werden keine Downloads oder Katalogänderungen ausgelöst.');
  const watchBox=block(watch);
  function showWatch(state){
    watchBox.replaceChildren();
    if(!state.rows.length)note(watchBox,'Noch keine Abfrage gespeichert.');
    for(const entry of state.rows){
      const drawer=add(watchBox,'details','','podcast-settings');
      add(drawer,'summary',[data.sources[entry.source].title,entry.query,entry.count+' offen'].filter(Boolean).join(' · '));
      note(drawer,[entry.status,entry.at?new Date(entry.at*1000).toLocaleString('de-DE'):''].filter(Boolean).join(' · '));
      const args={id:entry.id,revision:state.revision};
      if(entry.valid){
        const hours=field(drawer,'Intervall in Stunden',entry.hours);
        hours.type='number';hours.min=1;hours.max=8760;
        button(drawer,'Intervall speichern',async()=>showWatch(await call('lists_interval',{...args,hours:Number(hours.value)})));
        const actions=bar(drawer),box=block(drawer);
        for(const latest of [false,true])button(actions,latest?'Letzten Abruf anzeigen':'Offene Einträge prüfen',async()=>{
          box.replaceChildren();
          const response=await call('lists_open',{...args,latest});
          const list=block(box);
          results(list,response,entry.source);
          if(!latest&&response.rows.length)button(box,'Gezeigte Einträge als geprüft markieren',async()=>{
            if(window.confirm('Alle '+response.rows.length+' gezeigten Vorschläge aus der Prüfliste nehmen?'))
              showWatch(await call('lists_done',{...args,ids:response.rows.map(r=>r.id)}));
          });
        });
      }
      const saved=entry.export;
      const cfg=saved?.config;
      if(entry.valid&&(saved?.path||data.playlist&&entry.current)){
        const folder=add(drawer,'details','','podcast-settings');
        add(folder,'summary','Automatischer Export als M3U8'+(cfg?(saved.enabled?' · aktiv':' · pausiert'):''));
        note(folder,'Beim nächsten Abruf werden eindeutige Titel aus der Lidarr-Bibliothek übernommen. Die Datei liegt unter playlist-exports. Ohne Unterordner gilt der Quellenname. Bei aktiviertem Bibliotheksziel benötigt der Worker einen geprüften Schreibzugriff über /music-library-write auf dieselbe Bibliothek.');
        if(cfg){
          note(folder,[saved.path,saved.count+' Titel',saved.skipped+' übersprungen',new Date(saved.at*1000).toLocaleString('de-DE')].join(' · '));
          if(saved.enabled)button(folder,'Export pausieren',async()=>showWatch(await call('lists_export_stop',args)));
        }
        if(data.playlist&&entry.current){
          const mode=field(folder,'Auswahl',cfg?.mode||'prefer',{prefer:'Titel bevorzugen, Alben auflösen',track:'Nur einzelne Titel',album:'Vollständige Alben aus der Bibliothek'});
          const target=field(folder,'Unterordner (bis zu vier Ebenen)',cfg?.directory||'');
          const library=field(folder,'Bibliothekswurzel automatisch aus dem Lidarr-Profil übernehmen (sonst NVMe)');
          library.type='checkbox';library.checked=!!cfg?.library;library.disabled=!!cfg;
          target.disabled=!!cfg;
          const relative=field(folder,'Relative Pfade verwenden');
          relative.type='checkbox';relative.checked=!!cfg?.relative;
          const cleanup=field(folder,'Bei Entfernung der Abfrage auch die Listendatei zum Löschen anbieten');
          cleanup.type='checkbox';cleanup.checked=!!cfg?.cleanup;
          const autoClean=field(folder,'Beim Entfernen der Abfrage diese unveränderte M3U8 automatisch löschen');
          autoClean.type='checkbox';autoClean.checked=!!cfg?.auto_cleanup;autoClean.disabled=!cleanup.checked;
          cleanup.onchange=()=>{autoClean.disabled=!cleanup.checked;if(autoClean.disabled)autoClean.checked=false;};
          button(folder,'Export prüfen',async()=>{
            const params={...args,mode:mode.value,relative:relative.checked,directory:target.value.trim(),library:library.checked,cleanup:cleanup.checked,auto_cleanup:autoClean.checked};
            const preview=await call('lists_export_preview',params);
            if(window.confirm([preview.path,preview.count+' lokale Titel, '+preview.skipped+' übersprungen.',autoClean.checked?'Bei Entfernung der Abfrage wird die unveränderte M3U8 automatisch gelöscht.':'','Jetzt schreiben und bei jedem Abruf aktualisieren?'].join('\n')))
              showWatch(await call('lists_export_enable',{...params,key:preview.key,confirm:true,confirm_location:true}));
          });
        }
      }
      button(drawer,'Abfrage entfernen',async()=>{
        const automatic=!!saved?.enabled&&!!cfg?.auto_cleanup;
        if(!window.confirm('Abfrage und lokale Vorschläge entfernen? Medien und Abos der Quelle bleiben erhalten.'+(automatic?'\nDie bestätigte M3U8 wird ebenfalls entfernt.\n'+saved.path:'')))return;
        const clean=automatic||!!cfg?.cleanup&&window.confirm('Auch die eigene unveränderte M3U8 entfernen? Abbrechen behält die Datei.\n'+saved.path);
        showWatch(await call('lists_remove',{...args,confirm_export_cleanup:clean,keep:!clean}));
      },'quiet danger');
    }
  }
  button(watch,'Abfragen laden',async()=>showWatch(await call('lists_list')));
  if(data.proxy){
    const c=data.proxy, panel=add(section,'details','','podcast-settings');
    add(panel,'summary','Künstler suchen und Metadaten gewichten');
    const box=block(panel,'schedule-fields'), source=field(box,'Künstlerquelle',c.source,{
      skyhook:'SkyHook über Lidarr',custom:'Eigener Lidarr-Metadatenserver',spotify:'Spotify',
      deezer:'Deezer',lastfm:'Ähnliche bei Last.fm',related:'Ähnliche bei Deezer'
    });
    const endpoint=field(box,'Eigener Metadatenserver mit /search',c.custom);
    const auto=field(box,'Bei eindeutigem Künstlernamen automatisch ergänzen');auto.type='checkbox';auto.checked=c.auto;
    const secs=field(box,'Lesezeit in Sekunden (1–90, SkyHook nutzt Lidarr-Profil)',c.timeout);
    const count=field(box,'Höchstens so viele Künstler (1–50)',c.quantity);
    const hours=field(box,'Gültigkeit in Stunden (0–720, 0 schaltet den Cache aus)',c.cache_hours);
    const folder=field(box,'Optionaler NVMe-Ordner unter discovery-cache',c.cache_dir);
    const adaptive=field(box,'Quellen im Albumvergleich dynamisch begrenzen');adaptive.type='checkbox';adaptive.checked=c.adaptive;
    const weights=field(box,'Gewichtungsdatei aus Tubifarry (JSON, optional)');weights.type='file';weights.accept='.json';
    const reset=field(box,'Gelernte Kennzahlen zurücksetzen');reset.type='checkbox';
    note(panel,'Die dynamische Auswahl berücksichtigt neue Treffer, Abrufdauer, Fehleranteil und die Priorität der Quellen. Die Mindestanzahl geforderter Quellen bleibt erhalten.');
    const description=add(panel,'pre',JSON.stringify(c.weights,null,2));
    button(panel,'Künstlerprofil speichern',async()=>{
      if(auto.checked&&!window.confirm('Eindeutige Künstlernamen aus einzelnen Abrufen künftig automatisch an '+source.value+' senden?'))return;
      const file=weights.files?.[0];if(file&&file.size>65536)throw Error('Gewichtungsdatei zu groß.');
      const profile={source:source.value,auto:auto.checked,consent:auto.checked,custom:endpoint.value,
        adaptive:adaptive.checked,weights:file?JSON.parse(await file.text()):data.proxy.weights,reset:reset.checked,
        quantity:Number(count.value),timeout:Number(secs.value),cache_hours:Number(hours.value),cache_dir:folder.value};
      data.proxy=await call('proxy_save',profile);
      description.textContent=JSON.stringify(data.proxy.weights,null,2);weights.value='';reset.checked=false;
      note(panel,'Künstlerprofil gespeichert.');
    });
    const name=field(panel,'Künstlername'), artists=block(panel);
    button(panel,'Mit gespeichertem Profil suchen',async()=>{
      if(!window.confirm('Künstlernamen bei '+data.proxy.source+' abfragen?'))return;
      artists.replaceChildren();proxyRows(artists,await call('proxy_artist',{query:name.value,consent:true}));
    });
  }
  const compare=add(section,'details','','podcast-settings');
  add(compare,'summary','Albumkataloge vergleichen');
  note(compare,'Vergleicht gleich benannte Alben des eingegebenen Künstlers. Mehrere Ausgaben im selben Katalog bleiben zur Prüfung markiert. Alle Einzelheiten sind Vorschläge.');
  const grouped=block(compare,'schedule-fields');
  const creator=field(grouped,'Künstlername'),first=field(grouped,'Höchstens so viele Alben (1–25)',15);
  const agree=field(grouped,'Mindestanzahl übereinstimmender Quellen',1);
  const dynamic=field(grouped,'Bei drei übereinstimmenden Quellen mindestens zwei Belege für weitere Alben verlangen');dynamic.type='checkbox';
  const picks=['deezer','discogs','lastfm'].map(k=>{
    const f=field(grouped,data.sources[k]?.title||k);f.type='checkbox';return [k,f];
  });
  const result=block(compare);
  button(compare,'Ausgewählte Kataloge vergleichen',async()=>{
    const sources=picks.filter(([,f])=>f.checked).map(([k])=>k);
    if(!sources.length||!window.confirm('Künstlernamen bei '+sources.join(', ')+' abfragen?'))return;
    const r=await call('compare_albums',{artist:creator.value,limit:Number(first.value),minimum:Number(agree.value),dynamic:dynamic.checked,sources,consent:true});
    result.replaceChildren();
    note(result,r.rows.length+' von '+r.total+' Alben · Reihenfolge '+r.sources.join(', ')+' · mindestens '+r.minimum+' Belege');
    for(const n of r.notes)note(result,n);
    for(const row of r.rows){
      const album=block(result);
      add(album,'strong',row.title);
      note(album,row.providers.map((k,i)=>k+' '+row.refs[i]).join(' · ')+(row.ambiguous?' · mehrere Ausgaben möglich':''));
      if(data.enabled)button(album,'In Lidarr prüfen',()=>lookup(result,row));
    }
  });
  const source=field(section,'Katalogquelle','lastfm',Object.fromEntries(Object.entries(data.sources).map(([k,s])=>[k,s.title])));
  source.setAttribute('data-catalogue-source','');
  const box=block(section);
  function editor(){
    box.replaceChildren();
    const key=source.value, cfg=data.sources[key];
    if(!cfg)return;
    const grid=block(box,'schedule-fields');
    const url=field(grid,'Dienstadresse',cfg.url);url.disabled=cfg.fixed;
    const token=field(grid,cfg.secret?'Schlüssel hinterlegt · leer lassen zum Behalten':'Schlüssel oder Token');
    token.type='password';token.autocomplete='new-password';
    const scope=cfg.scopeLabel?field(grid,cfg.scopeLabel,cfg.scope):null;
    const profile={};
    const timeout=field(grid,'Lesezeitlimit je Suchanfrage in Sekunden (1–90)',cfg.options?.read_timeout??20);
    timeout.type='number';timeout.min=1;timeout.max=90;
    if(cfg.options?.read_timeout!=null)profile.read_timeout=timeout;
    timeout.onchange=()=>{profile.read_timeout=timeout;};
    if(['lastfm','deezer','discogs'].includes(key)){
      profile.user_agent=field(grid,'Client-Kennung (Name/Version)',cfg.options?.user_agent||'Books-and-Audio/0.1');
      profile.cache_dir=field(grid,'Optionaler NVMe-Ordner unter discovery-cache',cfg.options?.cache_dir||'');
      profile.storage=field(grid,'Metadaten für die Suche zwischenspeichern',cfg.options?.storage||'off',{off:'Aus',memory:'Arbeitsspeicher',nvme:'NVMe'});
      for(const [name,title,value] of [
        ['first_page','Startseite (1–1000)',1],['page_size','Ergebnisse pro Seite (1–50)',50],
        ['cache_hours','Gültigkeit in Stunden (1–720)',12],['priority','Priorität beim Vergleich (0 zuerst, 50 zuletzt)',25]
      ]){
        profile[name]=field(grid,title,cfg.options?.[name]??value);
        profile[name].type='number';
      }
      note(box,'Die Seitenwahl gilt für Kataloge mit Seitensteuerung. Der Cache enthält bis zu 32 Abfragen. Geplante Listen fragen stets direkt beim Anbieter an.');
    }
    if(key==='streamrip'||key==='lucida'){
      const opts=cfg.options||{};
      if(key==='streamrip'){
        token.parentElement.hidden=true;
        note(box,'Deezer ist frei durchsuchbar. Für andere Kataloge werden die jeweiligen eigenen Zugänge benötigt. Aktive Zugänge · '+(opts.linked?.join(', ')||'keine'));
        profile.host_runtime=field(grid,'Vom Host bereitgestellte Python-Umgebung für die Metadatenauswertung verwenden');
        profile.host_runtime.type='checkbox';profile.host_runtime.checked=Boolean(opts.host_runtime);
        note(box,'Optional den freigegebenen Installationspfad im Stack als BA_STREAMRIP_VENV hinterlegen. Die interne Auswertung bleibt standardmäßig aktiv.');
        profile.region=field(grid,'Tidal-Ländercode',opts.region||'DE');
        profile.app_id=field(grid,'Qobuz-App-ID',opts.app_id||'');
        for(const provider of ['soundcloud','tidal','qobuz']){
          const f=field(grid,'Zugriffstoken · '+provider);f.type='password';f.autocomplete='new-password';profile[provider+'_access']=f;
        }
        profile.forget_access=field(grid,'Nicht erneut eingegebene Zugriffstoken löschen');profile.forget_access.type='checkbox';
      }else{
        profile.priority_order=field(grid,'Reihenfolge der Standardabfrage',opts.priority_order||'deezer');
        profile.countries=field(grid,'Optionale Länderreihenfolge, z. B. DE,AT',opts.countries||'');
        note(box,'Kataloge durch Kommas trennen · deezer, qobuz, tidal, amazon, soundcloud, yandex');
      }
      profile.quality=field(grid,'Anforderung an freigegebene Originale',opts.quality||0,{0:'Original',1:'FLAC 16 Bit / 44,1 kHz',2:'FLAC 24 Bit / 96 kHz',3:'FLAC 24 Bit / 192 kHz'});
      profile.ban=field(grid,'Titel, Namen oder IDs sperren, durch Kommas getrennt',opts.ban||'');
      for(const [name,title,def] of [['year_delta','Toleranz in Jahren',0],['tracks_delta','Toleranz der Titelanzahl',0],
        ['max_hits','Trefferobergrenze',25],...(key==='lucida'?[['attempts','Maximale Abfragen bei der Zuordnung',6]]:[])]){
        const f=field(grid,title,opts[name]??def);f.type='number';profile[name]=f;
      }
    }
    if(key==='dabmusic'){
      profile.user=field(grid,'DAB-E-Mail (optional, dann Passwort als Schlüssel unter HTTPS)',cfg.options?.user||'');
    }
    if(key==='subsonic'){
      profile.auth=field(grid,'Anmeldung',cfg.options?.auth||'api',{api:'API-Schlüssel',token:'Passwort-Token',password:'Passwort'});
      profile.user=field(grid,'Benutzername für Passwortanmeldung',cfg.options?.user||'');
      note(box,'Passwort nur als Schlüssel über HTTPS eintragen. Bei einem Anmeldewechsel erneut eingeben.');
    }
    if(key==='spotify'){
      for(const [name,title,min,max,def] of [
        ['spotify_limit','Maximale Suchtreffer je Abfrage',1,50,20],
        ['spotify_attempts','Zuordnungsversuche je Album',1,20,7],
        ['spotify_tracks','Abweichung der Titelanzahl in Prozent',0,50,20],
        ['spotify_years','Abweichung in Jahren',0,50,2]]){
        const f=field(grid,title+' ('+min+'–'+max+')',cfg.options?.[name]??def);f.type='number';f.min=min;f.max=max;profile[name]=f;
      }
      profile.spotify_fuzzy=field(grid,'Ähnliche Namen bei der Playlist-Zuordnung berücksichtigen');
      profile.spotify_fuzzy.type='checkbox';profile.spotify_fuzzy.checked=cfg.options?.spotify_fuzzy??true;
      profile.client=field(grid,'Eigene Client-ID (optional)',cfg.options?.client||'');
      note(box,'Mit eigener Client-ID das App-Geheimnis als Schlüssel eintragen. Für persönliche Playlists ein Nutzertoken verwenden und die Client-ID leer lassen.');
    }
    if(['sonarr','radarr'].includes(key)){
      profile.cache_dir=field(grid,'Optionaler NVMe-Ordner unter discovery-cache',cfg.options?.cache_dir||'');
      profile.cache_hours=field(grid,'Soundtrack-Treffer aufbewahren (0–720 Stunden)',cfg.options?.cache_hours??24);profile.cache_hours.type='number';
      profile.include=field(grid,'Soundtracks nach Tag-IDs filtern',cfg.options?.include||'');
      profile.monitored=field(grid,'Nur überwachte Werke');profile.monitored.type='checkbox';profile.monitored.checked=cfg.options?.monitored===true;
    }
    if(key==='listenbrainz')note(box,'Bis zu vier Playlist-MBIDs durch Kommas trennen. Für Jams oder Exploration den Nutzernamen eingeben.');
    const extra=()=>Object.fromEntries(Object.entries(profile).map(([k,v])=>[k,v.type==='checkbox'?v.checked:(k==='quality'||v.type==='number')?Number(v.value):v.value]));
    const actions=bar(box);
    const revision=cfg.profile_revision?{profile_revision:cfg.profile_revision}:{};
    const update=async params=>{
      if(source.disabled)return;
      const controls=[...box.querySelectorAll('button:enabled,input:enabled,select:enabled')];
      const disable=flag=>{source.disabled=flag;for(const c of controls)c.disabled=flag;};
      disable(true);
      try{
        const response=params?await call('save',{source:key,...revision,...params}):await call('list');
        if(!response?.sources?.[key])throw Error('Quelle neu laden.');
        data=response;
        token.value='';
        editor();
        note(box,params?(params.forget?'Verbindung entfernt.':'Quelle gespeichert.'):'Gespeicherter Stand geladen.');
      }finally{disable(false);}
    };
    button(actions,'Gespeicherten Stand neu laden',async()=>{
      if(window.confirm('Lokale Eingaben und Suchergebnisse für diese Quelle verwerfen und den gespeicherten Stand laden?'))
        await update();
    });
    if(openAccounts&&['streamrip','web','youtube'].includes(key)){
      button(actions,'Katalogzugänge öffnen',openAccounts);
      note(box,'Nach dem Anmelden kannst du hier den gespeicherten Stand neu laden.');
    }
    button(actions,'Quelle speichern',async()=>{
      const changed=cfg.configured&&(url.value!==cfg.url||(scope?.value||'')!==cfg.scope||token.value||
        Object.entries(extra()).some(([k,v])=>cfg.options?.[k]!==v));
      if(changed&&!window.confirm('Bei einem Verbindungswechsel werden gespeicherte Abfragen und offene Vorschläge dieser Quelle entfernt. Fortfahren?'))return;
      await update({url:url.value,key:token.value,scope:scope?.value||'',...extra()});
      if(changed)showWatch(await call('lists_list'));
    });
    if(!cfg.configured)return;
    button(actions,'Verbindung entfernen',async()=>{
      if(!window.confirm('Verbindung, Schlüssel, gespeicherte Abfragen und offene Vorschläge für '+cfg.title+' entfernen?'))return;
      await update({forget:true});showWatch(await call('lists_list'));
    },'quiet danger');
    if(!data.recommendations){note(box,'Zuerst Empfehlungen in den Musikregeln aktivieren.');return;}
    const search=block(box,'schedule-fields');
    const mode=Object.keys(cfg.modes).length>1?field(search,'Abfrage','default',cfg.modes):null;
    const query=field(search,mode?'Suchbegriff oder Kennung':cfg.hint), limit=field(search,'Ergebnisse (1–50)','20');
    const checks={};
    if(key==='streamrip'||key==='lucida')for(const [k,title] of [['year','Jahr (optional)'],['tracks','Albumumfang (optional)']]){
      checks[k]=field(search,title);checks[k].type='number';
    }
    const times=key==='lastfm'?{overall:'Gesamt', '7day':'7 Tage','1month':'1 Monat','3month':'3 Monate','6month':'6 Monate','12month':'12 Monate'}:
      key==='listenbrainz'?{overall:'Gesamt',this_week:'Diese Woche',this_month:'Dieser Monat',this_year:'Dieses Jahr'}:null;
    const period=times?field(search,'Zeitraum','overall',times):null;
    if(period)period.parentElement.hidden=true;
    if(mode)mode.onchange=()=>{query.value='';out.replaceChildren();
      if(period)period.parentElement.hidden=!mode.value.startsWith('top_')&&!['artists','releases','release-groups'].includes(mode.value);};
    if(key==='spotify')note(box,'Die Spotify-Suche lädt bis zur eingestellten Obergrenze in Zehnergruppen. Zum Vergleich eines Albums mit Playlists eine YouTube-Verbindung einrichten.');
    limit.type='number';limit.min=1;limit.max=50;
    if(data.enabled&&['lastfm','listenbrainz','spotify','youtube','subsonic','deezer','radarr','sonarr','plex','jellyfin','tautulli','invidious','streamrip','lucida','triple','dabmusic','discogs'].includes(key)){
      const opt=add(box,'details','','podcast-settings');
      add(opt,'summary','Diese Abfrage regelmäßig ausführen');
      const hours=field(opt,'Intervall in Stunden',24);hours.type='number';hours.min=1;hours.max=8760;
      const ttl=field(opt,'Bekannte IDs bei Inaktivität so viele Tage behalten (0 = nur Mengenlimit)',0);
      ttl.type='number';ttl.min=0;ttl.max=3650;
      const skip=field(opt,'Unveränderte Listen während der Cachefrist nicht abfragen');skip.type='checkbox';
      const days=field(opt,'Cachefrist in Tagen (1–365)',7);days.type='number';
      const folder=field(opt,'Optionaler NVMe-Ordner unter discovery-cache');
      let perSeed,resolve;
      if(key==='lastfm'){
        perSeed=field(opt,'Ähnliche Einträge je Top-Treffer (0–10, bei bis zu zwölf Ausgangstreffern)',0);perSeed.type='number';
      }
      if(key==='listenbrainz'){
        resolve=field(opt,'Bei kollaborativen Empfehlungen Aufnahme-IDs zur Auflösung an MusicBrainz senden');resolve.type='checkbox';
        note(opt,'Kollaborative Empfehlungen erlauben in geplanten Abrufen bis zu 100 Einträge.');
      }
      const musicOnly=field(opt,'Bekannte reine Videokanäle ausblenden');musicOnly.type='checkbox';musicOnly.checked=true;
      button(opt,'Abfrage vormerken',async()=>{
        if(!window.confirm('„'+query.value+'“ regelmäßig an '+cfg.title+' senden und nur Vorschläge sammeln?'))return;
        showWatch(await call('lists_save',{source:key,query:query.value,mode:mode?.value||'default',
          period:period?.value||'overall',limit:Number(limit.value),hours:Number(hours.value),
          cache_dir:folder.value,cache_days:Number(days.value),skip:skip.checked,per_seed:Number(perSeed?.value||0),resolve:!!resolve?.checked,
          retention_days:Number(ttl.value),music_only:musicOnly.checked,consent:true}));
        watch.open=true;note(opt,'Gespeichert unter „Neue Einträge aus gespeicherten Abfragen“.');
      });
    }
    const submit=bar(box),out=block(box);
    button(submit,cfg.title+' abrufen',async()=>{
      out.replaceChildren();
      results(out,await call('fetch',{source:key,...Object.fromEntries(Object.entries(checks).map(([k,f])=>[k,Number(f.value)])),query:query.value,mode:mode?.value||'default',period:period?.value||'overall',limit:Number(limit.value)}),key);
    },'primary');
  }
  const draft74=window.BAhub74?.take('source',source);
  if(draft74&&Object.hasOwn(data.sources,draft74.kind))source.value=draft74.kind;
  source.onchange=editor;editor();
  if(draft74?.url&&source.value===draft74.kind){
    const cfg=data.sources[source.value];
    if(!cfg.fixed&&!cfg.secret&&!cfg.url)box.querySelector('input').value=draft74.url;
  }
};
