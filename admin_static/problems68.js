/* Each write refers to one reviewed revision. No scan or provider calls on render. */
window.BAproblems68=async function(root,call){
  'use strict';
  const areas={media:'Mediendateien',catalog:'Kataloge',server:'Server'};
  const modes={off:'Aus',observe:'Beobachten',review:'Nach Freigabe',auto:'Automatisch'};
  const states={review:'Prüfen',manual:'Manuell prüfen',failed:'Fehlgeschlagen',running:'In Arbeit',
    uncertain:'Ergebnis offen',waiting:'Wartet',held:'Zurückgestellt',approved:'Freigegeben',resolved:'Behoben'};
  const risks={read:'Nur lesen',write:'Änderung',replace:'Datei ersetzen',delete:'Löschung'};
  const enabled=mode=>['review','auto'].includes(mode);
  const date=t=>t?new Date(t*1000).toLocaleString('de-DE',{dateStyle:'short',timeStyle:'short'}):'Noch nicht geprüft';
  const add=(parent,tag,text='',cls='')=>{
    const child=document.createElement(tag);
    child.textContent=text;
    child.className=cls;
    parent.append(child);
    return child;
  };
  const div=(p,cls='')=>add(p,'div','',cls);
  const note=(p,t)=>add(p,'p',t,'help');
  const fold=(p,title,cls='')=>{
    const box=add(p,'details','',cls);
    add(box,'summary',title);
    return box;
  };
  const check=(p,t,initial=false)=>{
    const label=add(p,'label','','check68'),box=add(label,'input');
    box.type='checkbox';box.checked=initial;add(label,'span',t);
    return box;
  };
  const page=div(root,'problems68');
  const feedback=add(page,'p','','help');
  feedback.setAttribute('role','status');
  const body=div(page);
  let busy=false,dirty=false,filter='open',offset=0,data,settingsOpen=false,serverOpen=false;
  async function run(fn){
    if(busy)return;
    busy=true;
    body.inert=true;
    body.setAttribute('aria-busy','true');
    feedback.className='help';
    feedback.textContent='Bitte warten …';
    try{await fn();}
    catch(error){
      feedback.className='notice error';
      feedback.textContent=error.message||'Keine Antwort. Vor einer weiteren Freigabe den Verlauf prüfen.';
      feedback.scrollIntoView?.({block:'nearest'});
    }finally{
      if(feedback.textContent==='Bitte warten …')feedback.textContent='';
      body.inert=false;
      body.setAttribute('aria-busy','false');
      busy=false;
    }
  }
  function button(p,label,fn,cls='secondary'){
    const b=add(p,'button',label,cls);
    b.type='button';
    b.onclick=()=>run(fn);
    return b;
  }
  async function load(next=filter,skip=offset,message=''){
    if(dirty&&!window.confirm('Ungespeicherte Regeln verwerfen?'))return;
    const result=await call('problems68_status',{filter:next,offset:skip});
    if(skip&&skip>=result.total)return load(next,Math.max(0,skip-40),message);
    filter=next;offset=skip;data=result;dirty=false;
    render();
    feedback.textContent=message;
  }
  async function send(action,request,prompt,success){
    if(dirty&&action!=='settings')throw new Error('Zuerst die geänderten Regeln speichern oder verwerfen.');
    if(!window.confirm(prompt))return;
    const result=await call('problems68_'+action,{revision:data.revision,confirm:true,...request});
    dirty=false;
    try{await load(filter,offset,result?.message||success);}
    catch{throw new Error('Aktion übermittelt. Bitte die Liste aktualisieren und das Ergebnis kontrollieren.');}
    feedback.scrollIntoView?.({block:'nearest'});
  }
  function settings(parent,cfg){
    const box=fold(parent,'Prüfregeln und Berechtigungen','panel');
    box.open=settingsOpen;
    box.ontoggle=()=>{settingsOpen=box.open;};
    note(box,'Beobachten sammelt Befunde. Nach Freigabe startest du einzelne Maßnahmen. Im automatischen Modus können erlaubte Maßnahmen auch für bereits offene Befunde anlaufen.');
    const form=add(box,'form'),inputs={},labels={};
    const grid=div(form,'schedule-fields');
    function field(key,title,choices,min,max){
      labels[key]=title;
      const label=add(grid,'label',title);
      const n=inputs[key]=add(label,choices?'select':'input');
      if(choices){
        for(const [id,t] of Object.entries(choices))add(n,'option',t).value=id;
      }else if(min){
        n.type='number';n.min=min;n.max=max;
      }else{
        n.type='text';n.pattern='[a-z]{2,3}';n.maxLength=3;
      }
      n.required=true;n.value=cfg[key];
    }
    for(const [key,name] of Object.entries(areas))field(key,name,modes);
    field('ai','KI-Bewertung',{off:'Aus',observe:'Keine neue Anfrage',review:'Auf Anfrage',auto:'Automatisch'});
    field('interval','Intervall in Minuten',null,5,1440);
    field('limit','Aufträge je Bereich und Lauf',null,1,100);
    const catalogs={arr:'Arr-Dienst',jellyfin:'Jellyfin',nfo:'NFO-Dateien'};
    field('master','Führender Katalog',catalogs);
    field('master_episode','Katalog für Serienfolgen',{inherit:'Wie führender Katalog',...catalogs});
    field('master_movie','Katalog für Filme',{inherit:'Wie führender Katalog',...catalogs});
    note(form,'Servervorgaben je Medienart haben Vorrang. Nur bei führendem Arr-Dienst sind automatische Korrekturen an NFO und Jellyfin möglich.');
    field('audio','Audiosprache (z. B. de)');
    field('subtitles','Untertitelsprache (z. B. en)');
    add(form,'h3','Erlaubte Änderungen');
    const rights=div(form,'rights68');
    for(const [key,title] of Object.entries({allow_remux:'Videocontainer verlustfrei erneuern',
      allow_replace:'Defekte Veröffentlichung sperren und ersetzen',allow_bazarr:'Untertitel über Bazarr anfordern',
      allow_refresh:'Katalogeinträge und Metadaten aktualisieren'})){labels[key]=title;inputs[key]=check(rights,title,cfg[key]);}
    note(form,'Bei KI-Anfragen erhält der eingerichtete Anbieter den Befund und die vorgeschlagene Maßnahme. Die Bewertung erteilt keine Freigabe.');
    form.oninput=()=>{dirty=true;};
    const bar=div(form,'bar68');
    add(bar,'button','Regeln speichern','primary').type='submit';
    button(bar,'Verwerfen',()=>{dirty=false;render();},'quiet');
    form.onsubmit=e=>{
      e.preventDefault();
      return run(async()=>{
        const settings={...cfg};
        for(const [k,n] of Object.entries(inputs))settings[k]=n.type==='checkbox'?n.checked:n.type==='number'?Number(n.value):n.value;
        const changes=Object.keys(inputs).filter(k=>settings[k]!==cfg[k]).map(k=>{
          const input=inputs[k];
          return labels[k]+' → '+
            (input.type==='checkbox'?(input.checked?'Ja':'Nein'):input.selectedOptions?.[0]?.textContent||input.value);
        });
        if(!changes.length){dirty=false;feedback.textContent='Keine Änderungen.';return;}
        await send('settings',{settings},'Regeln ändern und offene Freigaben neu prüfen?\n\n'+changes.join('\n'),'Regeln gespeichert.');
      });
    };
  }
  function server(parent,cfg,s){
    const box=fold(parent,'Server und Sicherungen · '+(s.connected?'Verbunden':'Nicht verbunden'),'panel');
    box.open=serverOpen;box.ontoggle=()=>{serverOpen=box.open;};
    if(s.version)note(box,'Serverversion '+s.version);
    if(s.last?.state)note(box,[date(s.last.at),states[s.last.state]||s.last.state,s.last.message].filter(Boolean).join(' · '));
    for(const [key,label] of Object.entries({components:'Komponenten',checks:'Prüfungen',backups:'Sicherungen'})){
      if(!s[key]?.length)continue;
      add(box,'h3',label);
      for(const row of s[key]){
        const line=div(box,'bar68 row68');
        add(line,'strong',row.name);
        const ok=(key==='backups'?row.verified:row.ok)===true;
        add(line,'span',ok?'Bestätigt':'Prüfen','badge '+(ok?'good':'warning'));
        if(row.detail||row.version)add(line,'span',row.detail||row.version,'help');
      }
    }
    if(!s.connected)note(box,'Für Serveraktionen ist ein aktueller Verbindungsnachweis erforderlich.');
    else if(!enabled(cfg.server))note(box,'Für Serveraktionen unter Prüfregeln „Nach Freigabe“ oder „Automatisch“ wählen.');
    for(const job of s.jobs||[]){
      const line=div(box,'bar68 row68');
      add(line,'strong',job.label);
      button(line,'Serverauftrag starten',()=>send('host',{id:job.id,hash:job.hash},
        'Diesen Serverauftrag ausführen?\n\n'+job.label,'Serverauftrag übermittelt.')).disabled=
        !s.connected||!enabled(cfg.server)||!job.id||!job.hash;
    }
  }
  function card(parent,row,cfg){
    const article=add(parent,'article','','case68');
    const top=div(article,'bar68');
    const warn=['uncertain','failed'].includes(row.state);
    add(top,'span',states[row.state]||row.state,'badge '+(warn?'bad':row.state==='resolved'?'good':'warning'));
    add(top,'span',areas[row.area]+' · '+date(row.at),'help');
    add(article,'h3',row.title||'Befund ohne Titel');
    add(article,'p',row.reason);
    if(row.note&&row.note!==row.reason)note(article,row.note);
    if(row.proposal)add(article,'p',row.proposal,'proposal68');
    note(article,[risks[row.risk]||row.risk,row.duration,row.cost].filter(Boolean).join(' · '));
    if(row.ai){
      const box=div(article,'advice68');
      add(box,'strong',row.ai.ok?'KI-Bewertung':'KI-Bewertung nicht verfügbar');
      add(box,'p',row.ai.text);
      note(box,[row.ai.model,row.ai.confidence!=null?'Konfidenz '+row.ai.confidence:''].filter(Boolean).join(' · '));
    }
    const proof=fold(article,'Nachweise und Verlauf');
    note(proof,'Erstmals '+date(row.first)+' · Zuletzt gesehen '+date(row.seen)+' · Versuche '+(row.attempts||0));
    if(row.evidence&&row.evidence!=='{}'){
      let text=row.evidence;
      try{text=JSON.stringify(JSON.parse(text),null,2);}catch{/* Some evidence is truncated. */}
      add(proof,'pre',text);
    }
    for(const h of [...(row.history||[])].reverse())note(proof,[date(h.at),states[h.state]||h.state,h.message].join(' · '));
    if(['running','resolved'].includes(row.state))return;
    const ref={id:row.id,rev:row.rev};
    const canApprove=row.allowed&&enabled(cfg[row.area])&&['review','manual','held','failed','uncertain'].includes(row.state);
    let checked;
    if(row.state==='uncertain'){
      add(article,'p','Die letzte Ausführung wurde unterbrochen. Vor einer Wiederholung den Zielzustand im Dienst prüfen.','notice error');
      if(canApprove)checked=check(article,'Ich habe geprüft, dass die Maßnahme noch erforderlich ist.');
    }
    const bar=div(article,'bar68');
    if(canApprove){
      const b=button(bar,row.state==='held'?'Zurückstellung aufheben und freigeben':'Maßnahme freigeben',()=>{
        if(checked&&!checked.checked)return;
        return send('approve',{...ref,checked:!!checked?.checked},
          ['Diese Maßnahme einmal freigeben?',row.title,row.proposal,risks[row.risk]].filter(Boolean).join('\n'),'Maßnahme freigegeben.');
      },'primary');
      if(checked){b.disabled=true;checked.onchange=()=>{b.disabled=!checked.checked;};}
    }
    if(!['held','uncertain'].includes(row.state))button(bar,'Zurückstellen',()=>send('hold',ref,
      'Diesen Befund zurückstellen?\n\n'+row.title,'Befund zurückgestellt.'));
    if(enabled(cfg.ai)&&cfg[row.area]!=='off')button(bar,'KI-Bewertung anfordern',()=>send('ai',ref,
      'Befund und vorgeschlagene Maßnahme zur Bewertung an den eingerichteten KI-Anbieter senden?','KI-Anfrage abgeschlossen.'),'quiet');
  }
  function render(){
    body.replaceChildren();
    const cfg=data.config;
    const summary=div(body,'panel');
    const head=div(summary,'bar68');
    add(head,'h2',data.open===1?'1 offener Befund':data.open+' offene Befunde','grow68');
    button(head,'Aktualisieren',()=>load());
    button(head,'Prüfung vormerken',()=>send('scan',{},'Alle aktiven Bereiche zur Prüfung vormerken? Automatisch erlaubte Maßnahmen können anschließend starten.','Prüfung vorgemerkt.'),'primary').disabled=
      Object.keys(areas).every(k=>cfg[k]==='off');
    const grid=div(summary,'scans68');
    for(const [key,title] of Object.entries(areas)){
      const scan=data.scans?.[key],box=div(grid);
      add(box,'strong',title);
      add(box,'span',modes[cfg[key]],'mode68');
      note(box,scan?[date(scan.at),scan.message].join(' · '):'Noch keine Prüfung');
    }
    settings(body,cfg);
    server(body,cfg,data.server||{});
    const list=div(body,'panel'),nav=div(list,'bar68');
    for(const [key,title] of Object.entries({open:'Offen',resolved:'Behoben',all:'Alle',...areas})){
      const b=button(nav,title,()=>load(key,0),'quiet');
      b.setAttribute('aria-pressed',String(key===filter));
    }
    if(!data.total)note(list,'Keine Befunde in dieser Ansicht.');
    for(const entry of data.entries)card(list,entry,cfg);
    if(data.total>40){
      const bar=div(list,'bar68');
      button(bar,'Zurück',()=>load(filter,offset-40)).disabled=!offset;
      add(bar,'span',(offset+1)+'–'+(offset+data.entries.length)+' von '+data.total,'help');
      button(bar,'Weiter',()=>load(filter,offset+40)).disabled=offset+40>=data.total;
    }
  }
  await run(()=>load());
  if(!data)button(body,'Erneut laden',()=>load());
};
