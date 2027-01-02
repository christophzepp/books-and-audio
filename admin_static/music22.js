/* No media probes on render. Preview and actual submission are separate operations. */
window.BAmusic22 = async function(root, call) {
  'use strict';
  const names = {new:'Vorgemerkt',waiting:'Wartet',ready:'Vorschau bereit',approved:'Freigegeben',trial:'Test vorgemerkt',
    review:'Prüfung nötig',preparing:'Audioprüfung',quarantine:'Isoliert',sending:'Übermittlung läuft',sent:'Übermittelt',
    held:'Album gesperrt',closed:'Fehlschlag bestätigt',verified:'Bestätigt',uncertain:'Ergebnis offen',gone:'Nicht mehr in der Liste',stopped:'Gestoppt',retry:'Erneuter Versuch',finished:'Erledigt'};
  const date = value=>value ? new Date(value*1000).toLocaleString('de-DE') : 'noch nie';
  const node=(parent,tag,text='',cls='')=>{
    const e=document.createElement(tag); if (cls) e.className=cls;
    e.textContent=text; parent.append(e); return e;
  };
  const block=(parent,cls='')=>node(parent,'div','',cls);
  const note=(parent,text)=>node(parent,'p',text,'help');
  const fold=(parent,label,cls='podcast-settings')=>{
    const e=node(parent,'details','',cls); node(e,'summary',label); return e;
  };
  function button(parent,title,fn,cls='secondary') {
    const b=node(parent,'button',title,cls);
    b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      try{await fn();}catch(e){node(parent,'p',e.message||'Aktion fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(parent,label,value,type='text') {
    const l=node(parent,'label',label), input=node(l,'input');
    input.type=type;
    if(type==='checkbox')input.checked=!!value;
    else input.value=value??'';
    return input;
  }
  function file(name,mime,content) {
    const url=URL.createObjectURL(new Blob([content],{type:mime})), link=document.createElement('a');
    link.download=name;link.href=url;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function ai(parent,reply) {
    for(const song of reply.songs52||[])note(parent,[song.artist,song.title,song.album,'Lidarr #'+song.track].join(' · '));
    note(parent,[reply.reason || reply.error || 'Kein Vorschlag',reply.candidate_id,
      Number.isFinite(reply.confidence)?Math.round(reply.confidence*100)+' %':''].filter(Boolean).join(' · '));
  }
  function profiles(parent){
    const box=fold(parent,'Weitere Downloadclients und Seedregeln','panel podcast-settings');
    note(box,'Profilnamen in den Importregeln als Client und als alternatives Profil eintragen. Das Feld für alternative Profile bleibt beim Hauptzugang von SABnzbd leer.');
    note(box,'Für rTorrent die vollständige XML-RPC-Adresse mit HTTP-Basic-Zugang angeben. Für aMule die amuleapi-Basisadresse und das Passwort verwenden. Beide Profile dienen nur dem Lesen.');
    note(box,'Aktive Torrents bleiben unberührt. Für Soularr wird der tatsächliche Stand in slskd gelesen. Ohne bestätigte Lidarr-ID und Pfadzuordnung gibt es keine automatische Übergabe.');
    const contents=block(box);
    async function show(data){
      contents.replaceChildren();
      const f=block(contents,'schedule-fields');
      const name=field(f,'Clientname in Lidarr',''),kind=node(node(f,'label','Typ'),'select');
      for(const value of data.types)node(kind,'option',value).value=value;
      const url=field(f,'Dienstadresse',''),user=field(f,'Benutzername',''),key=field(f,'API-Schlüssel oder Passwort','','password'),
        category=field(f,'Kategorie','music'),prefix=field(f,'Downloadpfad im Client','/downloads'),
        ratio=field(f,'Seedverhältnis',1,'number'),hours=field(f,'Seedstunden',24,'number');
      key.autocomplete='new-password';
      const draft=window.BAhub74?.take('download',kind);
      if(draft&&data.types.includes(draft.kind)){kind.value=draft.kind;url.value=draft.url;}
      button(contents,'Clientprofil speichern',async()=>show(await call('profile',{name:name.value,kind:kind.value,url:url.value,
        user:user.value,key:key.value,category:category.value,prefix:prefix.value,seed_ratio:Number(ratio.value),seed_hours:Number(hours.value)})));
      for(const item of data.profiles){
        const p=item.profile,row=fold(contents,item.name+' · '+p.kind);
        note(row,[p.url,p.category,p.prefix,'Letzte Prüfung '+date(item.checked)].join(' · '));
        const actions=block(row,'card-actions'), state=block(row);
        button(actions,'Bearbeiten',()=>{
          name.value=item.name;kind.value=p.kind;url.value=p.url;user.value=p.user;key.value='';
          category.value=p.category;prefix.value=p.prefix;ratio.value=p.seed_ratio;hours.value=p.seed_hours;
        });
        button(actions,'Status prüfen',async()=>{
          const report=await call('inspect',{name:item.name});
          state.replaceChildren();note(state,report.count+' Aufträge');
          for(const j of report.entries)note(state,[j.name,j.category,j.state,j.eligible?'Client bereit':'Keine automatische Übergabe'].join(' · '));
        });
        button(actions,'Profil entfernen',async()=>{
          if(confirm('Gespeicherten Zugang für '+item.name+' entfernen?'))await show(await call('profile',{name:item.name,remove:true}));
        });
      }
    }
    const opener=button(box,'Profile öffnen',async()=>show(await call('profiles')));
    if(window.BAhub74?.wants('download')){box.open=true;opener.click();}
  }
  function monitor45(parent){
    const box=fold(parent,'Ordnerwächter für Musikimporte','panel podcast-settings');
    note(box,'Die Wächter prüfen neue Titel im Medienfenster. Quelldateien bleiben geschützt. Jeder Kanal beginnt mit einem echten Testimport für eine eindeutige Lücke. Erst die bestätigte Übernahme erlaubt weitere automatische Importe.');
    const types={folder:'Exklusiver NVMe-Unterordner',tidarr:'Tidarr mit Musikbeleg',sab:'SABnzbd-Musikhistorie'};
    const contents=block(box);
    let dirty=false;
    function show(data,saved=false){
      contents.replaceChildren();
      dirty=false;
      if(saved)node(contents,'p','Ordnerwächter gespeichert.','notice').setAttribute('role','status');
      note(contents,'Downloadpfad '+data.inbox+' · Bei Tidarr bleiben Bücher und Hörspiele reserviert. SABnzbd berücksichtigt nur abgeschlossene Aufträge der Musikkategorie.');
      const cards=block(contents),rows=[],controls=block(contents,'card-actions');
      function add(item={}){
        const fresh=!item.name,kindName=types[item.kind]||types.folder;
        const panel=fold(cards,fresh?'Neuer Ordnerwächter':item.name+' · '+kindName+
          (item.enabled?(item.auto?' · Automatik':' · Prüfung'):' · inaktiv'));
        panel.open=fresh;
        if(!fresh){
          note(panel,['Letzter Lauf '+date(item.at),(item.count??0)+' erfasst',(item.waiting??0)+' wartend',
            (item.verified??0)+' bestätigt',(item.held??0)+' zurückgestellt'].join(' · '));
          if(item.trial)note(panel,item.trial);
          if(item.examples?.length){
            const cases=fold(panel,'Zurückgestellte Pakete · bis zu fünf Beispiele');
            for(const example of item.examples)note(cases,example.folder+' · '+example.reason);
          }else if(item.reason)note(panel,item.reason);
          if(item.error)node(panel,'p',item.error,'notice error');
        }
        const form=block(panel,'schedule-fields'),name=field(form,'Kanalname',item.name||''),
          kind=node(node(form,'label','Eingangsart'),'select'),
          folder=field(form,'Absoluter Ordner im Downloadpfad',item.folder||''),
          interval=field(form,'Prüfintervall in Sekunden',item.interval??3600,'number'),
          age=field(form,'Mindestalter in Sekunden',item.minimum_age??120,'number'),
          enabled=field(form,'Wächter aktiv',item.enabled,'checkbox'),
          auto=field(form,'Eindeutige Lücken automatisch importieren',item.auto,'checkbox');
        for(const [key,label] of Object.entries(types))node(kind,'option',label).value=key;
        kind.value=item.kind||'folder';
        let local=kind.value==='sab'?'':folder.value;
        const changeKind=()=>{
          if(!folder.disabled && folder.value!==data.inbox)local=folder.value;
          folder.disabled=kind.value==='sab';
          folder.value=folder.disabled?data.inbox:local;
        };
        changeKind();
        kind.onchange=()=>{changeKind();dirty=true;};
        form.oninput=()=>{dirty=true;};
        interval.min=300;age.min=120;interval.max=age.max=604800;
        const row={panel,read(){
          const value={name:name.value.trim(),kind:kind.value,folder:kind.value==='sab'?data.inbox:folder.value.trim(),
            interval:Number(interval.value),minimum_age:Number(age.value),enabled:enabled.checked,auto:auto.checked};
          if(!value.name||!Object.hasOwn(types,value.kind))throw Error('Kanalname und Eingangsart prüfen.');
          if(value.kind!=='sab'&&(!value.folder.startsWith(data.inbox+'/')||
            value.folder.slice(data.inbox.length+1).split('/').some(s=>!s||s==='.'||s==='..')))
            throw Error('Einen eigenen absoluten Unterordner unter '+data.inbox+' angeben.');
          if(!Number.isInteger(value.interval)||value.interval<300||value.interval>604800||
            !Number.isInteger(value.minimum_age)||value.minimum_age<120||value.minimum_age>604800)
            throw Error('Prüfintervall von 300 bis 604800 Sekunden und Mindestalter von 120 bis 604800 Sekunden wählen.');
          return value;
        }};
        rows.push(row);
        button(panel,'Wächter entfernen',()=>{
          if(!fresh&&!confirm('Diesen Wächter aus der Liste nehmen? Die Dateien bleiben erhalten. Die Änderung gilt erst nach dem Speichern.'))return;
          rows.splice(rows.indexOf(row),1);
          cards.replaceChildren(...rows.map(r=>r.panel));
          dirty=true;
        });
      }
      for(const entry of data.profiles)add(entry);
      button(controls,'Wächter hinzufügen',()=>{add();dirty=true;});
      button(controls,'Ordnerwächter speichern',async()=>{
        const profiles=rows.map(r=>r.read());
        if(new Set(profiles.map(p=>p.name)).size!==profiles.length)throw Error('Jeder Kanal braucht einen eigenen Namen.');
        const consent=profiles.some(p=>p.enabled&&p.auto)
          ?'Für alle aktiven Automatikkanäle den ersten echten Testimport einer eindeutigen Lücke und nach Bestätigung weitere eindeutige Importe freigeben? Quelldateien bleiben geschützt.'
          :'Die angezeigte Liste der Ordnerwächter speichern? Entfernte Wächter werden gestoppt. Quelldateien bleiben erhalten.';
        if(!confirm(consent))return;
        show(await call('monitor45_save',{revision:data.revision,profiles,confirmed:true}),true);
      },'primary');
    }
    button(box,'Ordnerwächter laden',async()=>{
      if(!dirty||confirm('Ungespeicherte Eingaben verwerfen und die Ordnerwächter neu laden?'))
        show(await call('monitor45_status',{}));
    });
  }
  function inputs(parent){
    const box=fold(parent,'Weitere Eingänge, Takeout und Ersatzquellen','panel podcast-settings');
    note(box,'Jeder Eingang braucht einen exklusiven Unterordner im Downloadpfad. Gemischte Sammlungen und entpackte Takeouts werden als einzelne MP3- und FLAC-Dateien sowie optional als WAV geprüft. Eine Ersatzquelle liefert nur echte Lücken.');
    note(box,'Clientprofile beachten die dort gespeicherte Kategorie und beide Seedziele. Die Automatik setzt zusätzlich die Freigabe nach einem Testimport sowie eindeutige MusicBrainz- und Lidarr-Zuordnungen voraus.');
    const contents=block(box);
    note(box,'Tidarr meldet abgeschlossene Musikaufträge an /api/music/webhook. Nur bestätigte Musikordner werden verwendet. Hörspiele bleiben getrennt.');
    const labels={mixed:'Gemischte Sammlung',takeout:'Entpackter Takeout',fallback:'Ersatzquelle',client:'Downloadclient',tidarr:'Tidarr · nur Musikmeldungen'};
    async function show(){
      const [data,clients]=await Promise.all([call('batch_list'),call('profiles')]);
      contents.replaceChildren();
      const f=block(contents,'schedule-fields'),name=field(f,'Eingangsname',''),kind=node(node(f,'label','Typ'),'select'),
        folder=field(f,'Ordner aus Sicht von Lidarr',''),client=node(node(f,'label','Profil für Downloadclient'),'select'),
        interval=field(f,'Prüfintervall in Sekunden',3600,'number'),active=field(f,'Aktiv',false,'checkbox'),
        age=field(f,'Mindestalter in Sekunden (0 für globale Ruhezeit)',0,'number'),
        automatic=field(f,'Eindeutige Lücken nach Testimport automatisch füllen',false,'checkbox'),
        owner=field(f,'Dieser Ordner ist ausschließlich für diesen Eingang bestimmt',false,'checkbox');
      for(const [k,v] of Object.entries(labels))node(kind,'option',v).value=k;
      node(client,'option','Kein Client').value='';
      for(const item of clients.profiles)node(client,'option',item.name+' · '+item.profile.category).value=item.name;
      button(contents,'Eingang speichern',async()=>{
        await call('batch_profile',{name:name.value,kind:kind.value,client:client.value,folder:folder.value,
              interval:Number(interval.value),minimum_age:Number(age.value),owner:owner.checked,enabled:active.checked,auto:automatic.checked});
        await show();
      });
      for(const [id,p] of Object.entries(data.inputs)){
        const row=fold(contents,id+' · '+labels[p.kind]+(p.enabled?' · aktiv':' · inaktiv'));
        note(row,[p.folder,p.client,p.category,'Letzter Lauf '+date(p.at),p.error].filter(Boolean).join(' · '));
        const actions=block(row,'card-actions');
        button(actions,'Bearbeiten',()=>{
          name.value=id;kind.value=p.kind;folder.value=p.folder;client.value=p.client||'';interval.value=p.interval;
          active.checked=p.enabled;automatic.checked=p.auto;owner.checked=false;age.value=p.minimum_age||0;
        });
        const report=block(row);
        button(actions,'Eingangsbericht',async()=>{
          const data=await call('batch_report',{name:id});
          report.replaceChildren();
          note(report,data.rows.length+' aktuelle Dateien · '+data.bytes+' Byte');
          for(const item of data.rows)note(report,item.name+' · '+(names[item.state]||item.state)+(item.reason?' · '+item.reason:''));
        });
        if(p.enabled&&p.kind!=='tidarr')button(actions,'Nur Vorschau',async()=>{
          const stats=await call('batch_scan',{name:id,preview:true});
          note(report,stats.added+' neue von '+stats.total+' Dateien. Keine Vormerkung gespeichert.');
        });
        if(p.enabled)button(actions,'Dateien vormerken',async()=>{
          const stats=await call('batch_scan',{name:id});
          note(row,stats.added+' neue von '+stats.total+' Dateien. Die Verarbeitung erfolgt im Medienfenster.');
        });
        button(actions,'Eingang entfernen',async()=>{
          if(confirm('Nur den Eingang '+id+' entfernen? Die Dateien bleiben erhalten.')){
            await call('batch_profile',{name:id,remove:true});await show();
          }
        });
      }
      for(const event of data.manifests||[]){
        const el=fold(contents,'Tidarr · '+event.name+' · '+event.count+' Datei(en) · '+event.first);
        button(el,'Meldung verwerfen',async()=>{
          if(confirm('Die Tidarr-Meldung verwerfen? Dateien bleiben erhalten.')){
            await call('batch_dismiss',{id:event.id,confirm:true});await show();
          }
        });
      }
      node(contents,'h4','Offene Eingangs- und Korrekturaufträge · '+data.batch.length);
      note(contents,'Fertige Kopien findest du unter „Metadaten und Einzelimporte mit Beets“.');
      for(const job of data.batch){
        const row=fold(contents,job.name+' · '+(names[job.state]||'In Bearbeitung')+' · '+job.path);
        if(job.reason)note(row,job.reason);
        button(row,'Vormerkung entfernen',async()=>{await call('batch_cancel',{id:job.id});await show();});
      }
    }
    button(box,'Eingänge und Aufträge anzeigen',show);
  }
  function metadata(parent){
    const box=fold(parent,'Metadaten und Einzelimporte mit Beets','panel podcast-settings');
    const rpc=(action,p={})=>call('metadata_'+action,p);
    note(box,'MP3 und FLAC einzeln prüfen. WAV bei Bedarf in den Formaten aktivieren. Für größere Eingänge den eingebundenen Downloadpfad verwenden. Alle Bearbeitungen erfolgen auf unabhängigen NVMe-Kopien.');
    const form=block(box,'schedule-fields'), source=field(form,'Datei für den Upload','','file'),
      existing=field(form,'Einzeldatei im Download- oder Bibliothekspfad','');
    source.accept='.mp3,.flac,.wav';
    const isLibrary=field(form,'Datei aus der Bibliothek nur prüfen',false,'checkbox');
    const buttons=block(box,'card-actions'), state=note(box,''), results=block(box);
    async function upload(f,id,offset){
      if(!f)throw new Error('Zuerst eine MP3-, FLAC- oder WAV-Datei wählen.');
      if(!id)id=(await rpc('start',{name:f.name,size:f.size})).id;
      while(offset<f.size){
        const bytes=new Uint8Array(await f.slice(offset,offset+45000).arrayBuffer());
        let binary='';
        for(let i=0;i<bytes.length;i+=4096)binary+=String.fromCharCode(...bytes.slice(i,i+4096));
        const res=await rpc('chunk',{id,offset,chunk:btoa(binary)});
        if(res.bytes<=offset)throw new Error('Kein Fortschritt beim Upload.');
        offset=res.bytes;
        state.textContent='Upload '+Math.floor(100*offset/f.size)+' %';
      }
      await list();
    }
    function edits(parent,selection,values={}){
      const f=fold(parent,'Korrektur auf neuer Kopie'), controls=block(f,'schedule-fields');
      const labels={album:'Album',albumartist:'Albumkünstler',artist:'Interpret',title:'Titel',discnumber:'CD',tracknumber:'Position'};
      const fields={};
      for(const [key,label] of Object.entries(labels)){
        if(!values.title && ['title','tracknumber','discnumber'].includes(key) && !values.single)continue;
        fields[key]=field(controls,label,values[key]||'');
      }
      note(f,'Leere Felder bleiben unverändert. Die ursprüngliche Arbeitskopie bleibt erhalten.');
      const report=block(f);
      button(f,'Änderungen vergleichen',async()=>{
        const tags=Object.fromEntries(Object.entries(fields).filter(([,v])=>v.value.trim()).map(([k,v])=>[k,v.value.trim()]));
        await compare(report,{ids:selection(),tags});
      });
      if(!values.single){
        const ids=block(f,'schedule-fields'),artist=field(ids,'Künstler-ID','','number'), album=field(ids,'Album-ID','','number');
        button(f,'Album anhand eindeutiger MusicBrainz-IDs vergleichen',()=>compare(report,{ids:selection(),artist:Number(artist.value),album:Number(album.value)}));
      }
    }
    async function compare(report,body){
      report.replaceChildren();
      const plan=await call('batch_preview',body);
      for(const item of plan.changes){
        node(report,'h4',item.name);
        for(const [key,v] of Object.entries(item.after))note(report,key+' · '+(item.before[key]||'–')+' → '+v);
      }
      button(report,'Korrekturen vormerken',async()=>{
        if(confirm('Die angezeigten Metadaten auf '+plan.changes.length+' neuen Kopien ändern?')){
          const stats=await call('batch_apply',{...body,revision:plan.revision});
          state.textContent=stats.added+' Korrekturen im Medienfenster vorgemerkt. Fortschritt unter „Weitere Eingänge“.';
          await list();
        }
      },'primary');
    }
    async function list(){
      const data=await rpc('list');
      results.replaceChildren();
      if(!data.entries.length)note(results,'Keine Arbeitskopien vorhanden.');
      if(data.trash?.length){
        const bin=fold(results,'Papierkorb · '+data.trash.length+' Arbeitskopien');
        note(bin,'Diese Dateien belegen weiterhin Platz auf der NVMe. Nach der Aufbewahrungsfrist kannst du sie endgültig entfernen.');
        for(const entry of data.trash){
          const line=block(bin,'record');
          node(line,'strong',entry.name);
          note(line,[Math.ceil(entry.bytes/1048576)+' MiB','Entfernt '+date(entry.removed),'Geschützt bis '+date(entry.until)].join(' · '));
          const run=async op=>{await rpc(op,{id:entry.id,signature:entry.signature,confirm:true});await list();};
          button(line,'Wiederherstellen',()=>run('recover'));
          if(entry.until*1000<=Date.now())button(line,'Endgültig entfernen',async()=>{
            if(confirm('Die geprüfte Kopie „'+entry.name+'“ endgültig entfernen?'))await run('purge_trash');
          },'danger');
        }
      }
      const selected=new Map();
      if(data.entries.length){
        note(results,'Für eine gemeinsame Korrektur bis zu 20 geprüfte Originalkopien auswählen.');
        edits(results,()=>[...selected].filter(([,input])=>input.checked).map(([id])=>id));
      }
      for(const row of data.entries){
        const id=row.id;
        if(row.status==='inspected'&&!row.derived&&!row.parent&&row.editable)selected.set(id,field(results,row.name,false,'checkbox'));
        const item=fold(results,(row.parent?'Korrektur · ':row.derived?'Original · ':'')+row.name+' · '+({upload:'Upload unvollständig',sent:'Übermittelt',ready:'Bereit',inspected:'Geprüft'})[row.status]);
        const buttons=block(item,'card-actions'), report=block(item);
        note(item,'Arbeitsordner · '+row.id);
        if(row.auto_reason)note(item,row.auto_reason);
        if(row.status==='upload')note(item,'Unvollständige Uploads entfernen und mit der vollständigen Datei erneut starten.');
        if(['ready','inspected'].includes(row.status))button(buttons,'Ton und Metadaten prüfen',async()=>{
          const info=await rpc('inspect',{id});
          report.replaceChildren();
          note(report,info.beets.version+' · '+info.beets.description);
          for(const [k,v] of Object.entries(info.proof.tags))if(v)note(report,k+' · '+v);
          if(info.batch)note(report,info.batch.channel+' · '+info.batch.file.path);
          if(row.derived){note(report,'Die korrigierte Ausgabe ist als eigene Kopie aufgeführt.');return;}
          if(!row.editable && !row.parent){note(report,'Für Korrekturen in der Bibliothek zuerst „Ohne Zuordnung“ aufrufen.');return;}
          if(!row.parent)edits(report,()=>[id],{...info.proof.tags,single:true});
          const fields=block(report,'schedule-fields');
          const a=field(fields,'Künstler-ID in Lidarr','','number'), b=field(fields,'Album-ID in Lidarr','','number');
          const opts=block(report);
          async function showCandidates(focus=null){
            const ref={id,artist:Number(a.value),album:Number(b.value)};
            const c=await rpc('candidates',ref);
            opts.replaceChildren();note(opts,c.title+' · '+c.release);
            if(focus&&!c.entries.some(t=>String(t.track)===focus))note(opts,'Das vorgeschlagene Ziel ist nicht mehr in dieser Ausgabe vorhanden.');
            button(opts,'KI · Aufnahme mit Kandidaten vergleichen',async()=>{
              const result=await rpc('suggest',ref);
              ai(opts,result);
              const choice=c.entries.find(t=>String(t.track)===result.candidate_id);
              if(choice)note(opts,'Vorschlag · '+choice.disc+'.'+choice.position+' · '+choice.title);
              const found=result.recognition52;
              for(const hit of found?.choices||[]){
                const line=block(opts);
                note(line,[found.identity?.artist,'Künstler #'+found.artist,hit.album+' (#'+hit.album_id+')',
                  (hit.disc||'–')+'.'+(hit.number||'–')+' · '+hit.title,'Lidarr #'+hit.id,hit.status,
                  hit.existing?'Bereits vorhanden':'',hit.conflict?'Abweichung prüfen':''].filter(Boolean).join(' · '));
                if(!hit.existing&&!hit.conflict)button(line,'Ziel zur Prüfung öffnen',async()=>{
                  a.value=found.artist;b.value=hit.album_id;
                  await showCandidates(String(hit.id));
                });
              }
            });
            for(const candidate of c.entries){
              const slot=fold(opts,candidate.disc+'.'+candidate.position+' · '+candidate.title+' · '+candidate.score+' von 100 Punkten');
              if(String(candidate.track)===focus){slot.open=true;slot.scrollIntoView?.({block:'nearest'});}
              if(!row.parent){
                const comparison=block(slot);
                button(slot,'Metadaten vergleichen',()=>compare(comparison,{ids:[id],artist:ref.artist,album:ref.album,track:candidate.track}));
              }
              if(info.source==='library'&&!row.parent)continue;
              if(candidate.exists){note(slot,'Bereits vorhanden');continue;}
              button(slot,'Vorschau',async()=>{
                const body={...ref,track:candidate.track};
                const plan=await rpc('preview',body);
                note(slot,'Ziel in Lidarr · '+plan.artist+' · '+plan.album+' · '+plan.actions[0].tags.title);
                for(const [k,v] of Object.entries(plan.actions[0].tags))note(slot,k+' · '+(info.proof.tags[k]||'–')+' → '+v);
                if(plan.artwork){
                  const art=plan.artwork;
                  note(slot,'Titelbild · '+art.source+' · '+(art.add?'wird ergänzt':'bleibt unverändert'));
                  if(art.thumbnail){
                    const bytes=Uint8Array.from(atob(art.thumbnail),c=>c.charCodeAt(0));
                    const image=await createImageBitmap(new Blob([bytes],{type:'image/jpeg'}));
                    const canvas=node(slot,'canvas');canvas.width=image.width;canvas.height=image.height;
                    canvas.setAttribute('aria-label','Titelbild · '+art.source);
                    canvas.getContext('2d').drawImage(image,0,0);image.close();
                  }
                }
                if(plan.reimport)note(slot,'Neue Datei im Künstlerordner '+plan.reimport.directory+' anlegen. Das nicht zugeordnete Original '+plan.reimport.source+' bleibt separat erhalten.');
                button(slot,plan.reimport?'Korrigierte Kopie separat importieren':'Einzelimport freigeben',async()=>{
                  if(confirm(plan.reimport?'Eine zusätzliche Datei im getrennten Künstlerordner anlegen und das Original erhalten?':'Die geprüfte Arbeitskopie in diese Lücke importieren?')){
                    await rpc('submit',{...body,revision:plan.revision,reimport:!!plan.reimport});
                    state.textContent='Einzelimport vorgemerkt. Die Bestätigung erscheint im Importverlauf.';await list();
                  }
                },'primary');
              });
            }
          }
          button(report,'Kandidaten vergleichen',()=>showCandidates());
        });
        if(row.parent&&row.status!=='sent')button(buttons,'Korrektur zurücknehmen',async()=>{
          if(confirm('Die korrigierte Kopie entfernen und das unveränderte Original behalten?')){
            await call('batch_revert',{id});await list();
          }
        });
        else if(row.trash_id)button(buttons,'In den Papierkorb',async()=>{
          if(confirm('Die Arbeitskopie „'+row.name+'“ in den Papierkorb legen?')){
            await rpc('trash',{id,signature:row.trash_id,confirm:true});await list();
          }
        });
        else if(row.protected_trash73)note(buttons,'Arbeitskopie geschützt. Bindung und Prüfstatus kontrollieren.');
        else if(!row.derived)button(buttons,'Arbeitskopie entfernen',async()=>{
          if(confirm('Nur die angezeigte NVMe-Kopie dauerhaft entfernen?')){await rpc('discard',{id});await list();}
        });
      }
    }
    button(buttons,'Datei hochladen',()=>upload(source.files[0],null,0));
    button(buttons,'Pfad vormerken',async()=>{
      const reply=await rpc('take',{source:isLibrary.checked?'library':'download',path:existing.value});
      state.textContent=reply.added?'Datei zur Prüfung im Medienfenster vorgemerkt.':'Datei bereits vorgemerkt oder geprüft.';
    });
    button(buttons,'Arbeitskopien anzeigen',list);
  }
  function config(parent,d) {
    const box=fold(parent,'Lidarr, SABnzbd und Importregeln','panel podcast-settings');
    note(box,'Nach einem bestätigten Testimport arbeitet die Automatik auch bisherige Fehlimporte ab. Profiländerungen setzen die Testfreigabe und eine aktive Vormerkung zurück.');
    if(d.wav53?.active)note(box,'WAV ist für den Import zusätzlich freigegeben. Der Tonvergleich für Lidarr-Auftrag '+d.wav53.command+' wurde bestätigt. Aktive Importformate sind '+d.wav53.formats.join(', ').toUpperCase()+'. Bei einer Profiländerung entfällt diese Zusatzfreigabe.');
    const inputs={}, cfg=d.config;
    const sections=[
      ['Dienste und Pfade',{enabled:'Musikprüfung aktivieren',url:'Lidarr-URL',key:'Lidarr-Schlüssel',sab_url:'SABnzbd-URL',sab_key:'SABnzbd-Schlüssel',
        client:'Clientname in Lidarr',source:'Alternatives Profil (optional)',category:'Kategorie in SABnzbd',inbox:'Downloadpfad in Lidarr',sab_path:'Downloadpfad in SABnzbd',
        stage:'Arbeitskopien in Lidarr',library:'Musikbibliothek in Lidarr'}],
      ['Grenzen und Filter',{interval:'Abfrageintervall in Sekunden',quiet:'Ruhezeit in Sekunden',stalled:'Stillstand in Sekunden',
        retries:'Wartezeiten in Sekunden, mit Komma trennen',max_tracks:'Tracks pro Paket',max_mb:'Paketgröße in MiB',
        retention_days:'Rücknahmefrist in Tagen',tolerance_ms:'Laufzeittoleranz in Millisekunden',formats:'Formate (mp3, flac, wav)',protected_tags:'Geschützte Tag-IDs',exclude:'Ausgeschlossene Begriffe'}],
      ['Arbeitskopien und Katalog',{tags:'Fehlende Tags ergänzen',cover:'Lokales Cover ergänzen',gain:'ReplayGain berechnen',
        lyrics:'Liedtext aus gleichnamiger LRC übernehmen',convert:'FLAC verlustfrei neu komprimieren',upgrades:'Eindeutige Qualitätsverbesserungen erlauben',
        recommendations:'Albumvorschläge aktivieren',playlist:'M3U8-Listen aktivieren'}],
      ['Belegte Defekte',{block_defects:'Genau die defekte Veröffentlichung sperren, Original beim Client belassen',
        searches:'Ersatzsuchen je Album in 24 Stunden',search_delay:'Wartezeit zwischen Suchen in Sekunden'}],
      ['Vor dem ersten Import bestätigen',{gate_confirmed:'Die Audioprüfung läuft vor der Übergabe an Lidarr.',
        sole_owner:'Für Fehlimporte dieses Clients und dieser Kategorie arbeitet kein weiterer Importhelfer parallel.'}]
    ];
    for(const [title,labels] of sections) {
      node(box,'h3',title);
      const fields=block(box,'schedule-fields');
      for(const [k,label] of Object.entries(labels)){
        const v=cfg[k], secret=k==='key'||k==='sab_key';
        const type=secret?'password':typeof v==='boolean'?'checkbox':typeof v==='number'?'number':'text';
        const input=inputs[k]=field(fields,label,Array.isArray(v)?v.join(', '):v,type);
        if(secret){input.autocomplete='new-password';input.placeholder=(k==='key'?d.has_key:d.has_sab)?'Gespeichert, leer lassen zum Behalten':'Noch nicht gesetzt';}
      }
    }
    note(box,'Der Eingangsordner muss unter /music-downloads lesbar sein. Der Ordner /music-stage muss auf dasselbe NVMe-Verzeichnis wie der Arbeitsordner in Lidarr zeigen.');
    button(box,'Profil speichern',async()=>{
      const values={};
      for(const [k,input] of Object.entries(inputs)){
        const v=cfg[k];
        if(Array.isArray(v)){
          const words=input.value.split(',').map(p=>p.trim()).filter(Boolean);
          values[k]=['retries','protected_tags'].includes(k)?words.map(Number):words;
        }else values[k]=input.type==='checkbox'?input.checked:input.type==='number'?Number(input.value):input.value.trim();
      }
      render(await call('save',values));
    },'primary');
  }
  function catalog(parent,d) {
    const box=fold(parent,'Musikbibliothek und Quellen','panel podcast-settings');
    note(box,'Gezielte Katalogabfragen laufen nur im freigegebenen Medienfenster. Sie ändern keine Überwachung.');
    const fields=block(box,'schedule-fields'), term=field(fields,'Künstler oder Album',''),genre=field(fields,'Genre','');
    const actions=block(box,'card-actions'), output=block(box);
    button(actions,'Künstler suchen',async()=>{
      const result=await call('catalog',{term:term.value,genre:genre.value});
      output.replaceChildren();
      if(!result.artists.length) note(output,'Keine Künstler gefunden.');
      for(const a of result.artists){
        const row=fold(output,a.artist+' · ID '+a.id);
        note(row,a.genres.join(' · '));
        const artist=a.id, buttons=block(row,'card-actions');
        button(buttons,'Ausgaben vergleichen',async()=>{
          const disc=await call('discography',{artist});
          for(const album of disc.albums){
            const section=fold(row,[album.title,album.type,album.date,'ID '+album.id].filter(Boolean).join(' · '));
            for(const r of album.editions) note(section,[r.active?'Gewählt':'Variante',r.format,r.tracks+' Titel',r.mbid].join(' · '));
          }
        });
        if(d.config.playlist){
          button(buttons,'M3U8 laden',async()=>file('Musik.m3u8','application/x-mpegURL',(await call('playlist',{artist})).playlist));
          button(buttons,'KI zur Playlist fragen',async()=>ai(row,await call('aiPlaylist',{artist})));
        }
      }
    });
    if(d.config.recommendations)for(const use of [false,true])button(actions,use?'KI-Empfehlung':'Albumvorschläge',async()=>{
      const reply=await call('discover',{term:term.value,ai:use});
      output.replaceChildren();
      for(const entry of reply.candidates)note(output,[entry.artist,entry.title,entry.year,entry.type,entry.id].filter(Boolean).join(' · '));
      if(reply.ai)ai(output,reply.ai);
    });
    button(actions,'Ohne Zuordnung',async()=>{
      const reply=await call('unmapped');
      output.replaceChildren();note(output,reply.total+' Ordner mit nicht zugeordneten Dateien');
      const selection=new Map();
      if(reply.groups.length)button(output,'Auswahl als Arbeitskopien vormerken',async()=>{
        const ids=[...selection].filter(([,control])=>control.checked).map(([id])=>id);
        const stats=await call('batch_unmapped',{ids});
        note(output,stats.added+' Dateien für unabhängige Kopien vorgemerkt. Prüfung und Bearbeitung im Bereich „Metadaten und Einzelimporte mit Beets“.');
      });
      for(const g of reply.groups){
        selection.set(g.id,field(output,g.folder,false,'checkbox'));
        const row=fold(output,g.folder+' · '+g.count+' Dateien');
        button(row,'Nur diesen Ordner neu prüfen',async()=>{
          if(confirm('Die Dateien im angezeigten Ordner in Lidarr neu einlesen?')){
            const result=await call('rescan',{id:g.id,folder:g.folder});
            note(row,'Lidarr-Auftrag '+result.command+' übermittelt.');
          }
        });
      }
    });
    button(actions,'Lidarr-Diagnose',async()=>{
      const result=await call('diagnostics');output.replaceChildren();note(output,'Lidarr '+result.version);
      for(const kind of ['downloadclient','indexer','notification','importlist']){
        node(output,'h4',({downloadclient:'Downloadclients',indexer:'Indexer',notification:'Benachrichtigungen',importlist:'Importlisten'})[kind]);
        for(const entry of result[kind])note(output,[entry.name,entry.implementation,entry.enabled===false?'deaktiviert':''].filter(Boolean).join(' · '));
      }
    });
  }
  function checkTarget(parent,id,d){
    const panel=block(parent);
    note(panel,'Vergleicht den bestehenden Auftrag mit der Lidarr-Historie und den Zieldateien. Es wird kein neuer Import ausgelöst.');
    button(panel,'Auftrag und Ziel erneut vergleichen',async()=>{
      outcome.replaceChildren();
      const data=await call('resolution_preview',{id,observe70:true});
      note(outcome,[data.title,'Auftrag '+(data.command||'unbekannt'),data.status,data.unavailable||'Importereignisse '+data.events].join(' · '));
      for(const t of data.tracks)note(outcome,t.title+' · Datei-ID '+(t.before||'–')+' → '+(t.after||'–'));
      if(data.time71==='partial')note(outcome,'Zeitstempel unvollständig. Die Zuordnung beruht auf Auftrag, eindeutigen Dateipfaden, Titel- und Datei-IDs sowie Historie.');
      if(data.reindex71)note(outcome,'Der Medienindex wird erst nach dem Tonvergleich ergänzt. Es wird keine neue Datei importiert.');
      if(data.outcome==='waiting'){
        note(outcome,'Der Nachweis fehlt noch. Nur das betroffene Album lässt sich ab '+date(data.retry_at)+' zurückstellen.');
        return;
      }
      if(data.outcome==='held'&&data.held){
        note(outcome,'Zuordnung bleibt offen. Andere Alben können verarbeitet werden.');
        return;
      }
      const labels={verified:'Import mit vollständigen Belegen bestätigen',held:'Nur dieses Album gesperrt lassen',closed:'Fehlgeschlagenen Auftrag abschließen'};
      const label=data.reindex71&&data.outcome==='verified'?'Ton prüfen und Medienindex ergänzen':labels[data.outcome];
      if(!label||!data.revision)return;
      if(data.outcome==='verified'&&data.trial)note(outcome,'Nach dem Testimport darf die Automatik gemäß der aktuellen Freigabe starten.');
      if(data.outcome!=='verified')note(outcome,'Die Arbeitskopien bleiben erhalten.');
      button(outcome,label,async()=>{
        if(!confirm(label+'?'))return;
        const result=await call('resolution',{id,confirm:true,revision:data.revision});
        render(await call('status',{page:d.page}));
        const receipts={verified:'Import und Zieldateien bestätigt.',closed:'Fehlschlag bestätigt. Der Auftrag ist abgeschlossen.',held:'Nur das betroffene Album bleibt gesperrt.'};
        node(root,'p',receipts[result.outcome]+' Kein neuer Import.','notice').scrollIntoView?.({block:'center'});
      });
    },'primary');
    const outcome=block(panel);
  }
  function render(d) {
    root.replaceChildren();
    const card=block(root,'panel');
    node(card,'h2','Musikimporte');
    note(card,[d.config.enabled?(d.auto?'Automatik aktiv':'Prüfmodus'):'Ausgeschaltet',d.version?'Lidarr '+d.version:'',
      (d.total??'–')+' Aufträge',d.pending+' unbestätigt','Letzter Abruf '+date(d.last)].filter(Boolean).join(' · '));
    if(d.warning)node(card,'p',d.warning,'notice error');
    const focused=window.BAfocusMusic70;
    if(focused){
      delete window.BAfocusMusic70;
      node(card,'h3','Zielprüfung · Auftrag '+focused.slice(0,12));
      const match=d.jobs?.find(item=>item.id===focused);
      if(!d.config.enabled)note(card,'Das zugehörige Importprofil muss aktiviert sein.');
      else if(match&&!match.missing_index71&&!['uncertain','held'].includes(match.status))note(card,match.title+' · '+(names[match.status]||match.status));
      else checkTarget(card,focused,d);
      card.scrollIntoView?.({block:'start'});
    }
    const controls=block(card,'card-actions');
    button(controls,'Aktualisieren',async()=>render(await call('status',{page:d.page})));
    if(d.config.enabled)button(controls,'Warteschlange abrufen',async()=>render(await call('poll')));
    if(d.tested)button(controls,d.auto?'Automatik pausieren':'Automatik fortsetzen',async()=>render(await call('auto',{enabled:!d.auto})));
    button(controls,'Verlauf als CSV',async()=>file('Musikverlauf.csv','text/csv;charset=utf-8','\ufeff'+(await call('csv')).csv));
    if(d.first_trial45 && !d.tested){
      const trial=d.first_trial45;
      node(card,'h3',trial.armed?'Automatischer Testimport vorgemerkt':'Erster Testimport');
      note(card,trial.reason);
      if(trial.armed||trial.available){
        note(card,'Der Test ergänzt nur fehlende Titel. Erst nach Bestätigung durch Lidarr übernimmt die Automatik eindeutige neue und bisherige Fehlimporte gemäß deinen Importregeln.');
        if(trial.state==='awaiting')note(card,'Bei einer Pause wird der bereits übermittelte Auftrag weiter geprüft. Die Automatik bleibt danach aus.');
        button(card,trial.armed?'Vormerkung aufheben':'Automatischen Testimport vormerken',async()=>{
          if(!trial.armed&&!confirm('Den nächsten eindeutigen Lidarr-Fehlimport ohne Austausch vorhandener Titel als echten Test importieren und nach Bestätigung die Automatik für dieses Profil einschalten?'))return;
          render(await call('first_trial45',{profile:trial.profile,enabled:!trial.armed}));
        });
      }
    }
    if(d.batch43?.options){
      const o=d.batch43.options, report=d.batch43.report||{};
      const section=block(root,'panel');
      node(section,'h3','Musik aus dem Downloadordner');
      note(section,report.at?'Letzter Bestandslauf '+date(report.at):'Noch kein erweiterter Bestandslauf abgeschlossen.');
      if(report.at){
        for(const [k,v] of [['folders','Ordner geprüft'],['tracks','Audiodateien erfasst'],['candidates','Titel für die Vorschau'],['verified','Titel am Ziel bestätigt'],['repairs','Arbeitskopien repariert'],['editions','andere Ausgaben zur Prüfung'],['samples','lokale Tonproben verglichen'],['conflicts','Treffer mit abweichenden Angaben']]){
          if(Number.isSafeInteger(report[k]))note(section,report[k]+' '+v);
        }
        if(report.recognition){
          const r=report.recognition;
          note(section,r.ok+' Titelvorschläge der KI · '+r.unknown+' unklar · '+r.error+' ungeprüft');
        }
        if(report.ai){
          const ai=report.ai;
          note(section,ai.assessed+' Titel oder Albumgruppen mit KI geprüft · '+ai.suggestions+' Vorschläge · '+ai.held+' zurückgestellt');
          if(ai.examples?.length){
            const list=fold(section,'KI-Vorschläge zu Ausgaben');
            for(const row of ai.examples)note(list,row.artist+' – '+row.album+' · Lidarr-Ausgabe '+row.release);
          }
        }
        if(report.examples?.length){
          const list=fold(section,'Andere Ausgaben ansehen');
          for(const row of report.examples)note(list,row.artist+' – '+row.album+' · '+row.tracks+' Titel');
        }
      }
      note(section,'Die KI nutzt für unklare Ausgaben das freigegebene Profil für Musikzuordnung in Lidarr. Anbieter, Modell und API-Schlüssel verwaltest du im KI-Bereich. Vorschläge wechseln keine Ausgaben.');
      const settings=fold(section,'Erkennung und Reparatur');
      const inputs={};
      for(const [key,label] of [['collections','Sammelordner nach Alben aufteilen'],['variations','Schreibweisen und alternative Ausgaben prüfen'],['fingerprints','Tonproben lokal auf mögliche Dubletten prüfen'],['repairs','Belegte Fehler nur auf separaten Arbeitskopien reparieren']]){
        inputs[key]=field(settings,label,o[key],'checkbox');
      }
      note(settings,'Die Auswahl gilt für den nächsten Bestandslauf. Reparaturen gelten auch für neue Lidarr-Importe. Die normalen Freigaben bleiben erforderlich. Audioähnlichkeit allein löst keinen Import aus.');
      note(settings,'Der Bestandslauf benötigt eine aktuelle Warteschlangenprüfung auf dem Server. Das Speichern startet keinen Lauf und weckt keine Medienplatte.');
      button(settings,'Importoptionen speichern',async()=>render(await call('options43',Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.checked])))));
    }
    const orphan=d.orphan40;
    if(orphan && Number.isSafeInteger(orphan.at) && orphan.at>0){
      const audit=block(root,'panel');
      node(audit,'h3','Musik aus nicht zugeordneten Downloads');
      note(audit,'Letzter Prüfstand '+date(orphan.at));
      for(const [field,label] of [['folders','Ordner erfasst'],['review','Ordner mit offenem Prüfbedarf'],['candidates','mögliche Titel vor Qualitätsprüfung'],['verified','am Ziel bestätigte Titel'],['packages','entfernte Paketkopien'],['files','einzeln entfernte Dateikopien']]){
        if(Number.isSafeInteger(orphan[field]) && orphan[field]>=0)note(audit,orphan[field]+' '+label);
      }
      note(audit,'Dieser Bestand wird getrennt von laufenden Downloads geprüft. Die Importfreigabe gilt nur für die geprüfte Bestandsliste.');
    }
    window.BAlidarr29?.(root);
    config(root,d);
    profiles(root);
    const suite=block(root,'panel');
    node(suite,'h3','Vom Fund bis zum Import');
    note(suite,'Für die Übernahme gelten das gewählte Musikprofil, die Audioprüfung und das Medienfenster. Einträge in der Prüfliste verwenden dieselben Aufträge wie die Warteschlange.');
    const cards=block(suite,'music-overview23');
    const destinations=new Map();
    const accounts='Katalogzugänge und eigene Aufnahmen';
    const sources='Empfehlungen und weitere Quellen';
    let openReview,compare;
    const jump=(title,value,fn)=>{
      const b=button(cards,title,fn);
      node(b,'strong',String(value));
    };
    for (const [label,mount] of [
      ['Bibliothek, Suche und Qualität',window.BAdiscovery23],
      ['Importfreigaben und Bereinigung in Arr',window.BAarr31],
      [accounts,window.BAproviders31],
      [sources,window.BAmusicDiscovery && ((body,api)=>window.BAmusicDiscovery(
        body,(action,p={})=>api('discovery_'+action,p),false,destinations.get(accounts)))],
      ['Importregeln, Zuordnung und fehlende Titel',window.BAimports23],
      ['Eingänge, Metadaten und Aufbewahrung',window.BAcare23],
      ['Fehlimporte und Wiederholungen',window.BAhelpers23],
      ['Warteschlange und Bereinigung',window.BAcleanup22 && ((body,api)=>window.BAcleanup22(body,(action,p={})=>api('cleanup_'+action,p)))],
      ['Herkunft und Prüfung der neun Originalmodule',window.BAoriginals23]
    ]) {
      if (!mount) continue;
      const section=fold(suite,label), body=block(section);
      let loaded=false;
      const load=async(focus=null)=>{
        if(!section.open||(loaded&&!focus))return;
        loaded=true;
        body.replaceChildren();
        if(label===accounts&&destinations.has(sources)){
          button(body,'Quellen einrichten und Kataloge durchsuchen',()=>destinations.get(sources)());
        }
        const frame=block(body);
        try{
          if(mount===window.BAhelpers23)await mount(frame,call,focus,async()=>render(await call('status',{page:d.page})),compare);
          else if(mount===window.BAimports23)await mount(frame,call,{job:focus,review:openReview});
          else if(mount===window.BAoriginals23)await mount(frame,call,destinations);
          else{
            await mount(frame,call);
            if(mount===window.BAcare23 && window.BAconsole23)window.BAconsole23(frame,call);
          }
        }catch(err){loaded=false;note(frame,err.message||'Die Gruppe konnte nicht geladen werden.');}
      };
      section.ontoggle=()=>load();
      if(mount===window.BAimports23)compare=async id=>{
        section.open=true;
        await load(id);
      };
      const open=async()=>{
        section.open=true;
        await load();
        const selector=label===sources&&body.querySelector('[data-catalogue-source]');
        if(selector){
          selector.closest('details').open=true;
          selector.focus({preventScroll:true});
          selector.scrollIntoView?.({block:'center'});
        }else section.scrollIntoView?.({block:'start'});
      };
      if(mount!==window.BAoriginals23)destinations.set(label,open);
      if((label===sources&&window.BAhub74?.wants('source'))||
         (mount===window.BAcare23&&window.BAhub74?.take('care',section))||
         (label==='Warteschlange und Bereinigung'&&window.BAhub74?.take('queue',section)))open();
      if(d.workflow){
        if(mount===window.BAimports23)jump('Aktive Eingänge',d.workflow.sources,open);
        if(mount===window.BAcare23)jump('Geprüfte Kopien',d.workflow.staged,open);
        if(mount===window.BAhelpers23)jump('Zu prüfen',d.counts.review||0,open);
        if(label==='Warteschlange und Bereinigung')jump('Warteschlangenprüfung',d.workflow.guards?'Aktiv':'Aus',open);
      }
      if(mount===window.BAhelpers23)openReview=async id=>{
        section.open=true;
        await load(id);
        section.scrollIntoView?.({block:'start'});
      };
    }
    if(!d.config.enabled)return;
    if(window.BAfocusMusic23&&openReview){
      const id=window.BAfocusMusic23;
      delete window.BAfocusMusic23;
      openReview(id);
    }
    const list=block(root,'panel');node(list,'h3','Eingänge und Fehlimporte');
    note(list,'Die Vorschau benennt Lücken und vorhandene Titel. Eine Übermittlung zählt erst bei bestätigter Datei und passendem Verlauf als erfolgreich.');
    if(!d.jobs.length)note(list,'Noch keine Aufträge auf dieser Seite.');
    for(const item of d.jobs){
      const section=fold(list,(names[item.status]||item.status)+' · '+item.title);
      note(section,[item.client,item.download,date(item.updated),item.reason].join(' · '));
      if(item.superseded73)note(section,'Durch bestätigte Wiederaufnahme abgelöst · Lidarr #'+item.superseded73);
      if(item.missing_index71){
        const warning={index_conflict:'Die Zuordnung im Medienindex widerspricht dem Import. Keine automatische Neuzuordnung.',
          index_unavailable:'Der Medienindex ist nicht lesbar.',
          profile_changed:'Das ursprüngliche Lidarr-Profil muss geprüft werden.'};
        note(section,(warning[item.index_issue72]||'Medienindex unvollständig.')+' Die Arbeitskopie bleibt geschützt.');
      }
      if(item.time71==='partial')note(section,'Zuordnung über Auftrag, Dateipfade und Importhistorie bei unvollständigen Zeitstempeln.');
      if(item.id!==focused&&(item.missing_index71||['uncertain','held'].includes(item.status)))checkTarget(section,item.id,d);
      const buttons=block(section,'card-actions'),more=block(section);
      const run=async(action)=>render(await call(action,{id:item.id,revision:item.revision}));
      if(!item.locked&&['new','retry','review'].includes(item.status))window.BAaudio66Job?.(section,call,item);
      if(openReview && ['review','ready','retry','waiting'].includes(item.status))
        button(buttons,'Zuordnung und Wiederholung',()=>openReview(item.id));
      button(buttons,'Nachweise anzeigen',async()=>{
        const job=await call('history',{id:item.id});
        more.replaceChildren();
        for(const warning of job.row.warnings||[])note(more,warning);
        if(job.snapshot){
          const snap=job.snapshot;
          note(more,snap.album+' · '+snap.have.length+' von '+(snap.have.length+snap.missing.length)+' Titeln zugeordnet');
          if(snap.missing.length)note(more,'Im Katalog fehlen '+snap.missing.join(', '));
        }
        if(job.plan){
          const p=job.plan;
          node(more,'h4',[p.artist,p.album,p.mbid].join(' · '));
          for(const issue of p.issues||[])note(more,issue);
          for(const t of p.tracks||[])note(more,[t.disc+'.'+t.number,t.title,t.status].join(' · '));
          for(const file of p.incoming||[])note(more,file);
          for(const a of p.actions||[])note(more,[a.file,a.old_quality?.quality?.name||'Lücke','→',a.quality?.quality?.name].join(' '));
          for(const e of job.evidence||[])note(more,['Track '+e.track,JSON.stringify(e.old),'→',JSON.stringify(e.changes)].join(' '));
          for(const b of job.backups||[])note(more,b.old+' → '+job.work+'/'+b.copy);
          if(item.status==='ready')button(more,d.tested?'Diesen Import freigeben':'Testimport und Automatik freigeben',async()=>{
            const tip=d.tested?'Den angezeigten Import einmal ausführen?':'Diesen Import testen und nach erfolgreichem Nachweis auch eindeutige Alt- und Neufälle automatisch übernehmen?';
            if(confirm(tip))await run(d.tested?'approve':'trial');
          },'primary');
        }
        if(job.prep&&!job.sent_at&&job.work&&!job.block_id){
          note(more,'Ungesendeter Arbeitsordner · '+job.work);
          button(more,'Ungesendete Kopien entfernen',async()=>{
            if(confirm('Die nachweislich unveränderten Kopien ohne Übermittlung entfernen? Originaldateien bleiben erhalten.')){
              render(await call('discard_preparation',{id:item.id,confirm:true,work:job.work}));
            }
          });
        }
        if(['verified','closed'].includes(job.status)&&job.expires&&!job.purged){
          note(more,'Arbeitskopien geschützt bis '+date(job.expires));
          if(job.status==='verified'&&job.backups?.length&&!job.rollback&&!job.undo_for&&job.expires*1000>Date.now()){
            button(more,'Qualitätsänderung zurücknehmen',async()=>{
              if(confirm('Die nachgewiesenen früheren Dateien erneut über Lidarr importieren?'))await run('rollback');
            });
          }
          if(job.index_issue72&&!item.missing_index71){
            note(more,'Der Medienindex hat sich geändert. Die Arbeitskopie bleibt geschützt.');
            checkTarget(more,item.id,d);
          }
          if(!item.missing_index71&&!job.index_issue72&&job.expires*1000<=Date.now())button(more,'Abgelaufene Arbeitskopien entfernen',async()=>{
            if(confirm('Nur die geprüften, abgelaufenen NVMe-Kopien dieses Imports endgültig löschen?'))await run('purge');
          });
        }
        if(job.status==='quarantine'&&job.block_id){
          note(more,'Lidarr-Sperre '+job.block_id+(job.source_delete_requested?' · Löschung beim Client angefordert.':' · Original beim Client erhalten.'));
          button(more,'Genau diese Sperre aufheben',async()=>{
            if(confirm('Die markierte Veröffentlichung wieder entsperren und den Import angehalten lassen?'))
              render(await call('restore',{id:item.id,block_id:job.block_id}));
          });
          if(!job.replacement)button(more,'Begrenzte Ersatzsuche prüfen',()=>run('replacement'));
        }
        const tools=block(more,'card-actions');
        if(job.row.artistId&&job.row.albumId){
          const history=fold(more,'Fehlende Titel und andere Ausgaben');
          note(history,'Dieselbe Aufnahme auf einer Single oder EP ersetzt keinen fehlenden Albumtitel.');
          const w=job.gapWatch||{}, interval=field(history,'Diskografie automatisch prüfen, Sekunden · 0 deaktiviert',w.interval||0,'number');
          if(w.interval)note(history,'Letzter Lauf '+date(w.at)+(w.error?' · '+w.error:''));
          button(history,'Intervall speichern',async()=>{
            const result=await call('gap_watch',{id:item.id,interval:Number(interval.value)});
            note(history,result.interval?'Alle '+result.interval+' Sekunden im Medienfenster. KI bleibt manuell.':'Automatische Prüfung aus.');
          });
          const print=entry=>{
            note(history,date(entry.at)+' · '+entry.gaps.length+' tatsächliche Lücken in '+entry.album);
            for(const gap of entry.gaps){
              const slot=fold(history,gap.disc+'.'+gap.position+' · '+gap.title);
              if(!gap.alternatives.length)note(slot,'Keine passenden Aufnahmen bei anderen Veröffentlichungen.');
              for(const alt of gap.alternatives)note(slot,[alt.status,alt.album,alt.type,alt.title,'Track '+alt.id,
                  alt.difference+' ms Abweichung',alt.score+' von 100 Punkten'].join(' · '));
            }
            if(entry.ai)ai(history,entry.ai);
          };
          for(const old of job.gapHistory||[])print(old);
          for(const use of [false,true])button(history,use?'Mit KI vergleichen':'Diskografie prüfen',
            async()=>print(await call('gaps',{id:item.id,ai:use})));
        }
        let source;
        if(job.input_files?.length){
          source=node(node(tools,'label','Quelltags für KI-Zuordnung und Metadaten'),'select');
          if(job.input_files.length<=20)node(source,'option','Alle Aufnahmen').value='';
          job.input_files.forEach((f,i)=>{node(source,'option',f).value=String(i);});
          note(more,'Die KI erhält nur die für diese Aufgabe freigegebenen Felder. Für die Zuordnung werden Quelltags, Historie und Zielkandidaten geprüft.');
        }
        for(const [k,title] of Object.entries({match:'Zuordnung',second:'Unabhängige Zweitmeinung',metadata:'Metadaten',gaps:'Lücken',cleanup:'Bereinigung'}))
          button(tools,'KI · '+title,async()=>ai(more,await call('ai',{id:item.id,task:'music.'+k,source_index:source?.value?Number(source.value):null})));
      });
      if(!['sending','sent','uncertain','held','closed','gone','verified'].includes(item.status)){
        if(!item.locked)button(buttons,item.status==='quarantine'?'Isolierung aufheben und prüfen':'Erneut prüfen',()=>run('retry'));
        if(!['stopped','finished','quarantine'].includes(item.status))button(buttons,'Anhalten',()=>run('stop'));
      }
    }
    const nav=block(list,'card-actions');
    if(d.page>1)button(nav,'Zurück',async()=>render(await call('list',{page:d.page-1})));
    if(d.jobs.length===50)button(nav,'Weiter',async()=>render(await call('list',{page:d.page+1})));
    catalog(root,d);
    monitor45(root);
    window.BApipeline46?.(root,call);
    window.BAaudio66?.(root,call);
    window.BAlibrary47?.(root,call);
    window.BArecovery50?.(root,call);
    inputs(root);
    metadata(root);
    const log=fold(root,'Importverlauf','panel podcast-settings');
    for(const entry of d.history)note(log,[date(entry.stamp),entry.id.slice(0,8),names[entry.state]||entry.state,entry.reason].join(' · '));
  }
  render(await call('status'));
};
