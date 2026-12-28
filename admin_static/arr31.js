/* Arr import decisions. Loading the panel reads local state only. */
window.BAarr31 = async function(root, call) {
  'use strict';
  const ask=(action,p={})=>call('discovery_arr31_'+action,p);
  const el=(p,tag,text='',cls='')=>{
    const child=document.createElement(tag); child.className=cls; child.textContent=text; p.append(child); return child;
  };
  const help=(p,title)=>el(p,'p',title,'help');
  const bar=p=>el(p,'div','','card-actions');
  const group=(p,name)=>{const d=el(p,'details','','podcast-settings');el(d,'summary',name);return d;};
  const when=stamp=>new Date(stamp*1000).toLocaleString('de-DE');
  function button(p,name,run) {
    const b=el(p,'button',name,'secondary'); b.type='button';
    let error;
    b.onclick=async()=>{
      b.disabled=true;
      if(error)error.remove();
      try{await run();}
      catch(e){error=help(p,e.message||'Aktion nicht abgeschlossen. Verlauf prüfen.');error.setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(p,name,type,value,values=null) {
    const label=el(p,'label',name+' ');
    const f=el(label,values?'select':'input');
    if(values){
      for(const [id,title] of Object.entries(values))el(f,'option',title).value=id;
    }else f.type=type;
    if(type==='checkbox')f.checked=value;else f.value=value;
    return f;
  }
  const check=(p,name,value=false)=>field(p,name,'checkbox',value);
  const menu=(p,label,value,values)=>field(p,label,'select',value,values);
  const titles={copy:'Kopieren',move:'Verschieben',delete:'Löschen',quality:'Qualität ablehnen',queue:'Lidarr bereinigen',scores:'Soundtrack'};
  function render(s) {
    root.replaceChildren();
    const c=s.options, revision=s.revision;
    const top=bar(root);
    button(top,'Stand neu laden',async()=>render(await ask('state')));
    help(root,'Aufträge werden im Medienfenster einzeln ausgeführt. Vor jeder Änderung werden die Nachweise erneut geprüft.');
    if(s.changed)help(root,'Eine Verbindung oder Freigabe wurde geändert. Die automatische Verarbeitung ist ausgesetzt.');
    const log=group(root,'Aufträge und Prüfungen ('+s.jobs.length+')');
    log.open=s.jobs.some(r=>r.status==='Vorgemerkt');
    for(const [name,stamp] of Object.entries(s.schedule))help(log,name+' · nächste Prüfung '+when(stamp));
    for(const [name,m] of Object.entries(s.notes||{}))help(log,name+' · '+when(m.at)+' · '+m.reason);
    if(!s.jobs.length)help(log,'Noch keine Aufträge für diese Freigabe.');
    for(const r of s.jobs){
      const line=el(log,'div','','review-file');
      el(line,'strong',r.title+' · '+r.status);
      help(line,when(r.at)+' · '+r.service+' · '+titles[r.kind]+' · '+r.detail);
      if(r.status==='Vorgemerkt')button(line,'Widerrufen',async()=>render(await ask('cancel',{revision,id:r.id})));
    }
    const locks=group(root,'Lokale Sperrliste für Lidarr ('+(s.blocks||[]).length+')');
    help(locks,'Die Sperren gelten in Books & Audio für die aktuelle Lidarr-Adresse. Lidarr und andere Programme können selbstständig weiterarbeiten. Es wird keine Sperre an Lidarr gesendet. Die Warteschlange und die Clientdateien bleiben erhalten.');
    help(locks,'Ohne eindeutige Kennung der Veröffentlichung gilt eine Sperre nur für den belegten Download. Automatische Albumsuchen pausieren für betroffene Alben. Andere eindeutig unterscheidbare Ausgaben dürfen importiert werden.');
    if(!s.blocks?.length)help(locks,'Keine lokalen Sperren für diese Adresse.');
    for(const entry of s.blocks||[]){
      const line=el(locks,'div','','review-file');
      el(line,'strong',entry.title+' · '+entry.indexer);
      help(line,when(entry.at)+' · '+entry.client+' · Warteschlangeneintrag '+entry.queue+' · Album '+entry.album+' · '+entry.reason);
      help(line,'Erkannt über '+entry.kind+' · Kennung '+entry.id.slice(0,10));
      button(line,'Lokal entsperren',async()=>{
        if(window.confirm(entry.title+'\nLokale Sperre aufheben? Die Automatik darf künftig wieder suchen. Für den bisherigen Download kannst du die Prüfung manuell starten.')){
          render(await ask('unblock',{revision,id:entry.id,proof:entry.proof,confirm:true}));
        }
      });
    }
    const settings=group(root,'Berechtigungen und Zeitplan');
    help(settings,'Speichern ersetzt die bisherige Freigabe und widerruft offene Aufträge. Aktiviere nur die gewünschten Automatiken.');
    const fields={};
    const controls=p=>el(p,'div','','schedule-fields');
    const toggle=(p,k,label)=>{fields[k]=check(p,label,c[k]);};
    const number=(p,k,label,min,max)=>{
      const f=fields[k]=field(p,label,'number',c[k]); f.min=min; f.max=max; f.step=1;
    };
    const services=['sonarr','radarr','readarr','lidarr'];
    const interval=controls(settings);
    number(interval,'minutes','Prüfintervall in Minuten (30–10.080)',30,10080);
    el(settings,'h4','Import und Qualität');
    toggle(settings,'move','Verschieben nach Einzelprüfung erlauben');
    help(settings,'Erfordert einen freigegebenen Importordner, SABnzbd oder NZBGet und einen vollständigen Dateinachweis. Teilimporte werden kopiert.');
    const quality=controls(settings);
    const auto=services.map(a=>[a,check(quality,a+' · niedrigere oder gleiche Qualität automatisch ablehnen',c.quality.includes(a))]);
    toggle(settings,'quality_remove','Bei Ablehnung auch den Arr-Eintrag entfernen. Die Clientdateien bleiben erhalten.');
    el(settings,'h4','Fehlgeschlagene Lidarr-Importe');
    const modes=controls(settings);
    fields.queue=menu(modes,'Aktion',c.queue,{off:'Aus',block:'Nur lokal sperren',remove:'Nur entfernen',both:'In Lidarr sperren und entfernen'});
    fields.when=menu(modes,'Bedingung',c.when,{defect:'Bestätigter Defekt',missing:'Fehlende Titel',metadata:'Fehlende Metadaten',always:'Jeder fehlgeschlagene Import'});
    toggle(modes,'retry','Nach Sperre und Entfernung in Lidarr Ersatzsuche starten');
    fields.queue.onchange=()=>{
      fields.retry.disabled=fields.queue.value!=='both';
      if(fields.retry.disabled)fields.retry.checked=false;
    };
    fields.queue.onchange();
    toggle(modes,'auto_clean','Passende Importe automatisch bearbeiten');
    help(settings,'„Nur lokal sperren“ lässt die Lidarr-Warteschlange und den Client unverändert. Die Sperre gilt nur in Books & Audio. Entsperren ist oben in der lokalen Sperrliste möglich.');
    if(s.dry)help(settings,'Die Importpflege läuft im Testmodus. Derzeit ist nur die Vorschau verfügbar.');
    el(settings,'h4','Soundtracks automatisch in Lidarr aufnehmen');
    help(settings,'Reihen und Filme werden nach den Tags und der Überwachung der jeweiligen Quelle ausgewählt. Nur eindeutige Treffer mit passendem Jahr werden unbeobachtet hinzugefügt. Es startet keine Suche nach Downloads.');
    const src=controls(settings);
    const sources=['sonarr','radarr'].map(a=>[a,check(src,a,c.sources.includes(a))]);
    toggle(src,'new_artists','Auch neue Künstler erlauben');
    number(src,'quality_profile','Lidarr-Qualitätsprofil-ID',0,2147483647);
    number(src,'metadata_profile','Lidarr-Metadatenprofil-ID',0,2147483647);
    const consent=check(settings,'Ausgewählte Film- und Serientitel für die Suche an MusicBrainz senden');
    const approve=check(settings,'Gewählte Regeln, automatische Aktionen und Widerruf offener Aufträge bestätigen');
    button(settings,'Regeln speichern',async()=>{
      if(!approve.checked)throw Error('Bitte die Regeln bestätigen.');
      const options={};
      for(const [k,f] of Object.entries(fields))options[k]=f.type==='checkbox'?f.checked:f.type==='number'?Number(f.value):f.value;
      const chosen=list=>list.filter(pair=>pair[1].checked).map(pair=>pair[0]);
      options.quality=chosen(auto);options.sources=chosen(sources);
      render(await ask('settings',{options,consent:consent.checked,confirm:true,revision}));
    });
    function batch(label,rows,actions,args) {
      const area=group(root,label+' ('+rows.length+')');
      const selected=rows.map(r=>[r.id,check(el(area,'div','','review-file'),r.title+(r.due?' · ab '+when(r.due):''))]);
      const controls=bar(area), preview=el(area,'div');
      for(const [kind,title,parameters] of actions){
        button(controls,title,async()=>{
          preview.replaceChildren();
          const ids=selected.filter(pair=>pair[1].checked).map(pair=>pair[0]);
          if(kind!=='queue'&&(!ids.length||ids.length>20))throw Error('Bitte 1 bis 20 Einträge wählen.');
          const plan=await ask('prepare',{...args,...parameters,kind,ids,revision});
          el(preview,'h4','Vorschau · '+titles[kind]);
          for(const row of plan.rows)help(preview,row.title+' · '+row.detail);
          help(preview,'Die Bestätigung gilt für alle angezeigten Einträge und verfällt nach fünf Minuten.');
          const phrase=field(preview,'Zur Bestätigung „'+plan.phrase+'“ eingeben','text','');
          button(preview,'Verbindlich vormerken',async()=>{
            if(phrase.value!==plan.phrase)throw Error('Bestätigung stimmt nicht überein.');
            render(await ask('confirm',{revision,key:plan.key,confirm:true,phrase:phrase.value}));
          });
        });
      }
    }
    help(root,'Vorschläge stammen aus der Importprüfung unter „Bibliothek, Suche und Qualität“. Dort auch die Importordner und die Schonfrist für Löschungen festlegen.');
    for(const service of services){
      const actions=[['quality','Ablehnung prüfen']];
      if(service!=='lidarr')actions.unshift(['copy','Kopie prüfen']);
      if(service!=='lidarr'&&c.move)actions.push(['move','Verschieben prüfen']);
      if(s.profiles.includes(service))batch(service,s.cases.filter(r=>r.service===service),actions,{service});
    }
    batch('Vorgemerkte Dateien',s.deleting,[
      ['delete','Dateien löschen',{mode:'file'}],['delete','Löschen und Überwachung beenden',{mode:'stop'}],
      ['delete','Löschen und Staffelüberwachung beenden',{mode:'season'}],
      ['delete','Löschen und leeren Eintrag entfernen',{mode:'drop'}]],{});
    if(c.queue!=='off')batch('Lidarr-Warteschlange',[],[['queue','Bis zu 20 passende Fehlimporte prüfen']],{});
  }
  render(await ask('state'));
};
