/* Each confirmation references exactly one short-lived server-side preview. */
(() => {
  'use strict';
  function add(p,tag,text='',cls='') {
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    n.textContent=text;
    p.append(n);
    return n;
  }
  const note=(p,t)=>add(p,'p',t,'help');
  const field=(p,t,v)=>{const n=add(add(p,'label',t),'input');n.value=v||'';return n;};
  function button(p,t,run){
    const b=add(p,'button',t,'secondary');
    b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      try{await run();}
      catch(e){add(p,'p',e.message||'Fehler bei der Prüfung','notice error').setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
  }
  window.BAaudio66=(parent,call)=>{
    const box=add(parent,'details','','panel podcast-settings');
    add(box,'summary','Bestätigte Korrekturen für einzelne Musikdateien');
    note(box,'Diese Zuordnungen gelten für exakt dieselbe Datei. Künstleraliase lassen sich unter „Musikerkennung“ bearbeiten.');
    const body=add(box,'div');
    function show(data){
      body.replaceChildren();
      if(!data.corrections.length)note(body,'Noch keine Einzelkorrekturen gespeichert.');
      for(const row of data.corrections){
        const line=add(body,'div','','review-card');
        add(line,'strong',row.artist+' · '+row.title);
        note(line,[row.original,row.original_title,row.id.slice(0,12)].filter(Boolean).join(' · '));
        button(line,'Korrektur entfernen',async()=>{
          if(window.confirm('Diese Zuordnung für künftige Prüfungen entfernen?'))
            show(await call('audio66_forget',{id:row.id,confirmed:true,revision:data.revision}));
        });
      }
    }
    button(box,'Korrekturen laden',async()=>show(await call('audio66_status',{})));
  };
  window.BAaudio66Job=(parent,call,item)=>{
    const box=add(parent,'details','','podcast-settings');
    add(box,'summary','Aufnahmen einzeln prüfen und übernehmen');
    note(box,'Für abgeschlossene Fehlimporte mit Zuordnungsproblemen. Die Prüfung verwendet das freigegebene Musikprofil und bei Bedarf die aktivierten Erkennungsdienste.');
    const day=field(box,'Einmal tagsüber im Leerlauf prüfen (7–19 Uhr)','');
    day.type='checkbox';
    const feedback=add(box,'p','','help'),body=add(box,'div');
    feedback.setAttribute('role','status');
    async function send(action,params){
      feedback.textContent='Auftrag läuft …';
      try{return await call('audio66_'+action,{id:item.id,...params});}
      finally{feedback.textContent='';}
    }
    function render(data,manual){
      body.replaceChildren();
      const p={ticket:data.ticket,confirmed:true,day:manual};
      data.tracks.forEach((row,index)=>{
        const card=add(body,'div','','review-card'),z=row.target;
        add(card,'strong',[(index+1)+'.',row.artist,row.title,row.label].filter(Boolean).join(' · '));
        note(card,[Math.round(row.duration/1000)+' s',row.reason,row.receipt?.command?'Lidarr #'+row.receipt.command:''].filter(Boolean).join(' · '));
        if(z)note(card,['Ziel',z.artist,z.edition,z.disc+'.'+z.pos,z.title,'Δ '+row.delta+' ms'].join(' · '));
        const proof=row.recognition;
        if(proof){
          const n=add(card,'details');
          add(n,'summary','Erkennungsnachweise');
          const methods={indexed:'berechnet',cached:'aus lokalem Speicher',held:'zurückgestellt',off:'aus'};
          const external={off:'aus',cached:'gespeichert',ok:'abgefragt',backoff:'Wartezeit',error:'Fehler'};
          const state={corrected:'Bestätigte Korrektur',ok:'Vorschlag',unknown:'nicht eindeutig',error:'Fehler',off:'aus',held:'zurückgestellt'};
          const count=v=>Array.isArray(v)?v.length:Number.isInteger(v)?v:null;
          if(proof.corrected)note(n,'Bestätigte Dateikorrektur berücksichtigt.');
          if(proof.status||proof.model)note(n,['KI-Erkennung',state[proof.status]||proof.status,proof.model,
            proof.cached?'Cachetreffer':'',proof.status==='ok'&&Number.isFinite(proof.confidence)?proof.confidence+' % Konfidenz':''].filter(Boolean).join(' · '));
          if(proof.artist||proof.title)note(n,[proof.artist,proof.title].filter(Boolean).join(' · '));
          if(proof.sound)note(n,['Akustischer Fingerabdruck',methods[proof.sound]||proof.sound,
            count(proof.matches)!=null?count(proof.matches)+' Treffer':''].filter(Boolean).join(' · '));
          if(proof.external)note(n,['AcoustID',external[proof.external]||proof.external,
            count(proof.recordings)!=null?count(proof.recordings)+' Aufnahmen':''].filter(Boolean).join(' · '));
          note(n,'Für die Übernahme gelten weiterhin die Dateiprüfung und die freie Zielposition in Lidarr.');
        }
        const fix=row.match.fix;
        if(fix)note(card,'Bestätigte Korrektur · '+fix.artist+' · '+fix.title);
        if(row.match.aliases?.length)note(card,'Bestätigte Aliase · '+row.match.aliases.join(', '));
        if(data.applied||!row.file)return;
        const edit=add(card,'details');
        add(edit,'summary','Erkennung korrigieren');
        const artist=field(edit,'Künstler',fix?.artist||row.artist),title=field(edit,'Titel',fix?.title||row.title);
        async function save(alias){
          if(!window.confirm(alias?'„'+row.artist+'“ künftig als Alias für „'+artist.value+'“ verwenden?':'Künstler und Titel für diese Datei speichern?'))return;
          await send('correct',{...p,index,alias,artist:artist.value,title:title.value});
          body.replaceChildren();
          note(body,'Gespeichert. Für eine neue Vorschau erneut analysieren.');
        }
        button(edit,'Für diese Datei speichern',()=>save(false));
        if(row.artist)button(edit,'Nur Künstleralias speichern',()=>save(true));
      });
      if(data.ready)button(body,data.ready+' geprüfte Aufnahmen übernehmen',async()=>{
        if(window.confirm('Alle als bereit markierten Titel dieses Auftrags erneut prüfen und auf freie Positionen kopieren? Die Quelle bleibt erhalten.'))
          render(await send('apply',p),manual);
      });
      if(data.applied)note(body,'Übernahme beendet. Die Liste der Eingänge nach der Prüfung aktualisieren.');
    }
    button(box,'Erneut analysieren',async()=>{
      body.replaceChildren();
      const manual=day.checked;
      render(await send('preview',{day:manual}),manual);
    });
  };
})();
