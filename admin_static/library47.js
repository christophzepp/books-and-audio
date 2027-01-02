/* Media evidence is read only from the NVMe. Rechecking and writing are separate actions. */
window.BAlibrary47 = function(parent,call){
  'use strict';
  const actions=(a,p={})=>call('library47_'+a,p);
  const el=(p,tag,text='',cls='')=>{
    const child=document.createElement(tag); child.textContent=text;
    if(cls)child.className=cls;
    p.append(child); return child;
  };
  const div=(p,cls='')=>el(p,'div','',cls);
  const note=(p,text)=>el(p,'p',text,'help');
  const fold=(p,label,cls='podcast-settings')=>{
    const f=el(p,'details','',cls);el(f,'summary',label);return f;
  };
  const error=(p,e)=>el(p,'p',e?.message||'Prüfung nicht möglich','notice error').setAttribute('role','alert');
  const button=(p,title,fn)=>{
    const b=el(p,'button',title,'secondary');b.type='button';
    b.onclick=async()=>{b.disabled=true;try{await fn();}catch(e){error(p,e);}finally{b.disabled=false;}};return b;
  };
  const field=(p,label,value,type='text')=>{
    const wrap=el(p,'label',label),n=el(wrap,'input');n.type=type;
    if(type==='checkbox')n.checked=!!value;else n.value=String(value??'');
    return n;
  };
  const select=(p,label,options)=>{
    const sel=el(el(p,'label',label),'select');
    for(const [key,name] of Object.entries(options))el(sel,'option',name).value=key;
    return sel;
  };
  const json=(p,value)=>el(p,'pre',JSON.stringify(value,null,2));
  const when=stamp=>stamp?new Date(stamp*1000).toLocaleString('de-DE'):'ausstehend';
  const kinds={music:'Musik',audiobook:'Hörbücher',drama:'Hörspiele',podcast:'Podcasts',ebook:'E-Books'};
  const roots={'music-library':'Musikbibliothek','music-archive':'Separates Musikarchiv',audiobooks:'Hörbücher','audio-dramas':'Hörspiele',podcasts:'Podcasts',ebooks:'E-Books'};
  const statuses={idle:'Pausiert',queued:'Vorgemerkt',running:'Läuft',paused:'Wartet',finished:'Abgeschlossen',stale:'Profil geändert'};
  const codes={changed_file:'Dateiinhalt geändert',upconversion:'Mögliche Hochkonvertierung',identical:'Identische Tonspur',similar:'Ähnliche Aufnahme',defect:'Defekt bestätigt',review:'Prüfung offen',unverified:'Datei nicht bestätigt',
    missing_track:'Fehlender Titel',single:'Single oder EP fehlt',bonus:'Bonus-CD unvollständig',tags:'Metadaten',cover:'Titelbild prüfen',
    better_cover:'Besseres Titelbild im Album',binding:'Zuordnung prüfen',missing_file:'Datei nicht mehr vorhanden',service:'Dienstvergleich',
    service_error:'Dienst nicht überprüfbar',replacement:'Lokaler Ersatz verfügbar',error:'Prüffehler'};
  const services={lidarr:'Lidarr',jellyfin:'Jellyfin',subsonic:'Navidrome'};
  const labels={title:'Titel',album:'Album',artist:'Interpret',albumartist:'Albuminterpret',genre:'Genre',date:'Jahr'};
  const root=fold(parent,'Bibliothekspflege und Mediennachweise','panel podcast-settings'),body=div(root);
  let profile='',options={},loaded=false;
  const post=(action,p={})=>actions(action,{...p,profile,confirm:true});
  function page(p,rows,fn){
    const bar=div(p,'card-actions');
    if(rows.offset>0)button(bar,'Zurück',()=>fn(rows.offset-25));
    if(rows.more)button(bar,'Weiter',()=>fn(rows.offset+25));
  }
  async function detail(host,mid,hint={},offset=0){
    const m=await actions('detail',{mid,offset});host.replaceChildren();
    el(host,'h4',m.metadata.title||m.path||m.item);
    note(host,[kinds[m.kind],m.source,m.present?'vorhanden':'fehlt',m.confirmed?'bestätigt':'offen',when(m.updated)].join(' · '));
    if(m.path)note(host,m.path);
    for(const peer of m.related||[]){
      const label=peer.match==='checksum'?'Gleiche Prüfsumme':'Gleicher Pfad';
      button(host,label+' · '+peer.source+' #'+peer.id,()=>detail(host,peer.id));
    }
    json(fold(host,'Dateidaten, Zuordnungen und Prüfungen'),{Dateistand:m.stamp,SHA256:m.checksum,Fingerabdruck:m.fingerprint,
      Metadaten:m.metadata,Zuordnung:m.mapping,Prüfung:m.checks});
    if(m.last_confirmed)json(fold(host,'Letzte Bestätigung · '+when(m.confirmed_at)),m.last_confirmed);
    if(Object.keys(m.ai||{}).length)json(fold(host,'KI-Bewertung'),m.ai);
    if(m.repairs?.length){
      const hist=fold(host,'Reparaturverlauf');json(hist,m.repairs);
      if(offset)button(hist,'Neuere Einträge',()=>detail(host,mid,hint,offset-10));
      if(m.more)button(hist,'Ältere Einträge',()=>detail(host,mid,hint,offset+10));
    }
    if(options.enabled&&m.present&&options.roots.includes(m.source)){
      button(host,'Beim nächsten Wartungslauf erneut prüfen',async()=>{
        await post('recheck',{mid,receipt:m.receipt});note(host,'Prüfung vorgemerkt.');
      });
    }
    if(!options.enabled||!m.present||m.source!=='music-library')return;
    if(m.confirmed){
      const bar=div(host,'card-actions');
      for(const [service,name] of Object.entries(services)){
        if(!options[service]||service!=='lidarr'&&!m.mapping?.file)continue;
        const scope=service==='subsonic'?'Bibliotheksänderungen einlesen':service==='jellyfin'?'Datei aktualisieren':'Ordner prüfen';
        button(bar,name+' · '+scope,async()=>{
          if(!window.confirm(name+' soll jetzt „'+scope+'“ ausführen. Fortfahren?'))return;
          await post('refresh',{mid,service,receipt:m.receipt});
          note(host,'Anforderung angenommen. Den Stand prüft der nächste Wartungslauf.');
        });
      }
    }
    if(!options.edit||!m.mapping?.file||!['.mp3','.flac'].includes(m.metadata.extension))return;
    const replace=m.checks.result==='defect';
    if(!m.confirmed&&!replace)return;
    const edits=fold(host,replace?'Defekte Datei aus einer Archivkopie wiederherstellen':'Tags oder Titelbild korrigieren');
    const form=div(edits,'schedule-fields'),inputs={};
    if(!replace){
      for(const [key,name] of Object.entries(labels)){
        inputs[key]=field(form,name,hint.proposed?.[key]??m.metadata[key]??'');
        if(hint.proposed?.[key])note(form,'Bisheriger Wert für '+name+' · '+(m.metadata[key]||'leer'));
      }
    }
    const cover=replace?null:select(form,'Bildquelle',{'':'Unverändert',donor:'Andere Datei derselben Ausgabe',
      'cover.jpg':'cover.jpg','folder.jpg':'folder.jpg','cover.png':'cover.png','folder.png':'folder.png'});
    if(cover&&hint.donor)cover.value='donor';
    const donor=field(form,replace?'Medien-ID der geprüften Archivkopie':'Medien-ID der Bildquelle',hint.donor||'','number');
    const result=div(edits);
    button(edits,'Vorschau prüfen',async()=>{
      result.replaceChildren();
      const p={mid,replace,cover:cover?.value||'',donor:Number(donor.value),tags:{}};
      for(const [key,input] of Object.entries(inputs))if(input.value&&input.value!==m.metadata[key])p.tags[key]=input.value;
      const proposal=await post('preview',p);
      json(result,proposal);
      button(result,replace?'Ersatz nach Sicherung übernehmen':'Änderungen nach Sicherung übernehmen',async()=>{
        if(!window.confirm('Die ausgewählte Datei wird gesichert und ausgetauscht. Fortfahren?'))return;
        const done=await post('apply',{...p,revision:proposal.revision});
        result.replaceChildren();note(result,'Datei geprüft und ausgetauscht. Sicherung '+done.backup);
      });
    });
  }
  function reports(box,d){
    const f=fold(box,'Befunde · '+d.summary.pending),bar=div(f,'schedule-fields');
    const code=select(bar,'Prüfung',{'':'Alle',...Object.fromEntries(Object.entries(codes).map(([k,v])=>[k,v+' ('+(d.counts[k]||0)+')']))});
    const hidden=field(bar,'Zurückgestellte Hinweise anzeigen',false,'checkbox'),list=div(f);
    async function show(offset=0){
      const rows=await actions('findings',{code:code.value,hidden:hidden.checked,offset});list.replaceChildren();
      if(!rows.rows.length)note(list,'Keine passenden Befunde.');
      for(const issue of rows.rows){
        const line=fold(list,(codes[issue.code]||issue.code)+' · '+issue.title);
        json(line,issue.details);
        const comp=issue.details.comparison;
        if(comp)note(line,'Aufnahme-ID '+comp.recording+' · Mastering '+comp.mastering+' · Laufzeitdifferenz '+comp.delta_ms+' ms · '+(issue.details.lower_quality?'Niedrigere technische Qualität bei '+issue.details.lower_quality:'Keine Rangfolge'));
        if(issue.code==='upconversion')note(line,'Starker Höhenabfall um '+issue.details.cutoff_hz+' Hz in '+issue.details.hits+' von '+issue.details.windows+' Proben. Auch eine gefilterte Originalaufnahme ist möglich.');
        if(issue.code==='changed_file')note(line,'Neue Prüfsumme · '+(issue.details.pcm_equal?'Tonspur gleich':'Tonspur geändert oder ungeklärt')+' · Verursacher unbekannt');
        if(issue.code==='similar')note(line,'Eine gemeinsame Kennung oder ähnliche Klangprobe ist ein Hinweis. Vor einer Entscheidung beide Fassungen vergleichen.');
        const buttons=div(line,'card-actions'),slot=div(line);
        const ids=[issue.details.mid,issue.details.other,issue.details.donor,...(issue.details.alternatives||[])].filter(Boolean);
        for(const mid of new Set(ids))button(buttons,'Nachweis #'+mid,()=>detail(slot,mid,issue.details));
        if(!['defect','error','service_error'].includes(issue.code))button(buttons,hidden.checked?'Einblenden':'Zurückstellen',async()=>{
          await post('dismiss',{id:issue.id,hidden:!hidden.checked});await show(offset);
        });
      }
      page(list,rows,show);
    }
    button(bar,'Befunde anzeigen',()=>show());
  }
  function evidence(box){
    const f=fold(box,'Medienindex auf der NVMe'),bar=div(f,'schedule-fields');
    const kind=select(bar,'Medium',{'':'Alle Medien',...kinds}),q=field(bar,'Titel, Pfad oder Kennung',''),list=div(f);
    async function show(offset=0){
      const rows=await actions('catalog',{kind:kind.value,q:q.value,offset});list.replaceChildren();
      note(list,Object.entries(rows.counts).map(([k,v])=>kinds[k]+' · '+v).join(' / ')||'Noch keine Nachweise.');
      for(const r of rows.rows){
        const line=div(list);
        button(line,'#'+r.id+' · '+r.source+' · '+(r.title||r.path||r.item),()=>detail(slot,r.id));
        const slot=div(line);
      }
      page(list,rows,show);
    }
    button(bar,'Nachweise laden',()=>show());
  }
  function settings(box,d){
    const cfg=fold(box,'Wartungsprofil'),fields=div(cfg,'schedule-fields'),inputs={};
    for(const [k,v] of Object.entries({enabled:'Nachtprüfung aktiv',lidarr:'Lidarr-Ausgaben abgleichen',jellyfin:'Jellyfin abgleichen',
      subsonic:'Navidrome abgleichen',edit:'Einzelkorrekturen nach Vorschau erlauben'}))inputs[k]=field(fields,v,options[k],'checkbox');
    const sources={};
    for(const [k,v] of Object.entries(roots))sources[k]=field(fields,v+' · /'+k,options.roots.includes(k),'checkbox');
    inputs.jf_root=field(fields,'Musikpfad in Jellyfin',options.jf_root);
    for(const [k,v] of Object.entries({interval:'Abstand in Stunden',batch:'Prüfungen je Durchlauf',seconds:'Zeitbudget in Sekunden',
      min_cover:'Kürzeste Bildseite in Pixeln',service_hours:'Dienstnachweise in Stunden'}))inputs[k]=field(fields,v,options[k],'number');
    note(cfg,'Die ausgewählten Ordner werden nur während der Medienwartung gelesen. Audiodaten werden nur bei neuen oder geänderten Dateien geprüft.');
    note(cfg,'Für Korrekturen sind eine erneute Freigabe je Datei, der bestätigte Testimport und /music-library-write erforderlich.');
    note(cfg,'Jellyfin und Navidrome verwenden die Zugänge der Musikquellen. Navidrome heißt dort OpenSubsonic.');
    button(cfg,'Profil speichern',async()=>{
      const values={roots:Object.keys(sources).filter(k=>sources[k].checked)};
      for(const [k,n] of Object.entries(inputs))values[k]=n.type==='checkbox'?n.checked:n.type==='number'?Number(n.value):n.value;
      if(values.edit&&!window.confirm('Einzelkorrekturen nach Vorschau und Sicherung zulassen?'))return;
      render(await post('save',{options:values}));
    });
  }
  function render(d){
    profile=d.revision;options=d.options;body.replaceChildren();
    const run=d.run,s=d.summary;
    note(body,[statuses[s.state]||s.state,s.message,when(s.updated)].filter(Boolean).join(' · '));
    if(!d.music_active)note(body,'Das Musikmodul ist pausiert. Der Medienindex bleibt lesbar.');
    note(body,[s.reviewed+' geprüft',(run.cached||0)+' wiederverwendet',(run.albums||0)+' Alben',s.pending+' offen',s.errors+' Fehler'].join(' · '));
    const actionsBar=div(body,'card-actions');
    button(actionsBar,'Stand aktualisieren',async()=>render(await actions('status')));
    if(options.enabled&&!d.stale)button(actionsBar,'Für die Wartung vormerken',async()=>render(await post('schedule')));
    reports(body,d);evidence(body);settings(body,d);
    const backups=fold(body,'Sicherungen und Rücknahme');
    if(!d.backups.length)note(backups,'Keine korrigierten Bibliotheksdateien.');
    for(const b of d.backups){
      const line=div(backups);note(line,[when(b.at),b.path,b.state].join(' · '));
      if(b.state==='pending')button(line,'Unterbrochenen Austausch nur nachprüfen',async()=>{
        await post('reconcile',{token:b.token,proof:b.proof});render(await actions('status'));
      });
      if(['edited','replaced'].includes(b.state))button(line,'Original wiederherstellen',async()=>{
        if(!window.confirm('Gesicherte Originaldatei wiederherstellen? Bei einer Reparatur ist dies die defekte Fassung.'))return;
        await post('restore',{token:b.token,proof:b.proof});render(await actions('status'));
      });
    }
    const offset=d.offset||0;
    if(offset)button(backups,'Neuere Sicherungen',async()=>render(await actions('status',{offset:offset-20})));
    if(d.backups.length===20)button(backups,'Ältere Sicherungen',async()=>render(await actions('status',{offset:offset+20})));
    if(offset)backups.open=true;
  }
  root.ontoggle=async()=>{
    if(!root.open||loaded)return;
    loaded=true;try{render(await actions('status'));}catch(e){loaded=false;error(body,e);}
  };
};
