/* These panes load only local configuration at render time. The music store owns the entire workflow. */
window.BAcare23 = async function(root, call) {
  'use strict';
  const run=(action,p={})=>call('cleanup_care_'+action,p);
  const el=(p,tag,text='',cls='')=>{
    const f=document.createElement(tag);f.textContent=text;f.className=cls;p.append(f);return f;
  };
  const div=(p,cls='')=>el(p,'div','',cls);
  const info=(p,text)=>el(p,'p',text,'help');
  const panel=(p,title,style='podcast-settings')=>{
    const box=el(p,'details','',style);el(box,'summary',title);return box;
  };
  const button=(p,title,action)=>{
    const b=el(p,'button',title,'secondary');b.type='button';
    b.onclick=async()=>{
      if(b.disabled)return;
      b.disabled=true;
      try{await action();}
      catch(e){el(p,'p',e?.message||'Aufruf fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  };
  const field=(p,label,val='',type='text')=>{
    const f=el(el(p,'label',label),'input'); f.type=type;
    if(type==='checkbox')f.checked=!!val;else f.value=val;
    if(type==='password')f.autocomplete='new-password';
    return f;
  };
  const choose=(p,label,options)=>{
    const f=el(el(p,'label',label),'select');
    for(const [k,v] of Object.entries(options))el(f,'option',v).value=k;
    return f;
  };
  const labels={total:'Gesamt',completed:'Erledigt',failed:'Fehler',queued:'Wartend',executing:'In Arbeit',
    finished:'Fertig',recovered:'Erholt',grabbed:'Geladen',scheduled:'Geplant',enabled:'Aktiv',type:'Typ',
    newScore:'Neuer Wert',previousScore:'Vorher',cutoffScore:'Ziel',isDryRun:'Test',isHealthy:'Erreichbar',
    title:'Titel',timestamp:'Zeit',latestStrikeAt:'Letzter Treffer',totalStrikes:'Treffer',isRemoved:'Entfernt',
    name:'Name',section:'Bereich',state:'Status',version:'Version',artist:'Interpret',album:'Album',year:'Jahr',
    mode:'Modus',auto_threshold:'Automatikschwelle',albums:'Alben',artists:'Interpreten',items:'Titel',
    size:'Bytes',runtime:'Laufzeit',terminal:'Terminal',readonly:'Nur Lesen',duplicate:'Dubletten',
    tracks:'Titel',source:'Quelle',duplicates:'Dubletten',similarity:'Ähnlichkeit in %',date:'Datum',count:'Anzahl',
    reason:'Grund',minSpeed:'Mindesttempo',maxStrikes:'Grenzwert',patterns:'Muster',cronExpression:'Zeitplan'};
  const show=(p,row)=>info(p,Object.entries(row).filter(([k,v])=>k!=='id'&&v!=null&&v!=='')
    .map(([k,v])=>(labels[k]||k)+' '+(v===true?'Ja':v===false?'Nein':v)).join(' · ')||'Keine Angaben');
  const list=(p,rows)=>{
    if(!rows.length)info(p,'Keine Einträge');
    for(const row of rows)show(p,row);
  };
  function local(p,s){
    const box=panel(p,'Lokale Prüfregeln und Dateimuster'), rules=s.rules;
    info(box,'Ergänzt die Warteschlangenprüfung für Musik. Die Ausnahmen gelten für Hinweise und ändern keine Downloadaufträge. Ein Treffer löscht keine Datei.');
    const form=div(box,'schedule-fields'), inputs={};
    for(const [key,title] of Object.entries({speed:'Mindesttempo in KiB/s · 0 schaltet ab',lower:'Ab Fortschritt in %',upper:'Bis unter %'}))
      inputs[key]=field(form,title,rules[key],'number');
    for(const [key,title] of Object.entries({metadata:'Fehlende Download-Metadaten melden',community:'Cleanuparr-Muster für Musik verwenden',private:'Private Torrents ausnehmen'}))
      inputs[key]=field(form,title,rules[key],'checkbox');
    for(const [key,title] of Object.entries({hashes:'Ausgenommene Download-IDs',tags:'Ausgenommene Tags',trackers:'Ausgenommene Tracker · Hostnamen mit *'}))
      inputs[key]=field(form,title,rules[key].join(', '));
    info(box,'Ausnahmen mit Kommas trennen. Tags, Tracker und Privatstatus wirken nur, wenn der Client sie liefert. Beim Speichern beginnen die lokalen Zähler neu.');
    button(box,'Prüfregeln speichern',async()=>{
      const values={};
      for(const [k,f] of Object.entries(inputs))values[k]=f.type==='checkbox'?f.checked:f.type==='number'?
        Number(f.value):f.value.split(',').map(x=>x.trim()).filter(Boolean);
      await run('rules',values);info(box,'Regeln gespeichert.');
    });
    const sample=field(box,'Beispiel für einen Dateinamen','Lied.flac'), out=div(box);
    button(box,'Muster vergleichen',async()=>{
      const result=await run('test',{name:sample.value});out.replaceChildren();
      for(const [name,hit] of Object.entries(result.hits))info(out,name+' · '+(hit?'gesperrt':'erlaubt'));
      info(out,'Musikprofil bei aktivierter Liste · '+(result.music?'Hinweis':'kein Hinweis'));
    });
    info(box,'Das Musikprofil nimmt Musik und Begleitdateien von der freizügigen Sperrliste aus. Individuelle Regeln bleiben wirksam.');
  }
  function uploads(box,cfg){
    const pane=panel(box,'Mehrere Aufnahmen hochladen und prüfen');
    info(pane,'Bis zu 20 MP3- oder FLAC-Dateien auswählen oder hier ablegen. Die Prüfung erstellt einzelne Arbeitskopien. Beets liest die Kopien auf diesem Server ein.');
    const picker=field(pane,'Dateien auswählen','','file'), status=info(pane,'');
    const folder=field(pane,'Eingangsordner auf der NVMe, z. B. Uploads/Klassik','Uploads');
    const resume=field(pane,'Unterbrochene Uploads nach vollständigem Vergleich fortsetzen',true,'checkbox');
    const progress=el(pane,'progress');progress.max=1;progress.value=0;
    progress.setAttribute('aria-label','Gesamtfortschritt');
    picker.multiple=true;picker.accept='.mp3,.flac';
    let files=[],busy=false,cancelled=false;
    function select(batch){
      if(busy)return;
      files=Array.from(batch);
      status.textContent=files.map(f=>f.name).join(' · ');
    }
    picker.onchange=()=>select(picker.files);
    pane.ondragover=e=>e.preventDefault();
    pane.ondrop=e=>{e.preventDefault();select(e.dataTransfer.files);};
    button(pane,'Auf die NVMe laden und prüfen',async()=>{
      if(!files.length||files.length>20||files.some(f=>!f.size||!/[.](mp3|flac)$/i.test(f.name)))
        throw new Error('Eine bis zwanzig MP3- oder FLAC-Dateien auswählen.');
      if(!confirm(files.length+' Dateien auf den Books & Audio-Server laden und dort prüfen?'))return;
      busy=true;picker.disabled=folder.disabled=true;cancelled=false;
      try{
        const total=files.reduce((sum,f)=>sum+f.size,0);
        progress.max=total;progress.value=0;
        let completed=0,transferred=0;
        while(files.length&&!cancelled){
          const file=files[0], meta={name:file.name,size:file.size,folder:folder.value.trim()};
          let entry=resume.checked?await plus('inbox_resume',meta):null;
          if(!entry?.id)entry=await plus('inbox_start',meta);
          let offset=0;
          if(entry.bytes){
            const saved=await run('resume',{id:entry.id,...meta});
            while(offset<saved.bytes&&!cancelled){
              const chunk=new Uint8Array(await file.slice(offset,Math.min(saved.bytes,offset+45000)).arrayBuffer());
              const check=await run('resume',{id:entry.id,...meta,offset,chunk:btoa(String.fromCharCode(...chunk))});
              if(check.verified!==offset+chunk.length||check.bytes!==saved.bytes)throw Error('Upload hat sich verändert.');
              offset=check.verified;
              status.textContent=file.name+' · Gespeicherte Abschnitte prüfen · '+Math.floor(100*offset/saved.bytes)+' %';
            }
            progress.value=transferred+offset;
          }
          while(offset<file.size&&!cancelled){
            const chunk=new Uint8Array(await file.slice(offset,offset+45000).arrayBuffer());
            const response=await call('metadata_chunk',{id:entry.id,offset,chunk:btoa(String.fromCharCode(...chunk))});
            if(response.bytes!==offset+chunk.length)throw new Error('Übertragung unklar. Arbeitskopien prüfen.');
            offset=response.bytes;status.textContent=file.name+' · '+Math.floor(100*offset/file.size)+' %';
            progress.value=transferred+offset;
          }
          if(cancelled)break;
          files.shift();status.textContent=file.name+' · Tonprüfung';
          await call('metadata_inspect',{id:entry.id});completed++;transferred+=file.size;
        }
        status.textContent=completed+' Dateien geprüft.'+(cancelled?' Angehalten. Unvollständige Kopien unter „Arbeitskopien anzeigen“ prüfen.':'');
      }finally{busy=false;picker.disabled=folder.disabled=false;}
    });
    button(pane,'Anhalten',()=>{cancelled=true;});
  }
  function changes(p){
    const box=panel(p,'Verlauf der Warteschlangenprüfung');
    const period=choose(box,'Zeitraum',{'24':'24 Stunden','168':'7 Tage','720':'30 Tage'});
    const query=field(box,'Titel, Status oder Ursache');
    const out=div(box);
    info(box,'Die lokale Datenbank behält die letzten 1.000 Übergänge und Treffer bis zur Meldeschwelle.');
    async function page(index){
      const d=await run('report',{hours:Number(period.value),query:query.value,page:index});
      out.replaceChildren();
      info(out,d.total+' Ereignisse');
      if(d.total){show(out,d.states);show(out,d.reasons);}
      for(const row of d.rows){
        const line=div(out,'record');
        info(line,new Date(row.at*1000).toLocaleString('de-DE')+' · '+row.title+' · '+row.reason+' · '+row.status+' · '+row.count);
        button(line,'Auftragsverlauf',async()=>{
          const data=await run('history',{id:row.id});
          list(line,data.rows.map(r=>({Zeit:new Date(r.at*1000).toLocaleString('de-DE'),Status:r.status,reason:r.reason})));
        });
      }
      if(index>1)button(out,'Zurück',()=>page(index-1));
      if(d.more)button(out,'Weitere Ereignisse',()=>page(index+1));
    }
    button(box,'Verlauf laden',()=>page(1));
  }
  function arr(p){
    const box=panel(p,'Mehrere Arr-Warteschlangen prüfen');
    info(box,'Prüfe bis zu acht Profile nacheinander. Nur die angegebene Kategorie wird ausgewertet. Gleichlautende Download-Kennungen und identische Ausgabepfade werden separat gezählt. Diese Prüfung ändert keine Aufträge.');
    const content=div(box);
    let active=false,stop=false;
    function results(out,d){
      out.replaceChildren();
      info(out,d.total+' Profile geprüft · '+new Date(d.at*1000).toLocaleString('de-DE'));
      if(d.partial)info(out,'Teilprüfung. Mindestens eine Abfrage ist fehlgeschlagen. Die Zähler des letzten vollständigen Durchlaufs bleiben erhalten.');
      const causes={alerts:'Meldeschwelle erreicht',hits:'Mit Hinweis',collision:'Mehrdeutige Einträge',
        unknown:'Zuordnung offen',protected:'Geschützt',excluded:'Ausnahme',other:'Andere Kategorie'};
      for(const row of d.results){
        const group=panel(out,row.title+' · '+row.category+' · '+(row.error?'Prüfung offen':row.inspected+' von '+row.total+' ausgewertet'));
        if(row.error){info(group,row.error);continue;}
        if(row.duplicate)info(group,'Dasselbe Ziel ist mehrfach ausgewählt. Bitte nur ein Profil dieser Instanz wählen.');
        const counts=Object.entries(row.counts).filter(([,n])=>n).map(([k,n])=>n+' '+(causes[k]||k));
        if(counts.length)info(group,counts.join(' · '));
        if(row.inspected>row.rows.length)info(group,'Die ersten 100 Ergebnisse werden angezeigt, auffällige Einträge zuerst.');
        for(const entry of row.rows){
          const rec=div(group,'record');
          const parts=[entry.title,entry.status];
          if(entry.progress!=null)parts.push(entry.progress.toLocaleString('de-DE')+' %');
          if(entry.eta!=null)parts.push(Math.ceil(entry.eta/60)+' Min. verbleibend');
          if(entry.speed!=null)parts.push(entry.speed.toLocaleString('de-DE')+' KiB/s');
          info(rec,parts.join(' · '));
          if(entry.flags.length)info(rec,entry.flags.join(' · ')+' · Trefferfolge '+entry.strikes+(entry.alert?' · Meldeschwelle erreicht':''));
          if(!entry.fresh)info(rec,'Noch innerhalb des Messintervalls. Keine zusätzliche Stimme.');
        }
      }
    }
    async function load(){
      if(active)return;
      const d=await run('arr_sources');
      content.replaceChildren();
      if(!d.sources.length){
        info(content,'Richte zuerst ein Profil unter „Bibliothekspflege und Speicherprognosen“ ein oder aktiviere den Musikimport.');
        return;
      }
      info(content,'Wähle die genaue Kategorie aus dem Downloadclient. Der Mindestabstand für neue Zählerstände beträgt '+d.interval+' Sekunden.');
      const selections=d.sources.map(item=>{
        const line=div(content,'schedule-fields');
        const selected=field(line,item.title,false,'checkbox');
        const cat=field(line,'Kategorie für '+item.title,item.category);
        cat.readOnly=item.id==='music/lidarr';
        return {id:item.id,selected,cat};
      });
      const controls=div(content,'card-actions'),out=div(content);
      async function sweep(existing){
        if(active)return;
        const selection=selections.filter(x=>x.selected.checked).map(x=>({id:x.id,category:x.cat.value.trim()}));
        if(!existing&&(!selection.length||selection.length>8||selection.some(v=>!v.category)))
          throw new Error('Ein bis acht Profile mit Kategorie auswählen.');
        active=true;stop=false;reload.disabled=true;
        out.replaceChildren();
        let step=existing;
        try{
          if(!step)step=await run('arr_start',{selection,revision:d.revision});
          const status=info(out,'');status.setAttribute('role','status');
          const progress=el(out,'progress');progress.max=step.total;
          button(out,'Nach diesem Profil anhalten',async()=>{stop=true;});
          while(!step.done){
            if(stop){
              await run('arr_cancel',{token:step.token});
              out.replaceChildren();info(out,'Prüfung beendet. Die vorherigen Zähler bleiben erhalten.');
              return;
            }
            progress.value=step.index;
            status.textContent=(step.index+1)+' von '+step.total+' · '+step.current;
            step=await run('arr_step',{token:step.token,index:step.index});
          }
          results(out,step);
        }catch(e){
          out.replaceChildren();
          info(out,'Prüfung unterbrochen. Profile neu laden, um einen offenen Durchlauf fortzusetzen.');
          throw e;
        }finally{active=false;reload.disabled=false;}
      }
      if(d.pending){
        info(content,'Offener Durchlauf · '+d.pending.index+' von '+d.pending.total+' geprüft');
        button(controls,'Prüfung fortsetzen',async()=>{await sweep(d.pending);controls.replaceChildren();});
        button(controls,'Offenen Durchlauf verwerfen',async()=>{
          if(active)return;
          await run('arr_cancel',{token:d.pending.token});await load();
        });
      }else button(controls,'Gewählte Warteschlangen prüfen',()=>sweep(null));
    }
    const reload=button(box,'Arr-Profile laden',load);
  }
  function cross(p,s){
    const box=panel(p,'Cross-Seed und mehrfach belegte Ziele');
    if(!s.peers?.length){
      info(box,'Hinterlege zuerst ein Torrent- oder aMule-Profil in den Downloadclients.');
      return;
    }
    info(box,'Wähle bis zu acht Profile. Die Prüfung umfasst alle Kategorien und vergleicht Kennungen und Ziele relativ zu den eingestellten Downloadordnern. Gleiche Kennungen allein belegen keine gemeinsamen Dateien.');
    const names=s.peers.map((name,i)=>[name,field(box,name,i<8,'checkbox')]);
    const physical=field(box,'Auch Hardlinks im Eingang prüfen (bis zu 2.048 Dateisystemeinträge)',false,'checkbox');
    const out=div(box);
    button(box,'Belegung vergleichen',async()=>{
      const profiles=names.filter(([,input])=>input.checked).map(([name])=>name);
      out.replaceChildren();
      const d=await run('cross',{profiles,physical:physical.checked});
      info(out,d.total+' Übertragungen · '+d.hits+' Überschneidungen · '+d.scanned+' Dateisystemeinträge geprüft');
      if(d.partial)info(out,'Prüfung unvollständig. Mindestens eine Kennung, Liste oder Pfadzuordnung konnte nicht vollständig geprüft werden.');
      if(d.hits>100)info(out,'Die ersten 100 Überschneidungen werden angezeigt.');
      for(const row of d.rows){
        const group=div(out,'record');info(group,row.reason+' · '+row.count+' Übertragungen');
        for(const entry of row.entries)info(group,entry.profile+' · '+entry.name);
        if(row.count>row.entries.length)info(group,'Weitere Übertragungen in dieser Gruppe vorhanden.');
      }
    });
  }
  function seed(p,s){
    const box=panel(p,'Seedregeln pro Downloadclient');
    info(box,'rTorrent und aMule stellen nur Prüfdaten bereit. Bei aMule sind maximal acht Detailabfragen pro Prüfung vorgesehen. Die Freigabedauer entspricht der Zeit seit Abschluss oder Freigabe und kann Pausen enthalten.');
    if(!s.torrents.length){
      info(box,'Hinterlege zuerst ein Torrent-Profil mit eigener Musikkategorie in den Downloadclients.');
      return;
    }
    const client=choose(box,'Torrent-Profil',Object.fromEntries(s.torrents.map(name=>[name,name])));
    const out=div(box);
    client.onchange=()=>out.replaceChildren();
    button(box,'Dateien des Clients prüfen',async()=>{
      const name=client.value,result=await run('manifest',{name});
      if(client.value!==name)return;
      out.replaceChildren();
      info(out,result.total+' Übertragungen · Die ersten 200 Ergebnisse');
      if(result.unresolved)info(out,result.unresolved+' Einträge ohne gesicherte Pfad- oder Kategorieangabe.');
      for(const {ticket,...item} of result.rows){
        const line=div(out,'record');show(line,item);
        if(!ticket)continue;
        const findings=div(line);
        button(line,'Dateimuster vergleichen',async()=>{
          const d=await run('manifest',{name,ticket});findings.replaceChildren();
          info(findings,d.hits+' Treffer bei '+d.count+' Einträgen · Es wird nichts gelöscht.');
          for(const row of d.rows)show(findings,row);
        });
      }
    });
    async function draw(name,data){
      if(client.value!==name)return;
      out.replaceChildren();
      info(out,name+' · '+data.category+' · Niedrigste Prioritätszahl zuerst. Der Wert −1 schaltet eine optionale Grenze ab.');
      const form=div(out,'schedule-fields'), inputs={};
      const titles={rule:'Regelname',priority:'Priorität',minSeedTime:'Mindestzeit in Stunden',maxSeedTime:'Höchstzeit in Stunden',
        maxRatio:'Zielverhältnis',minSeeders:'Mindestens verfügbare Seeder',maxInactiveDays:'Mindestens inaktive Tage',
        categories:'Kategorien',trackerPatterns:'Tracker-Endungen',tagsAny:'Mindestens eines dieser Tags',tagsAll:'Alle diese Tags'};
      const defaults={rule:'',priority:data.rules.length+1,minSeedTime:24,maxSeedTime:-1,maxRatio:2,minSeeders:0,maxInactiveDays:-1,
        categories:data.category,trackerPatterns:'',tagsAny:'',tagsAll:''};
      for(const [k,v] of Object.entries(defaults))inputs[k]=field(form,titles[k],v,typeof v==='number'?'number':'text');
      const privacy=choose(form,'Sichtbarkeit',{Both:'Alle',Public:'Öffentlich',Private:'Privat'});
      info(out,'Listen mit Kommas trennen. Fehlende Angaben führen zur Prüfung. Speichern unter bestehendem Namen ersetzt die Regel.');
      button(out,'Regel speichern',async()=>{
        const values={};
        for(const [k,f] of Object.entries(inputs))values[k]=k==='rule'?f.value.trim():f.type==='number'?
          Number(f.value):f.value.split(',').map(x=>x.trim()).filter(Boolean);
        if(data.rules.some(r=>r.name===values.rule)&&!confirm('Regel „'+values.rule+'“ ersetzen?'))return;
        await draw(name,await run('seed_save',{...values,name,revision:data.revision,privacyType:privacy.value}));
      });
      for(const rule of data.rules){
        const row=div(out,'record');
        info(row,rule.priority+' · '+rule.name+' · '+rule.privacyType+' · '+rule.minSeedTime+' h · Ziel '+rule.maxRatio);
        button(row,'Bearbeiten',()=>{
          inputs.rule.value=rule.name;
          for(const [k,val] of Object.entries(rule))if(inputs[k])inputs[k].value=Array.isArray(val)?val.join(', '):val;
          privacy.value=rule.privacyType;inputs.rule.focus();
        });
        button(row,'Regel entfernen',async()=>{
          if(!confirm('Nur die Regel „'+rule.name+'“ entfernen?'))return;
          await draw(name,await run('seed_drop',{name,rule:rule.name,revision:data.revision}));
        });
      }
      if(!data.rules.length)return;
      const report=div(out);
      button(out,'Aktuelle Übertragungen bewerten',async()=>{
        const d=await run('seeding',{name});report.replaceChildren();
        info(report,d.total+' Übertragungen · '+d.category+' · Die ersten 200 Ergebnisse');
        if(d.unresolved)info(report,d.unresolved+' Einträge ohne gesicherte Pfad- oder Kategorieangabe.');
        for(const {stamp,...entry} of d.rows){
          const row=div(report,'record');show(row,entry);
          if(stamp)button(row,'Seeding pausieren',async()=>{
            if(!confirm('Seeding für „'+entry.name+'“ in '+name+' pausieren? Dateien bleiben erhalten.'))return;
            await run('seed_pause',{name,stamp,token:d.token,confirm:true});
            report.replaceChildren();info(report,'Pause angefordert. Für den aktuellen Status erneut prüfen.');
          });
        }
      });
    }
    button(box,'Regeln laden',async()=>{
      const name=client.value;await draw(name,await run('seed_rules',{name}));
    });
  }
  function stage(p,s){
    const archives=panel(p,'Musikarchiv öffnen');
    info(archives,'ZIP, TAR, RAR und 7z aus dem Downloadordner. Die Titel werden als unabhängige Arbeitskopien für die Audioprüfung bereitgestellt.');
    const archive=field(archives,'Pfad zum Archiv',s.inbox+'/');
    const preview=div(archives);
    button(archives,'Archiv prüfen',async()=>{
      const path=archive.value.trim(), result=await run('beets_archive_offer',{path});
      preview.replaceChildren();
      for(const row of result.files)info(preview,row.name+' · '+(row.size/1048576).toFixed(2)+' MiB');
      button(preview,'Titel in den Arbeitsbereich übernehmen',async()=>{
        if(path!==archive.value.trim())throw Error('Das Archiv hat sich geändert.');
        const answer=await run('beets_archive',{path,proof:result.proof,confirm:true});
        preview.replaceChildren();info(preview,answer.ids.length+' Titel warten auf die Audioprüfung.');
      });
    });
    const box=panel(p,'Albumordner aus dem Eingang prüfen');
    info(box,'Vollständigen Pfad unter '+s.inbox+' angeben. Books & Audio übernimmt ausschließlich stabile MP3- und FLAC-Dateien in die Arbeitswarteschlange. Der Originalordner bleibt erhalten.');
    const path=field(box,'Albumordner',s.inbox+'/');
    const results=div(box);
    button(box,'Ordner prüfen',async()=>{
      const request={path:path.value.trim()}, d=await run('beets_stage_offer',request);
      results.replaceChildren();
      info(results,d.title+' · '+d.files.length+' Dateien · '+(d.size/1048576).toFixed(2)+' MiB');
      for(const name of d.files)info(results,name);
      button(results,'Lokale Prüfung vormerken',async()=>{
        if(request.path!==path.value.trim())throw new Error('Pfad geändert. Erneut prüfen.');
        if(!confirm('Unabhängige Arbeitskopien für '+d.files.length+' Titel anlegen?'))return;
        const data=await run('beets_stage',{...request,token:d.token});
        results.replaceChildren();info(results,data.added+' neue Prüfungen · '+data.pending+' insgesamt offen');
      });
    });
  }
  function album(p,selected){
    const box=panel(p,'Albumzuordnung und Tags vergleichen');
    info(box,'Wähle bis zu 20 geprüfte Arbeitskopien aus. Der Abgleich verwendet dieselbe Ausgabe für alle Titel.');
    const query=field(box,'Interpret im Bestand'), found=div(box);
    const artist=field(box,'Lidarr-Künstler-ID','','number'), album=field(box,'Lidarr-Album-ID','','number');
    button(box,'Im Bestand suchen',async()=>{
      const term=query.value.trim(), result=await run('beets_find',{query:term});
      found.replaceChildren();info(found,result.total+' Künstler');
      for(const row of result.rows)button(found,row.name,async()=>{
        const data=await run('beets_find',{query:term,artist:row.id});
        artist.value=row.id;album.value='';found.replaceChildren();info(found,row.name+' · '+data.total+' Alben');
        for(const a of data.rows)button(found,a.name+' · '+a.year,()=>{
          artist.value=row.id;album.value=a.id;found.replaceChildren();info(found,row.name+' · '+a.name);
        });
      });
    });
    const sessions=panel(box,'Gespeicherte Prüfsitzungen und Importverlauf'),saved=div(sessions);
    async function history(){
      const {rows}=await plus('review_list');saved.replaceChildren();
      if(!rows.length)info(saved,'Noch keine Prüfsitzung gespeichert.');
      for(const row of rows.reverse()){
        const group=panel(saved,row.name+' · '+new Date(row.at*1000).toLocaleString('de-DE')+(row.verified?' · Bestätigt':''));
        const session=row.session,choices=[];
        for(const entry of row.rows){
          const text=entry.name+' → '+entry.track+' · '+entry.state+' '+(entry.reason||'');
          if(entry.state==='open')choices.push([entry.id,field(group,text,true,'checkbox')]);
          else info(group,text);
        }
        const result=div(group);
        if(choices.length)button(group,'Ausgewählte Importziele prüfen',async()=>{
          result.replaceChildren();const approved={};
          for(const [id,pick] of choices){
            if(!pick.checked)continue;
            try{
              const next=await plus('review_preview',{session,id});
              approved[id]=next.revision;info(result,next.artist+' · '+next.album+' · '+next.track+' · '+next.title);
            }catch(e){info(result,e.message||'Die Zuordnung blieb offen.');}
          }
          const count=Object.keys(approved).length;
          if(count)button(result,count+' geprüfte Lücken zum Import vormerken',async()=>{
            if(choices.some(([id,pick])=>!!approved[id]&&!pick.checked))throw Error('Auswahl geändert. Neu prüfen.');
            if(!confirm('Diese '+count+' geprüften Titel über den Musikimport an Lidarr übergeben?'))return;
            await plus('review_submit',{session,approved,confirm:true});await history();
          });
        });
        button(group,'Prüfsitzung entfernen',async()=>{
          if(confirm('Die Prüfsitzung entfernen? Dateien und eingereichte Aufträge bleiben erhalten.')){
            await plus('review_drop',{session,confirm:true});await history();
          }
        });
      }
    }
    button(sessions,'Prüfsitzungen aktualisieren',history);
    const details=div(box);
    button(box,'Auswahl vergleichen',async()=>{
      const request={artist:Number(artist.value),album:Number(album.value),ids:[...selected]};
      const d=await run('beets_compare',request);details.replaceChildren();
      info(details,d.artist+' · '+d.album+' · '+d.tracks+' Titel · '+d.release);
      if(d.missing.length)info(details,'Im Vorschlag fehlen '+d.missing.join(' · '));
      const choices={};
      for(const entry of d.entries){
        if(entry.duplicate){info(details,entry.name+' · Doppelte Aufnahme. Nur eine Kopie auswählen.');continue;}
        if(entry.total>entry.choices.length)info(details,'Die 40 besten von '+entry.total+' Vorschlägen für '+entry.name);
        const options={'':'Überspringen'};
        for(const c of entry.choices)options['t'+c.track]=c.disc+'–'+c.number+' · '+c.title+' · '+c.diff+' ms · '+c.score+' Punkte'+
          (c.exists?' · vorhanden':'')+(c.reasons.length?' · Abweichung bei '+c.reasons.join(', '):'');
        const select=choose(details,entry.name+' · '+entry.title,options);
        select.value=entry.suggested?'t'+entry.suggested:'';
        choices[entry.id]=select;
      }
      const replace=field(details,'Abweichende Angaben auf neuen Arbeitskopien korrigieren',false,'checkbox'), plan=div(details);
      const params=()=>{
        if(Number(artist.value)!==request.artist||Number(album.value)!==request.album||
           request.ids.length!==selected.size||request.ids.some(k=>!selected.has(k)))throw new Error('Auswahl geändert. Neu vergleichen.');
        const mapping={};
        for(const [key,f] of Object.entries(choices))if(f.value)mapping[key]=Number(f.value.slice(1));
        return {...request,reference:d.reference,mapping,replace:replace.checked};
      };
      button(details,'Zuordnung für den Import speichern',async()=>{
        await plus('review_save',params());await history();sessions.open=true;
        info(plan,'In den Prüfsitzungen kannst du die Ziele prüfen und zur Übergabe freigeben.');
      });
      button(details,'Tag-Änderungen anzeigen',async()=>{
        const args=params(), result=await run('beets_plan',args);plan.replaceChildren();
        for(const row of result.changes){
          el(plan,'h4',row.name);
          for(const [k,v] of Object.entries(row.after))info(plan,k+' · '+(row.before[k]||'—')+' → '+v);
        }
        button(plan,'Korrekturen vormerken',async()=>{
          if(JSON.stringify(args)!==JSON.stringify(params()))throw new Error('Auswahl geändert. Vorschau erneut prüfen.');
          if(!confirm('Für '+result.changes.length+' Titel korrigierte Kopien erstellen?'))return;
          const saved=await run('beets_apply',{...args,token:result.token});
          plan.replaceChildren();info(plan,saved.added+' Korrekturen vorgemerkt.');
        });
      });
    });
  }

  let activePlayer;
  function media(line,row){
    const player=panel(line,'Hörprobe und Cover');
    const t=field(player,'Start in Sekunden',0,'number');t.min=0;
    const samples=div(player), art=div(player);
    const bytes=text=>Uint8Array.from(atob(text),ch=>ch.charCodeAt(0));
    button(player,'Bis zu 15 Sekunden laden',async()=>{
      const data=await run('beets_preview',{id:row.id,offset:Number(t.value)});
      samples.replaceChildren();
      const wave=el(samples,'canvas');wave.width=240;wave.height=50;wave.setAttribute('aria-label','Lautstärkeverlauf');
      const g=wave.getContext('2d');g.fillStyle='#3875ce';
      const width=240/data.peaks.length;
      data.peaks.forEach((v,i)=>g.fillRect(i*width,25-v*24,Math.max(1,width-1),Math.max(1,v*48)));
      const raw=bytes(data.pcm), view=new DataView(raw.buffer);
      button(samples,'Abspielen',async()=>{
        if(activePlayer)await activePlayer.close();
        const audio=new (window.AudioContext||window.webkitAudioContext)();
        activePlayer=audio;
        const buffer=audio.createBuffer(1,raw.length/2,data.rate), channel=buffer.getChannelData(0);
        for(let i=0;i<channel.length;i++)channel[i]=view.getInt16(2*i,true)/32768;
        const node=audio.createBufferSource();node.buffer=buffer;node.connect(audio.destination);
        node.onended=()=>{if(activePlayer===audio){activePlayer=null;audio.close();}};
        node.start();
      });
      button(samples,'Stopp',async()=>{
        const current=activePlayer;activePlayer=null;if(current)await current.close();
      });
    });
    button(player,'Cover anzeigen',()=>cover(art,row,0));
  }
  async function cover(art,row,index,valid=()=>true){
    const d=await run('beets_cover',{id:row.id,index});
    if(!valid())return;
    art.replaceChildren();
    const canvas=el(art,'canvas');canvas.width=canvas.height=d.size;
    canvas.setAttribute('aria-label','Cover von '+row.name);
    const bytes=Uint8ClampedArray.from(atob(d.rgba),c=>c.charCodeAt(0));
    canvas.getContext('2d').putImageData(new ImageData(bytes,d.size,d.size),0,0);
    info(art,'Bild '+(index+1)+' von '+d.count);
    if(d.count>1)button(art,'Nächstes Cover',()=>cover(art,row,(index+1)%d.count,valid));
  }
  function references(dest,entry){
    const kinds={musicbrainz_albumid:['release','Ausgabe'],musicbrainz_trackid:['recording','Aufnahme'],
      musicbrainz_releasetrackid:['track','Titel']};
    for(const [key,value] of Object.entries(entry.identifiers||{})){
      if(key==='label'){info(dest,'Label · '+value);continue;}
      if(/^spotify_(album|track|artist)$/.test(key)&&/^[a-zA-Z0-9]{22}$/.test(value)){
        const type=key.slice(8);
        const link=el(el(dest,'p'),'a','♫ Spotify · '+({album:'Album',track:'Titel',artist:'Künstler'})[type]);
        link.href='https://open.spotify.com/'+type+'/'+value;
        link.target='_blank';link.rel='noopener noreferrer';
        continue;
      }
      if(!Object.hasOwn(kinds,key)||!/^[a-f0-9-]{36}$/i.test(value))continue;
      const a=el(el(dest,'p'),'a','◈ MusicBrainz · '+kinds[key][1]+' '+value);
      a.href='https://musicbrainz.org/'+kinds[key][0]+'/'+value;a.target='_blank';a.rel='noopener noreferrer';
    }
  }
  function playback(p){
    const box=panel(p,'Wiedergabe und Alben');
    const body=div(box), title=info(body,'Wähle geprüfte Arbeitskopien in der Bibliothek aus.');
    const audio=el(body,'audio');audio.controls=true;audio.preload='none';
    const preload=el(body,'audio');preload.preload='none';preload.hidden=true;
    const peaks=field(body,'Wellenform der ersten 15 Sekunden für den nächsten Titel vorladen',false,'checkbox');
    const chart=div(body);
    async function wave(){
      const next=items[active+1];
      chart.replaceChildren();
      if(!peaks.checked||!next)return;
      const data=await run('beets_peaks',{id:next.id});
      if(items[active+1]!==next||!peaks.checked)return;
      chart.replaceChildren();info(chart,'Als Nächstes · '+label(next));
      const c=el(chart,'canvas');c.width=240;c.height=50;c.setAttribute('aria-label','Lautstärkeverlauf');
      const g=c.getContext('2d'),width=c.width/data.peaks.length;g.fillStyle='#3875ce';
      data.peaks.forEach((v,i)=>g.fillRect(i*width,25-v*24,Math.max(1,width-1),Math.max(1,v*48)));
    }
    peaks.onchange=()=>wave().catch(()=>info(chart,'Wellenform nicht verfügbar.'));
    const tools=div(body,'card-actions'),art=div(body), queue=div(body);
    const items=[];
    let active=-1, nextLoad='',shown=0;
    const uri=r=>'/api/care-audio/'+r.id;
    const label=r=>[r.artist,r.title||r.name].filter(Boolean).join(' · ');
    function clear(){
      active=-1;shown++;nextLoad='';
      if(audio.hasAttribute('src')){audio.pause();audio.removeAttribute('src');audio.load();}
      if(preload.hasAttribute('src')){preload.removeAttribute('src');preload.load();}
      art.replaceChildren();
      title.textContent='Wiedergabe beendet.';
    }
    function render(){
      queue.replaceChildren();
      items.forEach((r,i)=>{
        const row=div(queue,'card-actions');
        button(row,(active===i?'▶ ':'')+label(r),()=>play(i));
        button(row,'Aus Liste nehmen',async()=>{
          if(i===active)clear();else if(i<active)active--;
          items.splice(i,1);render();
        });
      });
      const url=active>=0&&items[active+1]?uri(items[active+1]):'';
      if(url!==nextLoad){
        nextLoad=url;peaks.onchange();
        if(url){preload.preload='metadata';preload.src=url;}else preload.removeAttribute('src');
        preload.load();
      }
    }
    async function play(i){
      const r=items[i];if(!r)return;
      box.open=true;active=i;title.textContent=label(r);
      if(activePlayer){activePlayer.close();activePlayer=null;}
      const ticket=++shown;
      art.replaceChildren();
      audio.src=uri(r);render();
      const started=audio.play();
      cover(art,r,0,()=>shown===ticket).catch(()=>{if(ticket===shown)info(art,'Kein Cover verfügbar.');});
      await started;
    }
    audio.onended=()=>{if(items[active+1])play(active+1).catch(()=>info(body,'Wiedergabe manuell fortsetzen.'));};
    audio.onerror=()=>{if(active>=0)info(body,'Aufnahme oder Format nicht verfügbar.');};
    button(tools,'Vorheriger Titel',()=>play(active-1));
    button(tools,'Nächster Titel',()=>play(active+1));
    button(tools,'Wiedergabe beenden',async()=>{clear();chart.replaceChildren();render();});
    button(tools,'Liste leeren',async()=>{clear();items.length=0;render();});
    button(tools,'Vollbild',async()=>{
      if(document.fullscreenElement)return document.exitFullscreen();
      if(body.requestFullscreen)return body.requestFullscreen();
      if(typeof body.showPopover==='function'){
        body.setAttribute('popover','auto');body.showPopover();return;
      }
      throw Error('Vollbild wird von diesem Browser nicht unterstützt.');
    });
    if(window.MutationObserver){
      const observer=new MutationObserver(()=>{if(!root.isConnected||!audio.isConnected){clear();observer.disconnect();}});
      observer.observe(document.body,{childList:true,subtree:true});
    }
    function add(rows){
      for(const row of rows){
        if(row.status==='inspected'&&!items.some(r=>r.id===row.id))items.push(row);
      }
      box.open=true;
      render();
    }
    function controls(target,r){
      button(target,'Jetzt hören',()=>{add([r]);return play(items.findIndex(x=>x.id===r.id));});
      button(target,'Zur Wiedergabeliste',async()=>add([r]));
    }
    const view=panel(box,'Künstler und Alben'), filter=field(view,'Künstler oder Album suchen');
    const sort=choose(view,'Sortierung',{artist:'Künstler',album:'Album',latest:'Neueste Kopien zuerst'});
    const result=div(view);
    button(view,'Verzeichnis laden',async()=>{
      const {artists}=await run('beets_catalogue');result.replaceChildren();
      const groups=[];
      for(const [artist,albums] of Object.entries(artists)){
        for(const [album,tracks] of Object.entries(albums)){
          if(!(artist+' '+album).toLocaleLowerCase().includes(filter.value.toLocaleLowerCase()))continue;
          groups.push({album,artist,tracks,latest:Math.max(...tracks.map(r=>r.created))});
        }
      }
      groups.sort((a,b)=>sort.value==='latest'?b.latest-a.latest:a[sort.value].localeCompare(b[sort.value]));
      let prev,holder;
      for(const {artist,album,tracks} of groups){
        if(sort.value==='artist'&&artist!==prev){holder=panel(result,artist);prev=artist;}
        const group=panel(holder||result,(holder?'':artist+' · ')+album+' ('+tracks.length+')');
        const rows=tracks.map(t=>({...t,artist})).sort((a,b)=>parseInt(a.disc||1)-parseInt(b.disc||1)||parseInt(a.track||0)-parseInt(b.track||0));
        if(rows.some(r=>r.status==='inspected'))button(group,'Album zur Liste',async()=>add(rows));
        for(const r of rows){
          const row=div(group,'record');
          info(row,[r.track,r.title||r.name,r.runtime+' s'].filter(Boolean).join(' · '));
          if(r.status==='inspected')controls(row,r);
          references(row,r);
        }
      }
      if(!groups.length)info(result,'Keine passenden Arbeitskopien.');
    });
    return controls;
  }
  function inboxFolders(p,select){
    const pane=panel(p,'Eingänge und automatische Vorschau'),view=div(pane);
    info(pane,'Die Eingangsordner gruppieren unabhängige Arbeitskopien. Neue Ordner entstehen beim Upload. Regeln gelten für neu angelegte Kopien.');
    function render(data){
      view.replaceChildren();
      const tree=new Map(),folders=[],labels=[];
      const tools=div(view,'actions'),custom=panel(view,'Eigene Sammelaktionen');
      const actions={compare:'Albumvergleich vorbereiten',copy:'Namen kopieren',pick:'Bearbeitbare Titel markieren',reset:'Markierung aufheben'};
      const filters={any:'Alle sichtbaren Titel',tagged:'Nur mit vollständigen Tags',untagged:'Nur mit fehlenden Tags'};
      let presets=[];
      try{
        const pref=JSON.parse(window.localStorage.getItem('BAcare24-buttons'));
        if(Array.isArray(pref))presets=pref.filter(x=>x&&Object.hasOwn(actions,x.op)&&Object.hasOwn(filters,x.mode)&&typeof x.label==='string'&&x.label.length<=48).slice(0,12);
      }catch{}
      const title=field(custom,'Beschriftung'),op=choose(custom,'Aktion',actions),mode=choose(custom,'Standardauswahl',filters);
      const config=div(custom);
      function redrawActions(){
        tools.replaceChildren();config.replaceChildren();
        for(const [i,x] of presets.entries()){
          button(tools,x.label,async()=>{
            const rows=folders.filter(f=>f.box.checked).flatMap(f=>f.checks).filter(([,,r])=>x.mode==='any'||r.tagged===(x.mode==='tagged'));
            if(!rows.length)throw Error('Eingangsordner mit passenden Dateien markieren.');
            if(x.op==='compare')return select(rows.filter(([f])=>!f.disabled).map(([,id])=>id));
            if(x.op==='copy')return navigator.clipboard.writeText(rows.map(([,,r])=>r.file).join('\n'));
            for(const [f] of rows)f.checked=x.op==='pick'&&!f.disabled;
          });
          const line=div(config,'actions');info(line,x.label+' · '+actions[x.op]+' · '+filters[x.mode]);
          function move(to){
            if(to<0||to>=presets.length)return;
            presets.splice(to,0,presets.splice(i,1)[0]);redrawActions();
          }
          button(line,'Nach oben',()=>move(i-1));button(line,'Nach unten',()=>move(i+1));
          button(line,'Schaltfläche entfernen',()=>{presets.splice(i,1);redrawActions();});
        }
        try{window.localStorage.setItem('BAcare24-buttons',JSON.stringify(presets));}catch{}
      }
      button(custom,'Schaltfläche anlegen',()=>{
        const label=title.value.trim();
        if(!label||label.length>48||presets.length>=12||presets.some(x=>x.label===label))throw Error('Höchstens zwölf eindeutige Titel bis 48 Zeichen.');
        presets.push({label,op:op.value,mode:mode.value});redrawActions();
      });
      redrawActions();
      const all={artist:'Künstler',album:'Album',title:'Titel',status:'Status',bytes:'Größe',score:'Ähnlichkeit',reason:'Grund'};
      const fields=panel(view,'Angezeigte Spalten und Reihenfolge');
      let order=Object.keys(all),hidden=new Set(),drag;
      try{
        const pref=JSON.parse(window.localStorage.getItem('BAcare24-inbox'));
        if(Array.isArray(pref?.order)&&new Set(pref.order).size===order.length&&pref.order.length===order.length&&
           pref.order.every(k=>order.includes(k))&&Array.isArray(pref.hidden)){order=pref.order;hidden=new Set(pref.hidden);}
      }catch{}
      function redraw(){
        fields.replaceChildren();el(fields,'summary','Angezeigte Spalten und Reihenfolge');
        info(fields,'Namen zum Sortieren ziehen oder die Pfeile nutzen. Der Dateiname bleibt sichtbar.');
        for(const [i,key] of order.entries()){
          const item=div(fields,'actions');item.draggable=true;
          function move(from,to){
            if(from===to||from==null||to<0||to>=order.length)return;
            order.splice(to,0,order.splice(from,1)[0]);redraw();
          }
          item.ondragstart=e=>{drag=i;e.dataTransfer.setData('text/plain',key);};
          item.ondragover=e=>e.preventDefault();
          item.ondrop=e=>{e.preventDefault();move(drag,i);drag=null;};item.ondragend=()=>{drag=null;};
          const toggle=field(item,all[key],!hidden.has(key),'checkbox');
          toggle.onchange=()=>{if(toggle.checked)hidden.delete(key);else hidden.add(key);redraw();};
          button(item,'↑',()=>move(i,i-1)).setAttribute('aria-label',all[key]+' nach vorne');
          button(item,'↓',()=>move(i,i+1)).setAttribute('aria-label',all[key]+' nach hinten');
        }
        try{window.localStorage.setItem('BAcare24-inbox',JSON.stringify({order,hidden:[...hidden]}));}catch{}
        for(const [cell,row] of labels){
          cell.textContent=order.filter(k=>!hidden.has(k)&&row[k]!=null&&row[k]!=='').map(k=>all[k]+' '+row[k]+(k==='score'?' %':k==='bytes'?' B':'')).join(' · ');
        }
      }
      button(view,'Markierte Eingänge gemeinsam vergleichen',()=>select(folders.filter(f=>f.box.checked).flatMap(f=>f.ids)));
      button(view,'Markierte Ordnernamen kopieren',()=>navigator.clipboard.writeText(folders.filter(f=>f.box.checked).map(f=>f.name).join('\n')));
      for(const [name,folder] of Object.entries(data.folders).sort(([a],[b])=>a.localeCompare(b))){
        let parent=view,path='';
        for(const part of name.split('/')){
          path+=(path?'/':'')+part;
          if(!tree.has(path))tree.set(path,panel(parent,part));
          parent=tree.get(path);
        }
        info(parent,folder.count+' Dateien · '+(folder.size/1048576).toFixed(2)+' MiB · '+folder.tagged+' mit Tags · '+folder.imported+' bestätigt');
        button(parent,'Ordnernamen kopieren',()=>navigator.clipboard.writeText(name));
        const box=field(parent,'Ordner für Sammelaktion wählen',false,'checkbox');
        const checks=folder.rows.map(r=>{
          const label=field(parent,r.file,false,'checkbox');
          labels.push([info(parent,''),r]);
          label.disabled=!r.editable;
          return [label,r.id,r];
        });
        folders.push({name,box,checks,ids:folder.rows.filter(r=>r.editable).map(r=>r.id)});
        if(checks.length){
          button(parent,'Bearbeitbare Titel markieren',()=>{for(const [f] of checks)f.checked=!f.disabled;});
          button(parent,'Auswahl für Albumvergleich übernehmen',()=>select(checks.filter(([f])=>f.checked&&!f.disabled).map(([,id])=>id)));
        }
        const opts=folder.options,rules=panel(parent,'Regeln für '+name);
        const mode=choose(rules,'Verarbeitung',{off:'Manuell',preview:'Vorschau vorbereiten',auto:'Eindeutige Importe freigeben'});
        mode.value=opts.mode;
        const delay=field(rules,'Wartezeit nach Prüfung in Sekunden',opts.delay,'number');
        const threshold=field(rules,'Mindestübereinstimmung in %. Leer übernimmt Beets',opts.threshold??'','number');
        info(rules,'Aktuell '+folder.threshold+' %. Ein Import erfordert zusätzlich den Testimport, die aktivierte Automatik und übereinstimmende MusicBrainz-IDs.');
        const hide=field(rules,'Ausblenden und ausschließen, Muster mit Komma trennen',opts.hide.join(', '));
        const ignore=field(rules,'Standardmuster ausschließen',opts.ignore,'checkbox');
        const separator=field(rules,'Trennzeichen zwischen Künstlern',opts.separator);
        button(rules,'Ordnerregeln speichern',async()=>{
          const options={mode:mode.value,delay:Number(delay.value),threshold:threshold.value===''?null:Number(threshold.value),
            hide:splitList(hide.value),ignore:ignore.checked,separator:separator.value};
          if(options.mode==='auto'&&!confirm('Eindeutige neue Uploads in '+name+' automatisch an Lidarr übergeben?'))return;
          render(await plus('inbox_save',{folder:name,options,revision:folder.revision,confirm:true}));
        });
      }
      redraw();
    }
    button(pane,'Eingänge laden',async()=>render(await plus('inbox_list')));
  }
  function library(p){
    const play=playback(p);
    const box=panel(p,'Arbeitsbibliothek und Dubletten');
    info(box,'Suche auch mit Feldern wie artist:"Miles Davis" album:Blue, title:, genre:, source: oder status:.');
    const query=field(box,'Interpret, Album, Titel oder Dateiname');
    const order=choose(box,'Sortieren nach',{created:'Eingang',title:'Titel',artist:'Interpret',album:'Album',track:'Album und Titelnummer',size:'Größe',runtime:'Dauer',genre:'Genre'});
    const reverse=field(box,'Absteigend',true,'checkbox');
    const grid=field(box,'Rasteransicht',false,'checkbox');
    try{
      const pref=JSON.parse(window.localStorage.getItem('BAcare24-view')||'{}');
      if(pref.order&&[...order.options].some(o=>o.value===pref.order))order.value=pref.order;
      reverse.checked=pref.desc!==false;grid.checked=!!pref.grid;
    }catch{}
    const mode=choose(box,'Auswahl',{all:'Alle',ready:'Bearbeitbar',duplicate:'Doppelte Aufnahmen',corrected:'Korrekturen',upload:'Unvollständige Uploads'});
    const selected=new Set(),mark=info(box,''),names=info(box,''),report=div(box);
    const update=()=>{mark.textContent=selected.size+' von 20 Titeln ausgewählt';names.textContent='';};
    inboxFolders(box,ids=>{
      if(!ids.length||ids.length>20)throw Error('Eine bis zwanzig Aufnahmen auswählen.');
      generation++;report.replaceChildren();selected.clear();
      for(const id of ids)selected.add(id);
      update();
    });
    let generation=0;
    async function page(params){
      const ticket=++generation;
      const d=await run('beets_library',{...params,sort:order.value,desc:reverse.checked});
      if(ticket!==generation)return;
      report.className=grid.checked?'schedule-fields':'';
      try{window.localStorage.setItem('BAcare24-view',JSON.stringify({order:order.value,desc:reverse.checked,grid:grid.checked}));}catch{}
      report.replaceChildren();update();
      info(report,d.total+' Treffer · gesamte Arbeitsbibliothek');show(report,d.stats);
      for(const row of d.rows){
        const line=div(report,'record');
        info(line,[row.name,row.artist,row.album,row.title,row.status,row.source,row.version].filter(Boolean).join(' · '));
        if(row.duplicates)info(line,row.duplicates+' weitere Kopien mit identischem Ton');
        if(row.editable){
          const check=field(line,'Zum Vergleich auswählen',selected.has(row.id),'checkbox');
          check.onchange=()=>{
            if(check.checked&&selected.size>=20){check.checked=false;return;}
            if(check.checked)selected.add(row.id);else selected.delete(row.id);update();
          };
        }
        if(row.related>1)button(line,'Albumgruppe auswählen',async()=>{
          const data=await run('beets_session',{group:row.group});
          if(!data.rows.length||data.rows.length>20)throw new Error('Bis zu 20 Titel einzeln auswählen.');
          selected.clear();
          for(const item of data.rows)selected.add(item.id);
          await page(params);names.textContent=data.rows.map(r=>r.name).join(' · ');
        });
        if(row.status==='inspected'){play(line,row);media(line,row);lyricsExport(line,row);}
        const detail=div(line);
        button(line,'Dateiangaben',async()=>{
          const data=await run('beets_detail',{id:row.id});detail.replaceChildren();
          info(detail,data.description);show(detail,data.format);show(detail,data.tags);references(detail,row);
        });
        if(row.parent&&row.status==='inspected')button(line,'Korrektur zurücknehmen',async()=>{
          if(!confirm('Korrigierte Kopie „'+row.name+'“ entfernen und ursprüngliche Arbeitskopie wieder auswählen?'))return;
          await run('beets_revert',{id:row.id,confirm:true});await page({mode:mode.value,query:query.value});
        });
      }
      if(d.cursor)button(report,'Weiter',()=>page({...params,cursor:d.cursor}));
    }
    button(box,'Arbeitsbibliothek laden',()=>{selected.clear();return page({query:query.value,mode:mode.value});});
    button(box,'Suche abbrechen',async()=>{generation++;report.replaceChildren();});
    button(box,'Auswahl leeren',()=>{generation++;selected.clear();update();report.replaceChildren();});
    album(box,selected);
  }
  const arrNames={
    name:'Name',service:'Dienst',url:'Interne Basisadresse',link:'Optionale Browseradresse',category:'Downloadkategorie',
    api:'API-Version',enabled:'Aktiv',dry:'Testmodus',auto:'Ersten zulässigen Vorschlag je Lauf ausführen',
    minutes:'Intervall in Minuten',cron:'Cron mit fünf Feldern, sonst Intervall',zone:'Zeitzone',
    quiet_from:'Ruhezeit ab Stunde',quiet_to:'Ruhezeit bis Stunde, gleich für keine',
    download:'Treffer bis Downloadfehler',failed:'Treffer bis Importfehler',metadata:'Treffer für fehlende Metadaten',
    exclude:'Ausgeschlossene Download-IDs',categories:'Ausgeschlossene Kategorien',tags:'Ausgeschlossene Tag-IDs',
    include:'Für die Suche mindestens eine dieser Tag-IDs',trackers:'Ausgeschlossene Tracker',
    skip_private:'Private Downloads schützen', monitored_queue:'Auch überwachte Inhalte in der Warteschlange bewerten',
    unassigned:'Aufträge ohne Inhalts-ID anzeigen',pattern:'Modus für Importmeldungen',messages:'Muster mit * und ?',
    mode:'Dateimuster für Veröffentlichungstitel',patterns:'Eigene Muster mit * und ?',
    queue_limit:'Suchstopp ab dieser Warteschlangenlänge',ignore_bad:'Fehler beim Grenzwert ausnehmen',
    cleanup:'Belegte Fehlschläge in Arr sperren',reassign:'Dabei Arr-Kategorie wechseln',
    replace:'Nach Sperre Ersatz suchen',search:'Proaktive Suche',
    watch_removed:'Auch nach externen Entfernungen noch gesuchte Inhalte priorisieren',
    miss_rest:'Nach drei bestätigten Suchen ohne Treffer einen bis acht Zyklen aussetzen',
    missing:'Fehlende Medien',cutoff:'Unter Qualitätsziel',specials:'Sonderfolgen',anime:'Anime',season:'Ganze Staffel suchen',
    available:'Nur verfügbare Filme',delay:'Warten ab Veröffentlichung in Tagen',order:'Suchreihenfolge',
    cooldown:'Mindestruhezeit pro Suchziel in Stunden',recent:'Frische Funde ausschließen in Stunden',
    max_rest:'Höchste Ruhezeit in Stunden',retention:'Verlauf in Tagen',expiry:'Treffer verfallen nach Stunden',
    kind:'Überwachung',privacy:'Privatstatus',acquisition:'Erwerb',lower:'Fortschritt ab %',upper:'Fortschritt unter %',
    threshold:'Treffergrenze',kib:'Mindesttempo in KiB/s',maxmib:'Höchstgröße in MiB, 0 für alle',
    reset:'Tempo bei Fortschritt zurücksetzen', minchange:'Mindestfortschritt zum Zurücksetzen in Prozentpunkten',
    ignore_alt:'Bei Alternativlimit oder unbekanntem Status aussetzen',
    error:'Dienst nicht erreichbar',recovered:'Wieder erreichbar',import:'Importfehler',stall:'Stillstand',
    speed:'Langsam',filter:'Muster',remove:'Gesperrt',cycle:'Zyklusende',uncertain:'Befehl unbestätigt',
    any:'Alle',private:'Privat',public:'Öffentlich',new:'Neu',upgrade:'Upgrade',
    oldest:'Älteste zuerst',latest:'Neueste zuerst',random:'Zufällig',title:'Titel',
    allow:'Zulassungsliste',deny:'Sperrliste',off:'Aus',total:'Gesamt',evaluated:'Geprüft',violations:'Grenzwert erreicht',
    unknownPrivacy:'Privatstatus unklar',protected:'Geschützt',excluded:'Ausgenommen',ambiguous:'Mehrdeutig',
    music:'Im Musikimport',other:'Andere Kategorie',unknown:'Unvollständig'
  };
  Object.assign(arrNames,{
    force_limit:'Sichere manuelle Importversuche je Auftrag (0–5, nur Sonarr und Radarr einschließlich Whisparr)',
    force:'Manuelle Übernahme angefordert',accepted:'Übernahme im Verlauf bestätigt',grabbed:'Suchziel geladen',
    minimum_hours:'Mindestdauer pro Suchrunde in Stunden',format:'Formatpunkte unter Profilziel',
    client_filter:'Dateien des zugeordneten Torrent-Clients nach dieser Instanzregel prüfen',
    protect_private_failure:'Private Aufträge bei Downloadfehlern schützen',
    protect_private_import:'Private Aufträge bei Importfehlern schützen',
    seed_tag:'Aktive Seed-Aufträge mit diesem Tag markieren',file_minutes:'Dateifilter erneut prüfen nach Minuten (0 bei jedem Lauf)',
    auto_reassign:'Langsame und stillstehende Aufträge automatisch in die Zielkategorie verschieben',
    purge_completed:'Nach Erreichen des Seedziels Löschung mit Dateien anbieten',
    purge_stall:'Bei Stillstand Löschung mit Dateien anbieten',purge_slow:'Bei Unterschreitung des Tempos Löschung mit Dateien anbieten',
    purge_private:'Auch explizit private Downloads zur Löschung vorlegen (allgemeine Schutzregeln gelten weiterhin)',
    purge_match:'Bei gesperrtem Inhalt Löschung des gesamten Auftrags anbieten',purge_failed:'Bei bestätigtem Arr-Downloadfehler Löschung anbieten',
    purge_import:'Bei bestätigtem Arr-Importfehler Löschung anbieten',version:'Aktualisierung',update:'Neue Version',expire:'Frist abgelaufen',
    move:'In Prüfung verschoben',restore:'Wiederhergestellt',purge:'Daten entfernt',blocked:'Gesperrte Datei',retry:'Erneut versuchen'
  });
  const arrWord=k=>arrNames[k]||k;
  const reportLine=(p,values)=>info(p,Object.entries(values).map(([k,v])=>arrWord(k)+' '+v).join(' · '));
  const plus=(action,p={})=>run('plus_'+action,p);
  const splitList=v=>v.split(',').map(t=>t.trim()).filter(Boolean);
  function downloadText(p,name,value,type='text/plain'){
    button(p,name,async()=>{
      const link=document.createElement('a');link.download=name;
      link.href=URL.createObjectURL(new Blob([value],{type:type+';charset=utf-8'}));link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),3000);
    });
  }
  function guardLog(p){
    const config=panel(p,'Protokollrotation und Archiv'),settings=div(config);
    async function showLogs(data){
      settings.replaceChildren();
      const current=data.settings;
      const active=field(settings,'Separates Protokoll führen',data.active,'checkbox');
      info(settings,data.active?'Zusätzliches Protokoll auf der NVMe aktiv.':'Das zusätzliche Protokoll ist noch aus. Der normale Verlauf bleibt verfügbar.');
      const level=choose(settings,'Mindeststufe',{info:'Alle',warn:'Ab Warnung',error:'Fehler'});
      level.value=current.level;
      const archive=field(settings,'Ältere Abschnitte archivieren',current.archive,'checkbox');
      const fields=Object.entries({size:'Maximale Größe pro Abschnitt in MiB (1–100)',files:'Aktive Abschnitte (1–50)',
        hours:'Laufzeit pro Abschnitt in Stunden (1–1440)',retained:'Archivierte Abschnitte (1–100)',age:'Archivdauer in Stunden (1–1440)'})
        .map(([k,label])=>[k,field(settings,label,current[k],'number')]);
      const confirm=field(settings,'Ältere Protokolle dürfen nach diesen Grenzen entfernt werden',false,'checkbox');
      button(settings,'Protokollregeln anwenden',async()=>showLogs(await plus('logging_save',{revision:data.revision,
        ...Object.fromEntries(fields.map(([k,f])=>[k,Number(f.value)])),level:level.value,active:active.checked,archive:archive.checked,confirm:confirm.checked})));
      const view=div(settings);
      async function page(segment,after=0){
        const answer=await plus('logging_read',{segment,after});
        view.replaceChildren();
        downloadText(view,'Protokoll-'+segment+'-'+after+'.jsonl',answer.text,'application/x-ndjson');
        if(answer.next)button(view,'Nächster Teil',()=>page(segment,answer.next));
        const rows=answer.text.trim().split('\n').filter(Boolean).map(line=>JSON.parse(line)),
          q=field(view,'Protokoll durchsuchen'),job=field(view,'Auftrag oder Titel'),
          level=choose(view,'Stufe',{'':'Alle',info:'Info',error:'Fehler',warn:'Warnung'}),
          action=choose(view,'Kategorie',{'':'Alle',...Object.fromEntries(rows.map(r=>[r.event,arrWord(r.event)]))}),dest=div(view);
        function filter(){
          const keep=rows.filter(r=>(!level.value||level.value===r.level)&&(!action.value||action.value===r.event)
            &&[r.name,r.title,r.reason].join(' ').toLowerCase().includes(job.value.toLowerCase())&&JSON.stringify(r).toLowerCase().includes(q.value.toLowerCase()));
          dest.replaceChildren();
          const fields=keep.map(r=>[new Date(r.at*1000).toISOString(),r.name,r.level,arrWord(r.event),r.title,r.message].map(x=>String(x??'')));
          const texts=fields.map(v=>v.join(' · '));
          downloadText(dest,'Auswahl.json',JSON.stringify(keep,null,2),'application/json');
          downloadText(dest,'Auswahl.txt',texts.join('\n'));
          downloadText(dest,'Auswahl.csv',fields.map(values=>values.map(s=>'"'+(/^[=+@\-\s]/.test(s)?"'":'')+s.replace(/"/g,'""')+'"').join(',')).join('\r\n'),'text/csv');
          button(dest,'Alle sichtbaren Einträge kopieren',()=>navigator.clipboard.writeText(texts.join('\n')));
          button(dest,'Ansicht leeren',()=>dest.replaceChildren());
          for(const text of texts){const row=div(dest);info(row,text);button(row,'Kopieren',()=>navigator.clipboard.writeText(text));}
        }
        q.oninput=job.oninput=level.onchange=action.onchange=filter;filter();
      }
      for(const row of data.rows)button(settings,(row.archived?'Archiv · ':'Aktiv · ')+new Date(row.opened*1000).toLocaleString('de-DE')+' · '+row.bytes+' Bytes',()=>page(row.id));
    }
    button(config,'Protokollregeln anzeigen',async()=>showLogs(await plus('logging')));
    const box=panel(p,'Verlauf, Statistik und Export'),dest=div(box);
    button(box,'Verlauf öffnen',async()=>{
      const {rows}=await plus('journal');dest.replaceChildren();
      const query=field(dest,'Instanz, Auftrag oder Text'),from=field(dest,'Von','','datetime-local'),
            to=field(dest,'Bis','','datetime-local'),severity=choose(dest,'Stufe',{'':'Alle',info:'Info',error:'Fehler'}),
            kind=choose(dest,'Ereignis',{'':'Alle',...Object.fromEntries(rows.map(r=>[r.event,arrWord(r.event)]))}),
            job=field(dest,'Auftragstitel oder Grund'),mode=choose(dest,'Betrieb',{'':'Alle',live:'Live',test:'Test'}),out=div(dest);
      function render(){
        const keep=rows.filter(r=>(!query.value||[r.name,r.title,r.message].join(' ').toLowerCase().includes(query.value.toLowerCase()))
          &&(!from.value||r.at*1000>=Date.parse(from.value))&&(!to.value||r.at*1000<=Date.parse(to.value)+59999)
          &&(!severity.value||severity.value===r.level)&&(!kind.value||kind.value===r.event)
          &&[r.title,r.reason].join(' ').toLowerCase().includes(job.value.toLowerCase())
          &&(!mode.value||r.dry===(mode.value==='test')));
        out.replaceChildren();info(out,keep.length+' Ereignisse');
        const stats={};for(const r of keep)stats[r.event]=(stats[r.event]||0)+1;
        reportLine(out,stats);
        const cycles=panel(out,'Suchläufe je Zyklus und Status'),groups=new Map();
        for(const row of keep.filter(r=>['search','grabbed','cycle','accepted','force','uncertain'].includes(r.event))){
          const label=row.name+' · '+(row.dry?'Test':'Live')+' · Zyklus '+row.cycle+' · '+arrWord(row.event);
          if(!groups.has(label))groups.set(label,[]);
          groups.get(label).push(row.title||row.message);
        }
        for(const [label,titles] of groups)info(cycles,label+' · '+titles.join(', '));
        const cells=keep.map(r=>[new Date(r.at*1000).toISOString(),r.name,r.dry?'Test':'Live',r.level,
          arrWord(r.event),String(r.cycle),r.title,r.message]);
        const escape=v=>'"'+(/^[=+\-@\s]/.test(v)?"'":'')+v.replace(/"/g,'""')+'"';
        const text=cells.map(r=>r.join(' · '));
        downloadText(out,'Verlauf.json',JSON.stringify(keep,null,2),'application/json');
        downloadText(out,'Verlauf.csv',[['Zeit','Instanz','Modus','Stufe','Typ','Zyklus','Titel','Meldung'],...cells]
          .map(r=>r.map(escape).join(',')).join('\r\n'),'text/csv');
        downloadText(out,'Verlauf.txt',text.join('\n'));
        button(out,'Gefilterte Einträge kopieren',()=>navigator.clipboard.writeText(text.join('\n')));
        const results=div(out);
        function page(n){
          results.replaceChildren();
          for(const row of text.slice(n,n+50)){
            const box=div(results);info(box,row);button(box,'Kopieren',()=>navigator.clipboard.writeText(row));
          }
          if(n)button(results,'Zurück',()=>page(n-50));
          if(n+50<text.length)button(results,'Weiter',()=>page(n+50));
        }
        page(0);
      }
      button(dest,'Anwenden',render);render();
    });
  }
  function guards(p){
    const box=panel(p,'Arr-Instanzen, Prüfregeln und automatische Suche'),dest=div(box);
    info(box,'Jede Instanz erhält einen eigenen Zugang. Test- und Echtläufe haben getrennte Zähler. Die Automatik arbeitet in freien Musikzyklen im Medienfenster. Sie entfernt keine Quelldateien.');
    async function load(){
      const d=await plus('list');dest.replaceChildren();
      const dashboard=div(dest,'cards'),orderKey='ba.cleanup.status.order';
      let order=[];
      try{order=JSON.parse(localStorage.getItem(orderKey))||[];}catch{}
      if(!Array.isArray(order))order=[];
      const index=id=>order.includes(id)?order.indexOf(id):1000;
      const cards=d.profiles.slice().sort((a,b)=>index(a.id)-index(b.id));
      function arrange(){
        dashboard.replaceChildren();
        for(const [i,row] of cards.entries()){
          const item=div(dashboard,'record');
          info(item,[row.name,row.blocked?'Prüfung nötig':row.error?'Fehler':row.enabled?'Aktiv':'Aus',row.queued+' Ersatzsuchen'].join(' · '));
          const move=delta=>{
            cards.splice(i,1);cards.splice(i+delta,0,row);
            try{localStorage.setItem(orderKey,JSON.stringify(cards.map(c=>c.id)));}catch{}
            arrange();
          };
          if(i)button(item,'Nach vorn',()=>move(-1));
          if(i+1<cards.length)button(item,'Nach hinten',()=>move(1));
        }
      }
      arrange();
      if(!d.schedule)info(dest,'Der Musikdienst ist deaktiviert. Zum Planbetrieb die Musikverarbeitung aktivieren.');
      function entry(cfg){
        const pane=panel(dest,cfg.id?cfg.name+' · '+(cfg.enabled?'Aktiv':'Aus')+' · '+(cfg.dry?'Test':'Live'):'Instanz hinzufügen'),
          stamp={id:cfg.id,revision:cfg.revision},report=div(pane);
        function result(s){
          report.replaceChildren();
          if(s.error)info(report,'Letzte Prüfung fehlgeschlagen');
          if(s.last)info(report,'Letzte Prüfung '+new Date(s.last*1000).toLocaleString('de-DE')+' · Zyklus '+s.cycle+' · '+s.queued+' Ersatzsuchen');
          reportLine(report,s.counts||{});reportLine(report,s.result?.filters||{});
          if(s.blocked){
            info(report,'Befehl unbestätigt. Bitte den Zustand in der Arr-Instanz prüfen.');
            button(report,'Geprüft und quittieren',async()=>{
              if(confirm('Den letzten Befehl für die Ruhezeit sperren und den Betrieb fortsetzen?'))
                result(await plus('ack',{...stamp,confirm:true}));
            });
          }
          if(s.result?.queue?.length){
            const logs=panel(report,'Regeltreffer und Warteschlange'),q=field(logs,'Titel filtern'),rows=div(logs);
            function filter(){rows.replaceChildren();for(const r of s.result.queue){
              if(![r.title,r.claim].join(' ').toLowerCase().includes(q.value.toLowerCase()))continue;
              const line=div(rows);info(line,r.title+' · '+r.status+(r.progress!=null?' · '+Math.round(r.progress)+' %':''));
              reportLine(line,r.votes);
              if(r.client)info(line,r.client+(r.blocked?' · '+r.blocked+' gesperrte Bestandteile':''));
              if(r.clientError)info(line,r.clientError);
              if(r.claim)button(line,'Treffer zurücksetzen',async()=>{
                if(confirm('Nur die Zähler dieses Downloads zurücksetzen?'))result(await plus('clear_claim',{...stamp,claim:r.claim,confirm:true}));
              });
            }}
            button(logs,'Download-Hash suchen',async()=>{q.value=(await plus('hash',{value:q.value.trim()})).claim;filter();});
            q.oninput=filter;filter();
          }
          if(s.scores?.length){
            const scores=panel(report,'Formatpunkte und Profilziele'),find=field(scores,'Titel oder Profil'),
              low=field(scores,'Unter Zielwert',true,'checkbox'),sort=choose(scores,'Sortierung',{score:'Punkte',title:'Titel',gap:'Abstand zum Ziel'}),
              out=div(scores);
            function render(){
              out.replaceChildren();
              const rows=s.scores.filter(r=>(r.title+' '+r.profile).toLowerCase().includes(find.value.toLowerCase())&&(!low.checked||r.score<r.goal));
              rows.sort((a,b)=>sort.value==='title'?a.title.localeCompare(b.title):sort.value==='score'?a.score-b.score:(b.goal-b.score)-(a.goal-a.score));
              for(const r of rows)info(out,r.title+' · '+r.profile+' · '+r.score+' / '+r.goal);
            }
            find.oninput=low.onchange=sort.onchange=render;render();
          }
          if(s.improvements?.length){
            const box=panel(report,'Verlauf der Formatpunkte'),term=field(box,'Titel oder Profil'),list=div(box);
            term.oninput=()=>{
              list.replaceChildren();
              for(const row of s.improvements){
                if(!(row.title+' '+row.profile).toLowerCase().includes(term.value.toLowerCase()))continue;
                info(list,new Date(row.at*1000).toLocaleString('de-DE')+' · '+row.title+' · '+row.profile+' · '+row.previous+' → '+row.score+' · Ziel '+row.goal);
              }
            };
            term.oninput();
          }
          if(s.result?.targets?.length){
            const goals=panel(report,'Nächste Suchziele');
            for(const g of s.result.targets)info(goals,g.title+' · '+arrWord(g.source));
          }
          if(s.applied)info(report,s.dry?'Test ausgeführt':'Befehl bestätigt');
          if(s.ticket){
            const a=s.result.action,desc=a.kind==='search'?'Suche starten':a.kind==='force'?'Geprüfte Datei manuell importieren':'Eintrag in Arr sperren';
            info(report,desc+' · '+a.title);
            button(report,s.dry?'Schritt simulieren':desc,async()=>{
              if(!s.dry&&!confirm(desc+' für „'+a.title+'“?'))return;
              result(await plus('apply',{...stamp,ticket:s.ticket,confirm:true}));
            });
          }
        }
        if(cfg.id){
          result(cfg);
          if(cfg.link){const a=el(pane,'a','Im Browser öffnen');a.href=cfg.link;a.rel='noopener noreferrer';a.target='_blank';}
          button(pane,'Zugang prüfen',async()=>info(report,'Version '+(await plus('test',stamp)).version));
          button(pane,'Vorschau aktualisieren',async()=>result(await plus('preview',stamp)));
          for(const [op,title] of [['reset','Zyklus und Treffer zurücksetzen'],['clear','Verlauf dieser Betriebsart leeren'],['delete','Lokales Prüfprofil entfernen']]){
            button(pane,title,async()=>{if(confirm(title+'?')){await plus(op,{...stamp,confirm:true});await load();}});
          }
        }
        const editor=cfg.id?panel(pane,'Einstellungen'):pane;
        function inputs(parent,obj,keys){
          const readers={};
          for(const k of keys.split(' ')){
            const val=obj[k],choices=d.choices[k];
            if(k==='client_guard'){
              const sel=choose(parent,'Nur Aufträge dieses Clients bearbeiten',{'':'Kein zusätzlicher Filter',...Object.fromEntries((d.clients||[]).map(n=>[n,n]))});
              sel.value=val||'';readers[k]=()=>sel.value;continue;
            }
            if(choices){
              const opts=Object.fromEntries(choices.map(i=>[i,i==='auto'?'Automatisch':arrWord(i)]));
              const f=choose(parent,arrWord(k),opts);f.value=val;readers[k]=()=>f.value;
            }else{
              const type=typeof val==='boolean'?'checkbox':typeof val==='number'?'number':'text';
              const f=field(parent,arrWord(k)+(Array.isArray(val)?' (Komma)':''),Array.isArray(val)?val.join(', '):val,type);
              if(k==='patterns'){
                const list=div(parent);
                button(parent,'Lokale und freigegebene HTTPS-Listen anzeigen',async()=>{
                  const data=await plus('lists');list.replaceChildren();
                  if(!data.names.length)info(list,'Keine Listen im Zustandsordner cleanup-lists hinterlegt.');
                  for(const name of data.names)button(list,name,async()=>{f.value=(await plus('lists',{name})).patterns.join(', ');});
                });
              }
              readers[k]=()=>Array.isArray(val)?splitList(f.value):type==='checkbox'?f.checked:type==='number'?Number(f.value):f.value.trim();
            }
          }
          return ()=>Object.fromEntries(Object.entries(readers).map(([k,read])=>[k,read()]));
        }
        const sets=[inputs(editor,cfg,'name service api url link category enabled dry auto')];
        const apikey=field(editor,'API-Schlüssel'+(cfg.id?' (leer zum Behalten)':''),'','password');
        if(cfg.id)info(editor,'Bei Ziel-, Dienst- oder Kategoriewechsel ein neues Profil anlegen.');
        for(const [name,keys] of [
          ['Zeitplan','minutes cron zone quiet_from quiet_to retention expiry'],
          ['Schutz und Regelfilter','exclude categories tags trackers skip_private monitored_queue unassigned client_guard client_filter'],
          ['Fehlerbehandlung','download failed metadata pattern messages mode patterns cleanup reassign replace force_limit protect_private_failure protect_private_import'],
          ['Suche','search missing cutoff format specials anime season available order include delay cooldown minimum_hours max_rest recent queue_limit ignore_bad watch_removed miss_rest']
        ])sets.push(inputs(panel(editor,name),cfg,keys));
        const named=panel(editor,'Stillstand und Tempo'),ruleRows=new Set();
        function addRule(r){
          const block=div(named),read=inputs(block,r,'name enabled kind privacy acquisition lower upper threshold minutes kib maxmib minchange reset ignore_alt');
          ruleRows.add(read);button(block,'Regel herausnehmen',()=>{ruleRows.delete(read);block.remove();});
        }
        cfg.rules.forEach(addRule);
        button(named,'Regel hinzufügen',()=>addRule({...d.rule,name:'Regel '+(ruleRows.size+1)}));
        const events=panel(editor,'Benachrichtigungen'),checks=d.events.map(k=>[k,field(events,arrWord(k),cfg.events.includes(k),'checkbox')]);
        button(editor,'Prüfprofil speichern',async()=>{
          const values=Object.assign({},...sets.map(f=>f()));
          if(!values.dry&&(values.search||values.cleanup||values.replace)&&!confirm('Live-Befehle für die gewählten Funktionen zulassen? Die Automatik kann Suchen starten und belegte Fehler in Arr sperren.'))return;
          await plus('save',{...stamp,...values,rules:[...ruleRows].map(f=>f()),key:apikey.value,
            events:checks.filter(([,f])=>f.checked).map(([k])=>k),confirm:true});apikey.value='';await load();
        });
      }
      const blocked=d.profiles.filter(r=>r.blocked);
      if(blocked.length){
        const issues=panel(dest,'Offene Hinweise · '+blocked.length),line=div(issues);
        function page(n){
          const row=blocked[n];line.replaceChildren();info(line,(n+1)+' / '+blocked.length+' · '+row.name+' · Auftrag unbestätigt');
          if(n)button(line,'Voriger Hinweis',()=>page(n-1));
          if(n+1<blocked.length)button(line,'Nächster Hinweis',()=>page(n+1));
          button(line,'Hinweis quittieren',async()=>{
            if(confirm('Stand bei '+row.name+' geprüft?')){await plus('ack',{id:row.id,revision:row.revision,confirm:true});await load();}
          });
        }
        page(0);
      }
      d.profiles.forEach(entry);entry(d.defaults);
    }
    button(box,'Prüfprofile laden',load);guardLog(box);
  }
  function lazyLibrarian(p){
    const box=panel(p,'LazyLibrarian · Bücher und Hörbücher'),view=div(box);
    async function render(d){
      view.replaceChildren();
      const url=field(view,'Dienstadresse',d.url),key=field(view,'API-Schlüssel (leer für bestehenden Zugang)','','password');
      const enabled=field(view,'Aktivieren und reservierte Aufträge bei Clientprüfungen schützen',d.enabled,'checkbox');
      const dry=field(view,'Testmodus',d.dry,'checkbox');
      const args={revision:d.revision,confirm:true};
      button(view,'Zugang prüfen und speichern',async()=>{
        if(!confirm('LazyLibrarian-Einstellungen übernehmen?'))return;
        await render(await plus('lazy_save',{...args,url:url.value.trim(),key:key.value,enabled:enabled.checked,dry:dry.checked}));
      });
      if(d.blocked){
        info(view,'Letzten Auftrag in LazyLibrarian prüfen. Die Antwort war nicht eindeutig.');
        button(view,'Prüfung quittieren',async()=>{if(confirm('Tatsächlichen Stand geprüft?'))await render(await plus('lazy_ack',args));});
      }
      if(!d.enabled||d.blocked)return;
      info(view,'Gemeinsame Downloads werden gruppiert. Übernommene Downloads, Comics und Zeitschriften bleiben geschützt.');
      const results=div(view);
      button(view,'Warteschlange laden',async()=>{
        const data=await plus('lazy_preview',args);
        results.replaceChildren();info(results,data.rows.length+' von '+data.total+' Aufträgen');
        for(const row of data.rows){
          const item=div(results,'record');
          info(item,[row.title,row.source,row.books+' Bücher'].join(' · '));
          if(!row.token){info(item,'Geschützt oder keine eindeutige Ausgabe');continue;}
          button(item,d.dry?'Ersatzsuche testen':'Zurücksetzen und Ersatz suchen',async()=>{
            if(!d.dry&&!confirm('Wenn der Client den Download nicht mehr hält, alle '+row.books+' Bücher erneut anfordern?'))return;
            const result=await plus('lazy_search',{...args,token:row.token});
            item.replaceChildren();info(item,result.simulated?'Test erfolgreich':'Ersatzsuche bestätigt');
          });
        }
      });
    }
    button(box,'Einstellungen laden',async()=>render(await plus('lazy_settings')));
  }
  function clientChecks(p){
    lazyLibrarian(p);
    const box=panel(p,'Torrent-Clients · Dateien, Stillstand, Hardlinks und abgeschlossene Downloads');
    info(box,'Die Prüfung verwendet vorhandene Clientprofile, Seedregeln und Ausschlüsse. Je Durchgang werden bis zu fünf Übertragungen geprüft. Trennen behält die Quelldateien. Löschen entfernt Auftrag und Dateien. Kategorien können Dateien verschieben.');
    const list=div(box);
    async function draw(dest,d){
      dest.replaceChildren();
      const request={name:d.name,revision:d.revision},opts=d.options,readers={};
      info(dest,d.kind+' · '+d.name);
      if(d.kind==='rtorrent')info(dest,'Die normale Abfrage ist lesend. Bei Freigabe des Echtbetriebs kann dieses Modul rTorrent per XML-RPC ändern. Flood-Tags bleiben erhalten. Es gibt keine automatische Beurteilung toter Torrents.');
      if(['utorrent','rtorrent'].includes(d.kind))info(dest,'Die verfügbare Seeddauer ist die vergangene Zeit seit Abschluss einschließlich Pausen.');
      const titles={categories:'Eingeschlossene Kategorien (leer für Profilkategorie)',dead:'Tote Torrents prüfen',
        sync_list:'Sperrliste automatisch in qBittorrent ergänzen. Wirkt auf alle Kategorien und behält vorhandene Einträge.',
        ignore_seeders:'Nur ausdrücklich abgemeldete Torrents',dead_strikes:'Treffer bis zur Markierung',
        tag:'Ziel-Tag',target:'Bestehende Zielkategorie',auto_tag:'Tote Torrents automatisch markieren',
        auto_skip:'Unbegonnene gesperrte Fremddateien automatisch abwählen',
        completed:'Seedregeln nach Abschluss prüfen',auto_pause:'Beim Erreichen des Seedziels automatisch pausieren',
        cleaner_seed:'Nur abgeschlossene, von Lidarr freigegebene Aufträge. Ohne eigene Seedregeln gilt Verhältnis oder Dauer des Clientprofils.',
        seed_remove:'Öffentliche, gestoppte Aufträge mit bestätigtem Musikimport nach dem Seedziel automatisch samt Quelldateien löschen',
        seed_wait:'Mindestabstand bis zur zweiten Löschprüfung in Minuten',
        auto_detach:'Gestoppte öffentliche Torrents nach Erreichen des Seedziels automatisch aus dem Client entfernen, Dateien behalten',
        unlinked:'Im bestätigten Eingang nach abgeschlossenen Aufträgen ohne Hardlinks suchen',
        unlinked_target:'Tag oder Kategorie für Aufträge ohne Hardlinks',
        ignored_roots:'Ausgelassene Ordner direkt unter dem Eingang',
        stale_minutes:'Wartezeit für Stillstand und Tempo in Minuten (0 aus)',
        slow_kib:'Langsame Übertragung unter KiB/s (0 aus)',ignore_alt:'Tempogrenze bei alternativem Limit aussetzen (qBittorrent und Transmission)',
        notify:'Aktionen und Ausfälle melden',mode:'Modus der Dateiprüfung'};
      const options=panel(dest,'Einstellungen');
      info(options,'Für die automatische Löschung Seedprüfung, Lidarr-Prüfung und Löschen nach Abschluss einschalten. Das Profil muss als Quelle des Musikimports ausgewählt sein. Aktive Torrents bleiben erhalten, bis sie pausiert wurden. Mit einem Seed-Tag können qBittorrent und Transmission laufende Aufträge markieren.');
      if(opts.link){const a=el(dest,'a','Im Browser öffnen');a.href=opts.link;a.rel='noopener noreferrer';a.target='_blank';}
      for(const [k,v] of Object.entries(opts)){
        if(k==='sync_list'&&d.kind!=='qbittorrent'){readers[k]=()=>false;continue;}
        if(k==='unlink_mode'){
          const menu=choose(options,'Manuelle Aktion bei fehlenden Hardlinks',{tag:'Markieren',category:'Kategorie wechseln'});
          menu.value=['deluge','utorrent'].includes(d.kind)?'category':d.kind==='qbittorrent'?v:'tag';
          menu.disabled=d.kind!=='qbittorrent';readers[k]=()=>menu.value;continue;
        }
        if((['tag','auto_tag'].includes(k)&&!['transmission','qbittorrent'].includes(d.kind))||
           (k==='target'&&!['qbittorrent','utorrent','deluge'].includes(d.kind))||
           (k==='ignore_seeders'&&!['qbittorrent','transmission'].includes(d.kind))||
           (['dead','dead_strikes'].includes(k)&&d.kind==='rtorrent')){
          readers[k]=()=>v;continue;
        }
        if(k==='mode'){
          const menu=choose(options,titles.mode,{off:'Aus',deny:'Sperrliste',allow:'Zulassungsliste',
            blacklist:'Cleanuparr-Sperrliste',blacklist_permissive:'Moderate Cleanuparr-Sperrliste',
            whitelist:'Cleanuparr-Zulassungsliste (für Video)',whitelist_with_subtitles:'Video mit Untertiteln'});
          menu.value=v;readers[k]=()=>menu.value;continue;
        }
        const type=typeof v==='boolean'?'checkbox':typeof v==='number'?'number':'text';
        const f=field(options,(titles[k]||arrWord(k))+(Array.isArray(v)?' (Komma)':''),Array.isArray(v)?v.join(', '):v,type);
        readers[k]=()=>Array.isArray(v)?splitList(f.value):type==='checkbox'?f.checked:type==='number'?Number(f.value):f.value.trim();
      }
      button(options,'Clientregeln speichern',async()=>{
        const values=Object.fromEntries(Object.entries(readers).map(([k,f])=>[k,f()]));
        if(!values.dry&&!confirm('Echtbetrieb für '+d.name+' ('+d.kind+') und die ausgewählten Clientregeln freigeben?'+(values.auto_detach?' Abgeschlossene öffentliche Aufträge dürfen nach der Seedregel automatisch entfernt werden.':'')))return;
        if(!values.dry&&values.seed_remove&&!confirm('Für '+d.name+' endgültiges Löschen von übertragenen Quelldateien und öffentlichen Torrent-Aufträgen nach zwei erfolgreichen Prüfungen freigeben?'))return;
        await draw(dest,await plus('client_save',{...request,options:values,confirm:true,delete_confirm:!!values.seed_remove}));
      });
      if(d.error)info(dest,'Der letzte geplante Lauf meldete einen Fehler.');
      if(d.blocked){
        info(dest,'Ein Auftrag ist nicht bestätigt. Bitte zuerst den Status im Client prüfen.');
        button(dest,'Quittieren',async()=>{
          if(confirm('Die erfolgte Prüfung bestätigen und den Auftrag für 24 Stunden sperren?'))
            await draw(dest,await plus('client_ack',{...request,confirm:true}));
        });
      }
      const report=div(dest);
      function showReport(r,live){
        report.replaceChildren();
        if(!r.rows)return;
        const actions={sync_list:'Sperrliste für alle Kategorien ergänzen',pause:'Seeding pausieren',tag:'Markieren',category:'Kategorie wechseln',
          skip:'Gesperrte Fremddateien abwählen',detach:'Auftrag entfernen und Quelldateien behalten',purge:'Auftrag und Quelldateien endgültig löschen'};
        if(r.executed)info(report,(opts.dry?'Simuliert · ':'Ausgeführt · ')+actions[r.executed]);
        info(report,r.rows.length+' von '+r.total+' Übertragungen');
        for(const row of r.rows){
          const line=div(report,'record');
          info(line,[row.name,row.state,row.category,row.clientError,row.reason,row.links,row.strikes?'Treffer '+row.strikes:'',
            row.files?row.blocked+' von '+row.files+' Dateien auffällig':''].filter(Boolean).join(' · '));
          for(const name of row.matches||[])info(line,name);
          if(row.goal){
            const g=row.goal;
            info(line,'Seeddauer '+(g.seconds==null?'unbekannt':(g.seconds/3600).toFixed(2)+' h')+' · Minimum '+g.minimum+' h'+(g.hours>=0?' · Ziel '+g.hours+' h':'')+
            ' · Verhältnis '+(g.ratio??'unbekannt')+(g.target>=0?' / '+g.target:'')+' · Seeder '+(g.seeders??'unbekannt')+' · Inaktiv '+(g.inactive==null?'unbekannt':g.inactive.toFixed(1)+' Tage'));
            if(g.inactivityDays>0)info(line,'Inaktivitätsgrenze '+g.inactivityDays+' Tage · '+(g.inactive==null?'Keine Freigabe ohne Zeitstempel':g.inactive>=g.inactivityDays?'Erreicht':'noch '+Math.ceil((g.inactivityDays-g.inactive)*24)+' Stunden'));
          }
          if(live)for(const [op,stamp] of Object.entries(row.actions)){
            button(line,(opts.dry?'Simulieren · ':'')+actions[op],async()=>{
              if(!opts.dry&&!confirm(actions[op]+' für '+row.name+'?'))return;
              showReport(await plus('client_apply',{...request,stamp,cursor:r.from_cursor,confirm:true}),false);
            });
          }
        }
      }
      showReport(d.report,false);
      button(dest,'Nächste Clientprüfung anzeigen',async()=>showReport(await plus('client_preview',request),true));
    }
    button(box,'Torrent-Profile laden',async()=>{
      const d=await plus('client_list');list.replaceChildren();
      if(!d.names.length)info(list,'Zuerst ein Profil mit Kategorie für qBittorrent, Transmission, Deluge, µTorrent oder rTorrent anlegen.');
      for(const name of d.names){
        const dest=div(list);button(list,name,async()=>draw(dest,await plus('client_load',{name})));
      }
    });
  }
  function lyricsExport(p,row){
    const out=div(p);
    button(p,'Liedtext und Zeitformate abrufen',async()=>{
      if(!confirm('Titel, Interpret, Album und Dauer an die gewählten Liedtextquellen übermitteln?'))return;
      out.replaceChildren();
      const data=await plus('lyrics_export',{id:row.id,confirm:true});
      info(out,data.provider+' · '+(data.verified?'Metadaten und Dauer stimmen überein':'Zuordnung unvollständig. Nur für die manuelle Prüfung.'));
      for(const [fmt,content] of Object.entries(data.files))downloadText(out,'Liedtext.'+fmt,content);
    });
  }
  function sourceSettings(p){
    const box=panel(p,'Liedtextquellen und Zeitformate'),dest=div(box);
    info(box,'Die gewählten Quellen gelten für die manuelle Prüfung und bei aktivierter Liedtextübernahme auch für neue Importe. Nur Treffer mit passendem Titel, Album, Interpret und Laufzeit dürfen in Arbeitskopien eingebettet werden. Genius, Tekstowo und LyricsPlus dienen der manuellen Prüfung.');
    async function render(d){
      dest.replaceChildren();
      const v=d.config,enabled=field(dest,'Erweiterte Quellen verwenden',v.enabled,'checkbox');
      info(dest,'Ohne Erweiterung verwendet ein aktivierter Musikimport weiterhin den bisherigen LRCLib-Zugang.');
      for(const [id,url] of Object.entries(d.providers))info(dest,id+' · '+url);
      const priority=field(dest,'Quellen in Suchreihenfolge, mit Komma trennen',v.priority.join(', ')),
            base=field(dest,'LRCLib-Adresse (HTTPS)',v.base),token=field(dest,'Genius-Zugangsschlüssel (leer zum Behalten)','','password'),
            prefer=field(dest,'Genaueste Zeitangaben bevorzugen',v.prefer_sync,'checkbox'),
            format=choose(dest,'Einbettung',{txt:'Klartext',lrc:'Zeilenzeiten',elrc:'Wortzeiten wenn verfügbar'});
      format.value=v.format;
      button(dest,'Liedtextquellen speichern',async()=>{
        if(enabled.checked&&!confirm('Die gewählten Dienste dürfen Titel, Interpret, Album und Laufzeit zur Liedtextsuche erhalten. Fortfahren?'))return;
        const config={enabled:enabled.checked,priority:splitList(priority.value),base:base.value.trim(),
          prefer_sync:prefer.checked,format:format.value};
        const response=await plus('lyrics_save',{config,key:token.value,revision:d.revision,confirm:true});
        token.value='';await render(response);info(dest,'Gespeichert');
      });
    }
    button(box,'Liedtextquellen laden',async()=>render(await plus('lyrics_settings')));
  }
  function mapperSettings(p){
    const box=panel(p,'Beets-Konfiguration, Mapper und Protokolle');
    info(box,'Die Bearbeitung erfolgt an geprüften NVMe-Kopien. Der Editor nimmt die hier gezeigten YAML-Felder an. Die endgültige Konfiguration enthält zusätzlich die Regeln aus den Importeinstellungen.');
    const genres=field(box,'Genre über Last.fm',false,'checkbox'),featuring=field(box,'Gastinterpreten in Titel aufnehmen',false,'checkbox');
    const params=()=>({genres:genres.checked,featuring:featuring.checked});
    const dest=div(box);
    function render(data){
      dest.replaceChildren();
      info(dest,data.status);info(dest,'Quellen für die aktuelle Auswahl · '+data.providers.join(', '));
      info(dest,'Angeforderte Plugins · '+(data.plugins.join(', ')||'keine'));
      const template=el(dest,'textarea');template.rows=12;template.value=data.template;template.setAttribute('aria-label','Mapper-YAML');
      button(dest,'Vorlage prüfen und speichern',async()=>{
        const next=await plus('mapper_save',{...params(),revision:data.revision,template:template.value});
        render(next);info(dest,'Gespeichert. Bereits wartende Prüfungen benötigen bei Änderungen eine neue Freigabe.');
      });
      downloadText(dest,'Mapper-Vorlage.yaml',data.template);
      el(panel(dest,'Wirksame Konfiguration'),'pre',data.config);
      downloadText(dest,'beets-config.yaml',data.config);
    }
    button(box,'Konfiguration und Plugins prüfen',async()=>render(await plus('mapper_inspect',params())));
    const config=panel(box,'Bestehende Mapper-Konfiguration übernehmen');
    info(config,'Übernimmt Adresse, Musikordner und Schlüssel aus /scripts/config.env in das deaktivierte Musikprofil. Beets-Einstellungen bleiben im YAML-Editor. Die Automatik bleibt aus.');
    const env=div(config);
    button(config,'Übernahme prüfen',async()=>{
      const current=await plus('mapper_inspect_env');
      env.replaceChildren();
      info(env,current.address+' · '+current.library);
      button(env,'Musikprofil mit diesen Angaben ersetzen',async()=>{
        if(!confirm('Den bisherigen Lidarr-Zugang und Musikordner durch die geprüften Angaben ersetzen?'))return;
        await plus('mapper_apply_env',{proof:current.proof,confirm:true});
        env.replaceChildren();info(env,'Gespeichert. Profil im Musikbereich prüfen und bei Bedarf aktivieren.');
      });
    });
    const plans=panel(box,'Mapper-Lauf vorbereiten'),results=div(plans);
    const refresh=field(plans,'Bekannte Pfade neu laden (--refresh-cache)',false,'checkbox');
    const limit=field(plans,'Ordner pro Durchgang (1–20)',1,'number');
    const external=field(plans,'MusicBrainz-Abgleich beim Fortsetzen',false,'checkbox');
    async function preview(reuse){
      if(!confirm(reuse?'Vorhandene Aufgaben prüfen?':'Den Musikordner lesen und die Mapper-Vorschau erneuern?'))return;
      const flags='--dry-run'+(reuse?' --resume-only':'')+(refresh.checked?' --refresh-cache':'');
      const showPlan=d=>{results.replaceChildren();reportLine(results,d.counts);info(results,d.total+' Ordner');
        for(const row of d.rows)info(results,row.folder+' · '+row.state+' · '+(row.reason||''));};
      const d=await plus('mapper_run',{flags,confirm:true});showPlan(d);
      button(results,'Offene Ordner vormerken (--resume-only)',async()=>{
        if(!confirm('Kopien für die Prüfung vorbereiten? '+(external.checked?'Metadaten an MusicBrainz'+(genres.checked?' und Last.fm':'')+' senden.':'')))return;
        showPlan(await plus('mapper_run',{flags:'--resume-only',confirm:true,revision:d.revision,limit:Number(limit.value),
          ...params(),external:external.checked,lastfm:genres.checked&&external.checked}));
      });
    }
    button(plans,'Scan ohne Übernahme (--dry-run)',()=>preview(false));
    button(plans,'Bestehenden Plan prüfen',()=>preview(true));
    const logs=div(box);
    button(box,'Protokolle und Restliste erzeugen',async()=>{
      const r=await plus('mapper_logs');logs.replaceChildren();reportLine(logs,r.counts);
      for(const [name,value] of Object.entries(r.files))downloadText(logs,name,value);
    });
  }
  const s=await run('status');
  const diagnostics=panel(root,'Warteschlangenregeln und Seedzeiten','panel podcast-settings');
  // Cleanuparr dashboard and upgrades tab. The browser only stores the public card IDs.
  function dashboard26(parent){
    const pane=panel(parent,'Aufgaben und Verbesserungen'),tools=div(pane,'actions'),cards=div(pane,'cards'),
      history=panel(pane,'Verbesserungen nach Titel'),filters=div(history,'actions'),report=div(history);
    const names={QueueCleaner:'Warteschlangenprüfung',MalwareBlocker:'Dateifilter',DownloadCleaner:'Downloadbereinigung',
      BlacklistSynchronizer:'Listenabgleich',Seeker:'Ersatzsuche',CustomFormatScoreSyncer:'Formatpunkte'};
    const hours=choose(tools,'Zeitraum',{'24':'24 Stunden','168':'7 Tage','720':'30 Tage','8760':'365 Tage'});
    hours.value='168';
    const term=field(filters,'Titel oder Profil'),instance=choose(filters,'Profil',{'':'Alle Profile'}),
      kind=choose(filters,'Typ',{'':'Alle Formate',movie:'Filme',episode:'Folgen'}),
      sort=choose(filters,'Sortieren nach',{at:'Zeit',title:'Titel',profile:'Qualitätsprofil',name:'Dienst',
       type:'Typ',previous:'Bisher',score:'Jetzt',goal:'Ziel',gain:'Verbesserung'}),
      descending=field(filters,'Absteigend',true,'checkbox');
    let order=[],drag=null,generation=0;
    const store='ba.cleanup.dashboard26';
    try{const parsed=JSON.parse(localStorage.getItem(store));if(Array.isArray(parsed))order=parsed.filter(k=>Object.hasOwn(names,k));}catch{}
    order=[...new Set([...order,...Object.keys(names)])];
    const stamp=t=>t?new Date(t).toLocaleString('de-DE'):'–';
    function render(data){
      cards.replaceChildren();
      const move=(from,to)=>{
        if(!order.includes(from)||to<0||to>=order.length)return;
        order.splice(order.indexOf(from),1);order.splice(to,0,from);
        try{localStorage.setItem(store,JSON.stringify(order));}catch{}
        render(data);
      };
      for(const [i,k] of order.entries()){
        const job=data.byType[k];if(!job)continue;
        const card=div(cards,'record');card.draggable=true;
        card.ondragstart=()=>{drag=k;};card.ondragend=()=>{drag=null;};
        card.ondragover=e=>{if(drag)e.preventDefault();};
        card.ondrop=e=>{e.preventDefault();move(drag,i);drag=null;};
        el(card,'h4',names[k]);info(card,job.completed+' erfolgreich · '+job.failed+' fehlgeschlagen');
        info(card,'Zuletzt '+stamp(job.lastRunAt)+(job.lastRunError?' · '+job.lastRunError:''));
        info(card,'Frühestens '+stamp(job.nextRunAt));
        if(i)button(card,'Nach vorn · '+names[k],()=>move(k,i-1));
        if(i<order.length-1)button(card,'Nach hinten · '+names[k],()=>move(k,i+1));
      }
    }
    async function refresh(offset=0){
      const seq=++generation;
      const d=await plus('dashboard26',{hours:Number(hours.value),q:term.value,sort:sort.value||'at',
        type:kind.value||'',offset,instance:instance.value||'',descending:descending.checked});
      if(seq!==generation)return;
      render(d.jobs);
      const current=instance.value;instance.replaceChildren();el(instance,'option','Alle Profile').value='';
      for(const profile of d.profiles)el(instance,'option',profile.name).value=profile.id;
      instance.value=current||'';
      report.replaceChildren();info(report,d.total+' Verbesserungen im Zeitraum');
      for(const r of d.upgrades){
        const item=div(report,'record');el(item,'strong',r.title);
        info(item,[stamp(1000*r.at),r.name,r.profile,r.dry?'Testlauf':'Betrieb',r.previous+' → '+r.score+' (+'+r.gain+')','Ziel '+r.goal].join(' · '));
      }
      if(offset>0)button(report,'Zurück',()=>refresh(offset-50));
      if(offset+50<d.total)button(report,'Weiter',()=>refresh(offset+50));
    }
    button(tools,'Übersicht aktualisieren',()=>refresh());
    button(tools,'Reihenfolge zurücksetzen',()=>{order=Object.keys(names);try{localStorage.removeItem(store);}catch{}return refresh();});
    button(filters,'Verbesserungen filtern',()=>refresh());
    info(pane,'Geplante Prüfungen einschließlich Testläufen. Medienfenster, Sperren und Freigaben können den nächsten Lauf verschieben.');
  }
  dashboard26(diagnostics);
  local(diagnostics,s);arr(diagnostics);changes(diagnostics);seed(diagnostics,s);cross(diagnostics,s);
  guards(diagnostics);
  clientChecks(diagnostics);
  function settings25(parent,fields,descriptions){
    const readers={};
    for(const [k,v] of Object.entries(fields)){
      const type=typeof v==='boolean'?'checkbox':typeof v==='number'?'number':'text';
      const f=field(parent,(descriptions[k]||arrWord(k))+(Array.isArray(v)?' (Komma)':''),Array.isArray(v)?v.join(', '):v,type);
      readers[k]=()=>Array.isArray(v)?splitList(f.value):type==='checkbox'?f.checked:type==='number'?Number(f.value):f.value.trim();
    }
    return ()=>Object.fromEntries(Object.entries(readers).map(([k,f])=>[k,f()]));
  }
  function service25(parent){
    const pane=panel(parent,'Netzwerk und Updates der Bereinigung'),out=div(pane);
    async function transport(d){
      out.replaceChildren();
      const get=settings25(out,d.config,{retries:'Wiederholungen bei HTTP 429 und 502–504 für lesende Arr- und Clientabfragen',timeout:'Antwortzeit in Sekunden',
        agent:'Browserkennung (optional)',verify:'TLS-Zertifikate prüfen',probe:'HTTPS-Prüfziel vor der Bereinigung (optional)',
        history:'Aufbewahrung der Clientmeldungen in Tagen',updates:'Über GitHub täglich auf neue Versionen prüfen und Aktualisierungen melden'});
      button(out,'Netzwerkeinstellungen speichern',async()=>{
        const c=get();if(!c.verify&&!confirm('Die Zertifikatsprüfung für die Bereinigung deaktivieren? Zugangsdaten könnten abgefangen werden.'))return;
        await transport(await plus('transport_save',{config:c,revision:d.revision,insecure:!c.verify}));
      });
    }
    button(pane,'Netzwerkeinstellungen laden',async()=>transport(await plus('transport')));
    const box=panel(parent,'Prüfordner, SABnzbd und Clientzugänge'),list=div(box);
    async function profile(node,d){
      node.replaceChildren();const stamp={name:d.name,revision:d.revision};
      info(node,d.name+' · '+d.kind);
      if(d.options.link){const a=el(node,'a','Im Browser öffnen');a.href=d.options.link;a.rel='noopener noreferrer';a.target='_blank';}
      const values={...d.options};
      if(d.kind!=='sabnzbd')for(const k of ['failed','retry','auto_failed','purge','blocked'])delete values[k];
      info(node,'Prüfordner liegen relativ zum bestätigten Download-Mount. Die Verschiebung nutzt .books-audio-review im selben Eingang und benötigt den zusätzlichen Schreib-Mount /music-cleanup. Dateien mit Verknüpfungen bleiben geschützt.');
      const get=settings25(node,values,{enabled:'Clientpflege aktivieren',dry:'Nur simulieren',link:'Externer Link',basic:'Optionaler Benutzer für vorgeschaltete HTTP-Anmeldung',
        paused:'Diese Clientverbindung für die Bereinigung pausieren, einschließlich Seeding und Arr-Abgleich',proxy_header:'HTTP-Anmeldung separat als X-Proxy-Authorization senden (nur mit passend konfiguriertem HTTPS-Proxy)',
        schedule:'Prüfintervall in Minuten',roots:'Unterordner des Eingangs',mapping:'Clientpfade zum Eingang, z. B. /downloads/audio => Musik',exclude:'Ausnahmen als Pfad- oder Namensmuster',delay:'Mindestalter in Tagen',
        hold:'Prüffrist in Tagen',orphans:'Nach unbeanspruchten Dateien suchen',move:'Unbeanspruchte Dateien automatisch zur Prüfung verschieben',
        expire:'Geprüfte Altdateien nach der Frist endgültig löschen',failed:'Fehlgeschlagene Downloads entfernen können',retry:'Fehlgeschlagene Downloads erneut anbieten',
        purge:'Fehlgeschlagene Downloads mit Dateien zur Löschung vorlegen',blocked:'Gesperrte Namensmuster abgeschlossener Downloads',auto_failed:'Fehler automatisch aus dem Verlauf entfernen und Dateien behalten'});
      const secret=field(node,d.auth?'HTTP-Passwort (leer zum Behalten)':'HTTP-Passwort','','password');
      button(node,'Clientpflege speichern',async()=>{
        const options={...d.options,...get()};
        if(!options.dry&&!confirm('Clientpflege im Echtbetrieb aktivieren?'+(options.expire?' Nach der Prüffrist werden markierte Dateien endgültig gelöscht.':'')))return;
        await profile(node,await plus('service25_save',{...stamp,options,password:secret.value,confirm:true}));
      });
      if(d.blocked)button(node,'Unklaren Auftrag quittieren',async()=>{
        if(confirm('Tatsächlichen Stand im Client geprüft?'))await profile(node,await plus('service25_ack',{...stamp,confirm:true}));
      });
      const report=div(node);
      if(d.kind==='amule'){
        const page=div(node);
        async function amule(offset){
          const x=await plus('service25_amule',{...stamp,offset});
          page.replaceChildren();
          info(page,x.total+' Einträge · '+x.unresolved+' ohne Pfad · Detailabfrage ab '+(x.offset+1));
          for(const row of x.rows)info(page,[row.name,row.category,row.state,row.folder||'Kein Pfad'].filter(Boolean).join(' · '));
          if(offset)button(page,'Vorherige acht Pfade prüfen',()=>amule(offset-8));
          if(x.unresolved&&offset<992)button(page,'Weitere acht Pfade prüfen',()=>amule(offset+8));
        }
        button(node,'aMule-Aufträge und Freigaben öffnen',()=>amule(0));
      }
      function show(r,active){
        report.replaceChildren();if(!r.rows)return;
        info(report,(r.executed?(d.options.dry?'Simuliert · ':'Ausgeführt · ')+r.executed+' · ':'')+r.rows.length+' Aktionen');
        const words={move:'In Prüfungsordner verschieben',restore:'Wiederherstellen',expire:'Endgültig löschen',retry:'Erneut versuchen',remove:'Verlaufseintrag entfernen',purge:'Download mit Dateien löschen',blocked:'Gesperrte Datei löschen'};
        for(const row of r.rows){
          const item=div(report,'record');info(item,row.label);
          if(active)button(item,(d.options.dry?'Simulieren · ':'')+words[row.op],async()=>{
            if(!d.options.dry&&!confirm(words[row.op]+' für '+row.label+'?'))return;
            show(await plus('service25_apply',{...stamp,token:row.token,confirm:true}),false);
          });else info(item,words[row.op]);
        }
      }
      show(d.report,false);
      button(node,'Prüfung starten',async()=>show(await plus('service25_preview',stamp),true));
    }
    button(box,'Profile öffnen',async()=>{
      const d=await plus('service25_list');list.replaceChildren();
      if(!d.names.length)info(list,'Zuerst einen Downloadclient anlegen.');
      for(const name of d.names){
        const root=div(list);
        button(list,name,async()=>profile(root,await plus('service25_load',{name})));
      }
    });
  }
  service25(diagnostics);
  function beetsWorkspace(parent){
    const box=panel(parent,'Beets-Bibliothek und Importstudio'),out=div(box);
    const api=(op,p={})=>plus('beets25_'+op,p);
    const result=(p,r)=>el(p,'pre',JSON.stringify(r,null,2));
    const links=(p,row)=>{
      for(const [name,values] of Object.entries(row.sources||{})){
        const append=(kind,url)=>{
          const a=el(p,'a',name+' · '+kind+' ↗');a.href=url;a.rel='noopener noreferrer';a.target='_blank';
        };
        for(const [key,value] of Object.entries(values)){
          if(!['track','artist','album'].includes(key))continue;
          if(name==='spotify'&&/^[a-zA-Z0-9]{22}$/.test(value))append(key,'https://open.spotify.com/'+key+'/'+value);
          if(!/^[1-9]\d{0,14}$/.test(value))continue;
          if(name==='tidal')append(key,'https://tidal.com/browse/'+key+'/'+value);
          if(name==='discogs'&&key!=='track')append(key,'https://www.discogs.com/'+(key==='album'?'release':key)+'/'+value);
        }
      }
      if(/^[a-f\d-]{36}$/i.test(row.mb_albumid||'')){
        const link=el(p,'a','MusicBrainz ↗');link.href='https://musicbrainz.org/release/'+row.mb_albumid;link.rel='noopener noreferrer';link.target='_blank';
      }
    };
    async function refresh(){draw(await api('status'));}
    button(box,'Bibliothek öffnen',refresh);
    function draw(d){
      out.replaceChildren();
      const c=d.config;
      info(out,'Profil '+c.profile+' · '+c.database+' · '+c.directory+' · '+d.tagged+' vollständig getaggte Eingänge');
      info(out,'Integrierte Funktionsvorlage · '+d.reference);
      const opts=panel(out,'Profil und Importregeln'),form=div(opts,'schedule-fields');
      info(opts,'Datenbank und Arbeitsordner liegen im privaten Beets-Verzeichnis. Für einen leeren Katalog einen neuen Profilnamen wählen. Für eine vorhandene Datenbank die SQLite-Datei in das Profil einbinden. Der erste Zugriff erstellt vor der Migration eine Sicherung.');
      const {overlay,...basicFields}=c;
      const get=settings25(form,basicFields,{
        profile:'Profil',database:'Datenbankname',directory:'Musikunterordner',tmp:'Ordner für Arbeitskopien',config:'Beets-Konfigurationsdatei',
        wait:'Maximale Wartezeit auf Datenbanksperren in Sekunden',console:'Beets-Konsole aktivieren',start:'Startordner der Konsole',
        parallel:'Parallele Vorschauen (1–4)',bootlegs:'Eingänge unverändert übernehmen, auch Bootlegs',preview:'Eingänge nur prüfen',
        auto:'Vollständige Alben mit eindeutiger Ausgabe übernehmen',ignore:'Ausgelassene Dateimuster',delay:'Beruhigungszeit in Sekunden',
        online:'MusicBrainz-Suche und Abruf von Bildern für übermittelte Kennungen, Titel und Interpreten erlauben',
        scan:'Fehlende Lidarr-Alben im Beets-Katalog nachtragen',minutes:'Katalogabgleich in Minuten',lyrics:'Liedtexte für verwaltete Kopien nachpflegen',
        lyrics_minutes:'Intervall für Liedtexte in Minuten',replace_lrc:'Vorhandene LRC-Dateien ersetzen',embed:'Texte in eigene Kopien einbetten',
        providers:'Zusätzliche aktivierte Bildquellen',destinations:'Unterordner der Bibliothek je Eingang, z. B. Uploads/Rock => Rock/Neu'
      });
      info(opts,'Verfügbare Bildquellen · '+d.sources.join(' · '));
      const yamlEdit=el(opts,'label','Zusätzliche Beets-Einstellungen als YAML (ignore und match)');
      const overlayField=el(yamlEdit,'textarea');
      overlayField.rows=6;overlayField.value=overlay||'';
      overlayField.placeholder="ignore: ['*.bak']\nmatch:\n  strong_rec_thresh: 0.04\n  rec_gap_thresh: 0.10";
      const active=div(opts);
      button(opts,'Aktive Beets-Plugins prüfen',async()=>{
        const providers=await api('plugins');
        active.replaceChildren();
        info(active,'Beets '+providers.version+' · '+providers.installed.length+' aktive Plugins');
        if(!providers.enabled)info(active,'Zusätzliche Plugins sind auf dem Host deaktiviert.');
        for(const x of providers.installed)info(active,[x.name,x.provider].filter(Boolean).join(' · '));
      });
      button(opts,'Profil speichern',async()=>{
        const cfg={...get(),overlay:overlayField.value};
        if(!confirm('Diese Einstellungen und Regeln für die ausgewählten Eingänge übernehmen?'))return;
        draw(await api('save',{config:cfg,revision:d.revision,confirm:true}));
      });
      el(panel(opts,'Einstellungen als YAML'),'pre',d.yaml);
      downloadText(opts,'Beets-Profil.yaml',d.yaml,'application/yaml');
      const redis=panel(opts,'Redis-Auftragsverwaltung'),rr=div(redis);
      button(redis,'Verbindung anzeigen',async()=>{
        const r=await api('redis',{op:'load'});
        rr.replaceChildren();
        const active=field(rr,'Redis verwenden',r.enabled,'checkbox'),url=field(rr,'TLS-Adresse (rediss://Host:Port)',r.url),
          account=field(rr,'Benutzername',r.user),password=field(rr,'Kennwort (leer zum Behalten)','','password');
        button(rr,'Prüfen und speichern',async()=>{
          await api('redis',{op:'save',revision:r.revision,enabled:active.checked,url:url.value,user:account.value,password:password.value});
          password.value='';info(rr,'Verbindungseinstellung gespeichert.');
        });
      });
      const quick=panel(out,'Katalog durchsuchen'),q=field(quick,'Beets-Suche, z. B. artist:Queen year:1975..'),
        type=choose(quick,'Suche nach',{tracks:'Titeln',albums:'Alben'}),hits=div(quick),player=div(quick),chart=div(player);
      const audio=el(player,'audio');audio.controls=true;audio.preload='none';
      let serial=0,activeSession=null;
      function requestId(){
        const values=new Uint8Array(16);
        if(!window.crypto?.getRandomValues)return null;
        window.crypto.getRandomValues(values);
        return Array.from(values,n=>n.toString(16).padStart(2,'0')).join('');
      }
      async function stats(){
        const data=await api('stats');hits.replaceChildren();
        info(hits,'Beets '+data.version+' · '+data.albums+' Alben · '+data.artists+' Interpreten · '+data.labels+' Labels · '+data.tracks+' Titel');
        info(hits,Math.floor(data.runtime/3600)+' h '+Math.floor((data.runtime%3600)/60)+' min · ca. '+Math.round(data.size/1048576)+' MiB im Katalog · '+Math.round(data.managedBytes/1048576)+' MiB verwaltete Kopien');
        info(hits,data.directory);
      }
      async function image(parent,link){
        const art=await api('art',{link});
        const pic=await createImageBitmap(new Blob([Uint8Array.from(atob(art.jpeg),v=>v.charCodeAt(0))],{type:'image/jpeg'}));
        const cv=el(parent,'canvas');cv.width=pic.width;cv.height=pic.height;cv.getContext('2d').drawImage(pic,0,0);cv.setAttribute('aria-label','Cover von '+art.name);pic.close();
      }
      const art=div(player);
      async function artistDetail(name,offset=0){
        const seq=++serial,data=await api('artist',{name,offset});
        if(seq!==serial)return;
        hits.replaceChildren();
        el(hits,'h3',data.artist);
        info(hits,data.albums+' Alben · '+data.tracks+' Titel · '+Math.round(data.length/60)+' Minuten');
        if(data.last)info(hits,'Zuletzt hinzugefügt · '+new Date(data.last*1000).toLocaleString('de-DE'));
        for(const row of data.rows){
          const item=div(hits,'record');
          info(item,[row.album,row.year||'',row.count+' Titel',Math.round(row.length/60)+' min'].filter(Boolean).join(' · '));
          if(row.id)button(item,'Album öffnen',()=>{q.value='album_id:'+row.id;type.value='tracks';return search();});
        }
        if(offset)button(hits,'Zurück',()=>artistDetail(name,offset-50));
        if(data.more)button(hits,'Weiter',()=>artistDetail(name,offset+50));
        button(hits,'Zurück zur Suche',()=>search());
      }
      const wave=async(id,p)=>{
        const d=await api('wave',{id});const cv=el(p,'canvas');cv.width=240;cv.height=50;cv.setAttribute('aria-label','Wellenform der ersten 15 Sekunden');
        const g=cv.getContext('2d'),width=cv.width/d.peaks.length;g.fillStyle='#3875ce';d.peaks.forEach((v,i)=>g.fillRect(i*width,25-v*24,Math.max(1,width-1),Math.max(1,v*48)));
      };
      async function search(offset=0){
        const seq=++serial;
        const session=requestId();activeSession=session;
        let data;
        try{data=await api('query',{q:q.value,albums:type.value==='albums',offset,...(session?{session}:{})});}
        finally{if(seq===serial)activeSession=null;}
        if(serial!==seq)return;
        hits.replaceChildren();
        if(data.cancelled){info(hits,'Suche beendet.');return;}
        info(hits,'Ab Treffer '+(offset+1)+' · '+data.rows.length+' Ergebnisse');
        for(const row of data.rows){
          const line=div(hits,'record');
          info(line,[row.track||'',row.title||row.album,row.artist||row.albumartist,row.title?row.album:'',row.label,row.year||'',row.genre].filter(Boolean).join(' · '));
          links(line,row);
          if(row.artist||row.albumartist)button(line,'Interpret öffnen',()=>artistDetail(row.artist||row.albumartist));
          button(line,'Album öffnen',()=>{q.value='album_id:'+(row.album_id||row.id);type.value='tracks';return search();});
          if(row.audio||row.listen){
            button(line,row.audio?'Abspielen':'Hörkopie prüfen und abspielen',async()=>{
              if(!row.audio&&!confirm('Für die Wiedergabe eine geprüfte Kopie aus dem Lidarr-Ordner auf der NVMe anlegen? Eine vorherige Hörkopie wird ersetzt.'))return;
              const id=row.audio||(await api('listen',{track:row.listen,confirm:true})).id;
              if(seq!==serial)return;
              audio.src='/api/care-audio/'+id;chart.replaceChildren();info(chart,row.artist+' · '+row.title);
              wave(id,chart).catch(()=>info(chart,'Keine Wellenform verfügbar.'));
              await audio.play();
            });
            if(row.audio)button(line,'Cover öffnen',async()=>{
              const r=await api('cover',{id:row.audio});art.replaceChildren();
              const cv=el(art,'canvas');cv.width=cv.height=r.size;
              cv.getContext('2d').putImageData(new ImageData(Uint8ClampedArray.from(atob(r.rgba),v=>v.charCodeAt(0)),r.size,r.size),0,0);
            });
          }
          if(row.mb_albumid&&c.online)button(line,'Titelbild laden',()=>image(line,row.mb_albumid));
          if(row.title)info(line,[row.format,Math.round(row.bitrate/1000)+' kbit/s',row.samplerate+' Hz',row.length+' s'].join(' · '));
        }
        if(offset)button(hits,'Zurück',()=>search(offset-50));
        if(data.more)button(hits,'Weiter',()=>search(offset+50));
        button(hits,'Wellenformen dieser Seite vorladen',async()=>{
          for(const row of data.rows){if(serial!==seq)return;if(!row.audio)continue;const line=div(hits);info(line,row.title);await wave(row.audio,line);}
        });
      }
      button(quick,'Statistik anzeigen',stats);button(quick,'Suchen',()=>search());
      button(quick,'Dateigrößen exakt messen',async()=>{
        if(!confirm('Dateieigenschaften aller Katalogtitel im Profil und auf der Medienplatte prüfen? Die Platte kann dabei anlaufen.'))return;
        const v=await api('measure',{confirm:true});
        info(hits,v.size.toLocaleString('de-DE')+' Bytes · '+v.tracks+' Titel · '+v.files+' eigenständige Dateien · '+v.skipped+' übersprungen');
      });
      button(quick,'Zuletzt hinzugefügt',()=>{q.value='added-';type.value='albums';return search();});
      button(quick,'Suche abbrechen',async()=>{
        serial++;hits.replaceChildren();q.value='';q.focus?.();
        const session=activeSession;activeSession=null;
        if(session)await api('cancel',{session});
      });
      player.setAttribute('aria-label','Bibliotheksplayer');
      player.className='beets-player';
      const leave=button(player,'Vollbild beenden',async()=>{
        if(document.fullscreenElement)await document.exitFullscreen();
        else if(document.webkitFullscreenElement)document.webkitExitFullscreen();
        else modal?.close();
      });
      let modal=null;leave.hidden=true;
      player.onfullscreenchange=player.onwebkitfullscreenchange=()=>{
        leave.hidden=!(document.fullscreenElement||document.webkitFullscreenElement);
      };
      button(player,'Player vergrößern',async()=>{
        if(modal||document.fullscreenElement===player||document.webkitFullscreenElement===player)return;
        if(player.requestFullscreen)try{await player.requestFullscreen();return;}catch{}
        if(player.webkitRequestFullscreen)try{await player.webkitRequestFullscreen();return;}catch{}
        const dialog=el(quick,'dialog');
        if(dialog.showModal){
          modal=dialog;leave.hidden=false;
          dialog.className='beets-mobile-player';dialog.setAttribute('aria-label','Bibliotheksplayer');
          player.after(dialog);dialog.appendChild(player);
          dialog.onclose=()=>{dialog.before(player);dialog.remove();modal=null;leave.hidden=true;};
          dialog.showModal();return;
        }
        dialog.remove();
        throw Error('Vollbild ist auf diesem Gerät nicht verfügbar.');
      });
      const cabinet=panel(out,'Sicherung und Katalogpflege'),jobs=div(cabinet);
      button(cabinet,'SQLite-Sicherung anlegen',async()=>{const r=await api('backup');info(jobs,r.file||'Noch keine Datenbank vorhanden.');});
      button(cabinet,'Fehlendes Lidarr-Album nachtragen',async()=>{
        if(confirm('Die nächste ausstehende Ausgabe in Beets aufnehmen?'))result(jobs,await api('sync',{confirm:true}));
      });
      button(cabinet,'Dubletten suchen',async()=>{
        const data=await api('duplicates');jobs.replaceChildren();info(jobs,data.rows.length+' Dublettengruppen');
        for(const row of data.rows){
          const card=div(jobs);info(card,row.album.albumartist+' · '+row.album.album+' · '+row.ids.length+' Einträge');
          button(card,'Im Katalog vereinen',async()=>{
            if(!confirm('Doppelte Datensätze nach Sicherung zusammenführen und Dateien behalten?'))return;
            result(card,await api('duplicates',{proof:data.proof,ids:row.ids,confirm:true}));
          });
          const copies=div(card);
          button(card,'Ältere Profilkopien auf identische Dateien prüfen',async()=>{
            const plan=await api('prune_duplicates',{ids:row.ids});
            copies.replaceChildren();
            info(copies,'Neueste Ausgabe #'+plan.newest+' bleibt erhalten. Nur die jeweils ausgewählte ältere Kopie wird entfernt. Die Datenbanksicherung enthält keine Audiodateien.');
            for(const x of plan.candidates){
              button(copies,'Ältere Kopie #'+x.album+' entfernen · '+x.tracks+' Titel · '+x.size+' Bytes',async()=>{
                if(!confirm('Profilkopie #'+x.album+' aus dem Katalog entfernen und deren '+x.tracks+' identische Dateien endgültig löschen? Die Originalquellen bleiben erhalten.'))return;
                const done=await api('prune_duplicates',{ids:row.ids,proof:plan.proof,album:x.album,confirm:true,delete_confirm:true});
                card.replaceChildren();info(card,done.removed+' Titel entfernt. Katalog gesichert unter '+done.backup+'. Für weitere Aktionen erneut suchen.');
              });
            }
          });
        }
      });
      button(cabinet,'Fehlende Dateien prüfen',async()=>{
        const data=await api('orphans');jobs.replaceChildren();info(jobs,data.rows.length+' fehlende Titel im verwalteten Ordner');
        for(const row of data.rows)info(jobs,row.artist+' · '+row.title);
        if(data.rows.length)button(jobs,'Datensätze entfernen',async()=>{
          if(!confirm('Nur die angezeigten verwaisten Katalogeinträge nach Sicherung entfernen?'))return;
          result(jobs,await api('orphans',{proof:data.proof,confirm:true}));
        });
      });
      if(c.console){
        const term=panel(out,'Beets-Konsole'),cmd=field(term,'Befehl','help'),dest=div(term);let cwd=c.start;
        button(term,'Befehl ausführen',async()=>{
          const line=cmd.value;
          const r=await api('terminal',{line,cwd});cwd=r.cwd||cwd;
          info(dest,cwd+' > '+line);result(dest,r);
          if(r.proof)button(dest,'Angezeigten Import ausführen',async()=>{
            if(confirm('Diese Auswahl in Beets übernehmen?'))result(dest,await api('terminal',{line,confirm:true,proof:r.proof}));
          });
        });
      }
      const review=panel(out,'Eingänge und Zuordnung'),nodes=div(review),choices=new Map(),files=new Map();
      const folders=new Map([['',nodes]]),markedFolders=new Map();
      const capture=(where,entry)=>{
        const x=field(where,entry.file+' · '+entry.status+(entry.managed?' · in Beets':''),false,'checkbox');
        x.disabled=!entry.editable;choices.set(entry.id,x);files.set(entry.id,entry);
      };
      for(const [name,folder] of Object.entries(d.folders)){
        let path='',node=nodes;
        for(const part of name.split('/')){
          path=path?path+'/'+part:part;
          if(!folders.has(path))folders.set(path,panel(node,part));
          node=folders.get(path);
        }
        info(node,folder.rows.length+' Dateien · '+folder.tagged+' mit Tags · '+folder.managed+' in Beets');
        if(folder.rows.length)markedFolders.set(name,field(node,'Gesamten Eingang für Papierkorb markieren (ohne Unterordner)',false,'checkbox'));
        for(const row of folder.rows)capture(node,row);
        button(node,'Ordner auswählen',()=>folder.rows.forEach(r=>{const x=choices.get(r.id);if(!x.disabled)x.checked=true;}));
        button(node,'Pfade kopieren',()=>navigator.clipboard.writeText(folder.rows.map(r=>name+'/'+r.file).join('\n')));
      }
      const ids=()=>Array.from(choices).filter(([id,x])=>x.checked&&!x.disabled).map(([id])=>id);
      button(review,'Alle überwachten Eingänge neu prüfen',async()=>draw(await api('rescan',{ids:[]})));
      button(review,'Ausgewählte Alben neu zuordnen',async()=>{
        if(!ids().length)throw Error('Titel eines überwachten Eingangs auswählen.');
        draw(await api('rescan',{ids:ids()}));
      });
      button(review,'Auswahl leeren',()=>choices.forEach(x=>x.checked=false));
      const duplicate=choose(review,'Bei doppelten Alben',{skip:'Überspringen',keep:'Beide behalten',merge:'Fehlende Titel vereinen',replace:'Vorherigen Katalogeintrag nach Sicherung ersetzen'});
      const target=field(review,'Zielunterordner für diese Auswahl (leer für Eingangsregeln)','');
      const plugins=panel(review,'Bearbeitung auf unabhängigen Kopien');
      const getActions=settings25(plugins,d.actions,{articles:'Artikel ans Ende des Interpreten verschieben',albumtype:'Albumtyp ergänzen',scrub:'Vorhandene Tags entfernen und nur ausgewählte Felder übernehmen',
        zero:'Leeren (Feldnamen)',derive:'Felder aus Dateinamen ableiten',expression:'Titelvorlage, z. B. artist.upper() + " - " + title',
        key:'Musikalische Tonart aus Abschnitten der Aufnahme schätzen',embed:'Liedtexte einbetten',lrc:'Synchronisierte LRC-Datei ergänzen',replace:'Vorhandene LRC-Datei ersetzen',
        cover:'Coverquelle (Release-ID, Spotify, Bandcamp, Discogs oder Plugin:Kennung)',cover_size:'Covergröße in Pixeln (128, 256, 500, 800, 1024, 1500)',convert:'FLAC und freigegebene Zusatzformate in MP3 umwandeln',mp3_quality:'MP3-Qualität 0–9 (0 ist die höchste Qualität)',flac_level:'FLAC-Komprimierung 0–12 (−1 lässt FLAC unverändert). Zusatzformate werden ohne MP3-Auswahl als FLAC übernommen.',rename:'Datei nach Nummer und Titel benennen',gain:'ReplayGain ermitteln'});
      info(plugins,'Felder · '+d.fields.join(', '));
      const text=el(plugins,'textarea');text.rows=8;text.placeholder='Tagänderungen als JSON je Dateikennung';
      const changes=()=>text.value.trim()?JSON.parse(text.value):{};
      const fill=values=>text.value=JSON.stringify(values,null,2);
      button(plugins,'Auswahl in Editor öffnen',async()=>{
        const v=await api('preview',{ids:ids(),actions:getActions()});fill(Object.fromEntries(v.rows.map(r=>[r.id,r.tags])));
      });
      button(plugins,'Für externen Editor herunterladen',()=>{
        const link=el(plugins,'a','Tags.json');link.href=URL.createObjectURL(new Blob([text.value],{type:'application/json'}));link.download='Tags.json';link.click();setTimeout(()=>{URL.revokeObjectURL(link.href);link.remove();},3000);
      });
      const input=field(plugins,'Bearbeitete JSON-Datei laden','','file');
      input.onchange=async()=>{if(input.files?.[0]?.size<=120000)text.value=await input.files[0].text();};
      const searchBox=panel(review,'Ausgabe online vergleichen'),artist=field(searchBox,'Interpret'),album=field(searchBox,'Album'),mbid=field(searchBox,'MusicBrainz-Ausgabe'),candidates=div(searchBox),match=div(searchBox);
      async function release(id){
        const v=await api('release',{id,ids:ids()});match.replaceChildren();mbid.value=v.id;
        info(match,'♫ '+v.artist+' · '+v.title+' · '+v.tracks.length+' Titel');
        for(const link of v.identifiers||[]){
          if(!/^https:\/\//.test(link))continue;
          const a=el(match,'a',link+' ↗');a.href=link;a.rel='noopener noreferrer';a.target='_blank';
        }
        for(const link of [v.id,...v.urls]){
          const brand=link===v.id?'♫ MusicBrainz':/^https:\/\/open\.spotify\.com\//.test(link)?'◉ Spotify':link.includes('bandcamp.com/')?'◩ Bandcamp':'◍ Discogs';
          button(match,brand+' · Bild · '+link,()=>image(match,link));
        }
        const decisions=[];
        for(const item of v.matches||[]){
          const opts={'':'Nicht zuordnen'};
          for(const t of item.choices)opts[t.id]=t.disc+' / '+t.track+' · '+t.title+' · '+t.score+' % · '+(t.difference==null?'Laufzeit fehlt':t.difference+' ms')+' · bisher '+(t.position||'–');
          const select=choose(match,item.file,opts);select.value=item.suggested||'';decisions.push([item.id,select]);
        }
        button(match,'Vorschläge im Editor öffnen',()=>{
          const values={},used=new Set();
          for(const [id,select] of decisions){
            const t=v.tracks.find(r=>r.id===select.value);if(!t||used.has(t.id))throw Error('Titel eindeutig zuordnen.');
            used.add(t.id);values[id]={artist:t.artist,albumartist:v.artist,album:v.title,title:t.title,tracknumber:String(t.track),discnumber:String(t.disc),musicbrainz_albumid:v.id,musicbrainz_trackid:t.recording,musicbrainz_releasetrackid:t.id};
          }
          fill(values);plugins.open=true;
        });
      }
      button(searchBox,'Nach Ausgaben suchen',async()=>{
        const v=await api('candidates',{artist:artist.value,album:album.value});candidates.replaceChildren();
        for(const r of v.rows)button(candidates,[r.artist,r.title,r.date,r.country,r.tracks+' Titel',r.score+' %'].filter(Boolean).join(' · '),()=>release(r.id));
      });
      button(searchBox,'Ausgabe prüfen',()=>release(mbid.value.trim()));
      const sourceURL=field(searchBox,'Albumadresse von Spotify, Bandcamp, Discogs, Tidal, Beatport oder Deezer','');
      button(searchBox,'Verknüpfte MusicBrainz-Ausgaben suchen',async()=>{
        const v=await api('resolve',{url:sourceURL.value.trim()});candidates.replaceChildren();
        if(!v.rows.length)info(candidates,'Keine verknüpfte Ausgabe gefunden.');
        for(const x of v.rows)button(candidates,[x.title,x.country,x.date,x.id].filter(Boolean).join(' · '),()=>release(x.id));
      });
      const resultBox=div(review);
      async function prepare(unchanged){
        const args={ids:ids(),duplicate:duplicate.value,target:target.value};
        if(!unchanged)Object.assign(args,{actions:getActions(),changes:changes()});
        const data=await api('preview',args);
        resultBox.replaceChildren();
        info(resultBox,data.rows.length+' Titel · '+duplicate.options[duplicate.selectedIndex].text);
        info(resultBox,'Ziel · '+[c.directory,data.target].filter(Boolean).join('/'));
        for(const t of data.rows)result(resultBox,t);
        button(resultBox,'Geprüfte Auswahl importieren',async()=>{
          if(!confirm('Diese Auswahl in die Beets-Bibliothek übernehmen?'))return;
          const outcome=await api('import',{...args,proof:data.proof,confirm:true});
          resultBox.replaceChildren();info(resultBox,outcome.skipped?'Dublette übersprungen':outcome.copied+' Titel übernommen. Bibliothek zum Aktualisieren erneut öffnen.');
        });
      }
      button(review,'Mit unveränderten Tags prüfen',()=>prepare(true));
      button(review,'Bearbeitete Ausgabe prüfen',()=>prepare(false));
      button(review,'Sitzung speichern',async()=>{
        await api('draft',{ids:ids(),duplicate:duplicate.value,actions:getActions(),changes:changes(),target:target.value});
        await refresh();
      });
      function remove(all){
        return async()=>{
          const args={ids:ids(),all},d=await api('trash',args);
          if(!confirm(d.count+' freie Eingangsdateien in den Papierkorb legen?'))return;
          await api('trash',{...args,proof:d.proof,confirm:true});await refresh();
        };
      }
      button(review,'Ausgewählte Eingänge entfernen',remove(false));
      button(review,'Alle in Beets übernommenen Eingänge entfernen',remove(true));
      async function trashFolders(args){
        const selection=await api('trash',args);
        if(!confirm(selection.count+' geprüfte Dateien aus '+selection.folders.join(', ')+' in den Papierkorb legen? Eigene Ordnerregeln bleiben bestehen.'))return;
        await api('trash',{...args,proof:selection.proof,confirm:true});await refresh();
      }
      button(review,'Markierte Eingangsordner entfernen',()=>trashFolders({folders:[...markedFolders].filter(([,x])=>x.checked).map(([k])=>k)}));
      button(review,'Alle vollständig in Beets übernommenen Ordner entfernen',()=>trashFolders({allFolders:true}));
      const history=panel(out,'Importe und Aufträge');
      const sessionResult=div(history);
      async function restoreSession(keys){
        const resultData=await api('open',{keys});
        sessionResult.replaceChildren();
        const selected=resultData.request.ids;
        choices.forEach((x,id)=>x.checked=!x.disabled&&selected.includes(id));
        text.value=JSON.stringify(resultData.request.changes||{},null,2);
        duplicate.value=resultData.request.duplicate||'skip';
        target.value=resultData.request.target||'';
        info(sessionResult,'Gespeicherte Aufnahme · '+selected.length+' Titel. Folgende Angaben gelten nur für die hier gezeigte Übernahme.');
        result(sessionResult,resultData.preview);
        button(sessionResult,'Gespeicherte Übernahme ausführen',async()=>{
          if(!confirm('Diese gespeicherte Zuordnung mit den angezeigten Einstellungen übernehmen?'))return;
          await api('import',{...resultData.request,proof:resultData.preview.proof,confirm:true});await refresh();
        });
      }
      for(const row of d.drafts||[])button(history,row.name+' · '+row.count+' Titel · '+new Date(row.at*1000).toLocaleString('de-DE'),()=>restoreSession([row.key]));
      for(const r of d.receipts){
        const row=div(history);info(row,new Date(r.at*1000).toLocaleString('de-DE')+' · '+r.album+' · '+r.copied+' Titel'+(r.undone?' · zurückgenommen':''));
        if(r.manual_snapshot)info(row,'Für eine Rücknahme die Sicherung prüfen · '+r.manual_snapshot);
        if(!r.undone&&(!['merge','replace'].includes(r.duplicate)||r.snapshot||r.replaced?.length===0)){
          if(r.snapshot)info(row,'Vorherige Alben aus Sicherung wiederherstellen · '+r.snapshot);
          const drop=field(row,'Auch die übernommenen Kopien löschen',false,'checkbox');
          button(row,'Zurücknehmen',async()=>{
            if(!confirm(drop.checked?'Katalogeintrag und verwaltete Kopien löschen?':'Nur den Katalogeintrag entfernen?'))return;
            await api('undo',{folder:r.folder,files:drop.checked,confirm:true});await refresh();
          });
        }
      }
      const matches=[];
      for(const job of d.queue){
        const card=div(history);info(card,[job.name,job.mode,job.status,job.reason].filter(Boolean).join(' · '));
        if(job.status==='preview'){
          button(card,'Gespeicherte Vorschau öffnen',()=>restoreSession([job.key]));
          if(job.matched)matches.push([job.key,field(card,'In Stapel aufnehmen',false,'checkbox')]);
        }
        button(card,'Eingang wieder öffnen',()=>{
          choices.forEach((x,id)=>x.checked=!x.disabled&&job.ids.includes(id));
          review.open=true;
          for(const node of folders.values())if(node.tagName==='DETAILS')node.open=true;
        });
      }
      if(matches.length)button(history,'Stapel prüfen',async()=>{
        const keys=matches.filter(([id,x])=>x.checked).map(([id])=>id);
        const data=await api('batch',{keys});
        sessionResult.replaceChildren();
        result(sessionResult,data.albums);
        button(sessionResult,'Bestätigten Stapel übernehmen',async()=>{
          if(!confirm(data.albums.length+' Alben nacheinander übernehmen? Bei einem Fehler bleiben bereits erfolgte Übernahmen erhalten.'))return;
          await api('batch',{keys,proof:data.proof,confirm:true});await refresh();
        });
      });
      if(Object.keys(d.watch).length)result(history,d.watch);
    }
  }
  const review=panel(root,'Albumprüfung und Arbeitsbibliothek mit Beets','panel podcast-settings');
  beetsWorkspace(review);
  info(review,'Die Arbeitsbibliothek verwendet die geprüften NVMe-Kopien. Der Import in die Hauptbibliothek erfolgt über die Musikfreigabe.');
  uploads(review);stage(review,s);library(review);
  mapperSettings(review);sourceSettings(review);
  const queue=div(review);
  button(review,'Prüfaufträge laden',async()=>{
    const d=await run('beets_jobs');queue.replaceChildren();
    info(queue,d.total+' Prüfaufträge · '+d.pending+' offene Importe');list(queue,d.rows);
  });
};
