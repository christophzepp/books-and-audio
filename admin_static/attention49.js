/* One queue for the local control plane. Selections expire on every change of page. */
window.BAattention49=async function(root,call){
  'use strict';
  const pageNames={cardcal26:'Aufgaben und DAV',livetv26:'LiveTV-HD',music22:'Musik',books:'E-Books',audiobooks:'Hörbücher',podcasts:'Podcasts',series22:'Hörspiele',
    ai22:'KI',maintenance22:'Wartung',ntfy35:'Meldungen',problems68:'Probleme und Reparaturen',deliveries:'Podcastzustellung'};
  const names={critical:'Kritisch',decision:'Prüfen',retry:'Erneuter Versuch',window:'Medienfenster',running:'In Arbeit',fixed:'Erledigt'};
  const elem=(p,t,text='',cls='')=>{
    const n=document.createElement(t);n.textContent=text;n.className=cls;p.append(n);return n;
  };
  const time=t=>t?new Date(t*1000).toLocaleString('de-DE',{dateStyle:'short',timeStyle:'short'}):'';
  const section=elem(root,'section','','panel queue49');
  const message=elem(section,'p','','help');
  message.setAttribute('role','status');
  const showError=err=>{message.textContent=err.message||'Keine Antwort. Vor erneuter Freigabe den Verlauf prüfen.';message.className='notice error';};
  const action=(p,label,fn,kind='secondary')=>{
    const b=elem(p,'button',label,kind);
    b.type='button';
    b.onclick=async()=>{b.disabled=true;try{await fn();}catch(e){showError(e);}finally{b.disabled=false;}};
    return b;
  };
  let group='',offset=0,generation=0;
  const stats=elem(section,'div','','metrics49');
  const bar=elem(section,'form','','filters49');
  const query=elem(elem(bar,'label','Suche'),'input');
  query.type='search';query.maxLength=150;query.placeholder='Titel oder Grund';
  const area=elem(elem(bar,'label','Bereich'),'select');
  for(const [key,title] of Object.entries({'':'Alle Bereiche',...pageNames}))elem(area,'option',title).value=key;
  const controls=elem(bar,'div','','card-actions');
  elem(controls,'button','Filtern','primary').type='submit';
  action(controls,'Zurücksetzen',()=>{group='';area.value='';query.value='';return refresh(0);});
  action(controls,'Aktualisieren',()=>refresh(offset));
  bar.onsubmit=e=>{e.preventDefault();refresh(0).catch(showError);};
  area.onchange=()=>refresh(0).catch(showError);
  const items=elem(section,'div');
  const nav=elem(section,'div','','card-actions');
  const opts=elem(root,'section','','panel queue49');
  async function history(parent,job='',off=0){
    const data=await call('attention49_history',{job,offset:off});
    parent.replaceChildren();
    if(!data.events.length)elem(parent,'p','Noch keine Einträge.','help');
    for(const entry of data.events){
      const line=elem(parent,'p');
      elem(line,'strong',time(entry.at)+' · '+entry.state);
      elem(line,'span',' · '+entry.reason);
    }
    const actions=elem(parent,'div','','card-actions');
    if(off)action(actions,'Neuere',()=>history(parent,job,off-40));
    if(data.more)action(actions,'Ältere',()=>history(parent,job,off+40));
  }
  function details(parent,job=''){
    const d=elem(parent,'details');
    elem(d,'summary',job?'Auftragsverlauf':'Verlauf aller Module');
    const target=elem(d,'div');
    d.ontoggle=()=>{if(d.open)history(target,job).catch(showError);};
  }
  function health(data){
    opts.replaceChildren();
    elem(opts,'h3','Startprüfung und Benachrichtigungen');
    const c=data.check||{};
    elem(opts,'p',c.at?'Version '+c.version+' · '+time(c.at):'Noch kein Prüfergebnis.','help');
    for(const check of c.checks||[])elem(opts,'p',(check.ok?'✓ ':'Prüfen · ')+check.name,check.ok?'help':'notice error');
    const f=elem(opts,'div','','filters49');
    const hours=elem(elem(f,'label','Alarm ab Wartezeit in Stunden'),'input');
    hours.type='number';hours.min=1;hours.max=720;hours.value=data.hours;
    action(f,'Schwelle speichern',async()=>{
      await call('safety50_hours',{hours:+hours.value});
      await refresh(offset,'Alarmgrenze gespeichert.');
    });
    action(f,'Startprüfung wiederholen',async()=>{await call('safety50_check');await refresh(offset);});
    elem(opts,'p',data.stalled+' überfällige Musikeinträge · Ein Alarm je Störung und eine Entwarnung über die eingerichteten Kanäle.','help');
    if(c.proposal){
      elem(opts,'p','Geänderte Einbindungen · '+c.changed.join(', '),'notice error');
      action(opts,'Geprüfte Einbindungen übernehmen',async()=>{
        if(!window.confirm('Hast du in Dockge Gerät und Quellordner geprüft? Nur bestätigen, wenn die ursprünglichen Daten weiterhin vorhanden sind.'))return;
        await call('safety50_confirm_mounts',{confirmed:true,proof:c.proposal});await refresh(offset);
      });
    }
    if(data.pause)action(opts,'Fehlerstopp nach Prüfung aufheben',async()=>{
      if(!window.confirm('Ist die Fehlerursache behoben? Die Automatik prüft die verbleibenden Aufträge neu.'))return;
      await call('safety50_resume',{confirmed:true,proof:data.pause});await refresh(offset);
    });
    details(opts);
  }
  async function refresh(next=0,notice=''){
    const id=++generation;
    section.setAttribute('aria-busy','true');
    message.className='help';message.textContent='Aktualisiere Übersicht …';
    items.replaceChildren();nav.replaceChildren();
    let data;
    try{data=await call('attention49_list',{group,offset:next,page:area.value,q:query.value});}
    finally{if(id===generation)section.removeAttribute('aria-busy');}
    if(id!==generation)return;
    offset=data.offset;
    stats.replaceChildren();
    for(const [key,title] of Object.entries(names)){
      const b=action(stats,'',()=>{group=group===key?'':key;return refresh(0);},'metric49');
      b.setAttribute('aria-pressed',String(group===key));
      b.dataset.kind=key;
      elem(b,'strong',data.counts[key]||0);
      elem(b,'span',title);
    }
    message.textContent=(notice?notice+' · ':'')+data.total+' Einträge · Stand '+time(data.at)+' · Medienfenster '+(data.window?'offen':'geschlossen');
    if(data.music_window_note)elem(items,'p',data.music_window_note,'help');
    const selected=new Map(),batch=elem(items,'div','','card-actions');
    const approve=action(batch,'Lücken freigeben',async()=>{
      const choices=Array.from(selected.values());
      if(!choices.length||choices.length>20)throw new Error('Bis zu 20 Alben auswählen.');
      const count=choices.reduce((n,r)=>n+r.tracks,0);
      if(!window.confirm(count+' fehlende Titel aus '+choices.length+' Aufträgen nach erneuter Prüfung importieren?\n\n'+choices.map(r=>r.title).join('\n')))return;
      const result=await call('attention49_approve',{confirmed:true,choices:choices.map(r=>r.approval)});
      await refresh(0,result.queued+' Aufträge zur Prüfung vorgemerkt.');
    },'primary');
    batch.hidden=!data.items.some(it=>it.approval);
    approve.disabled=true;
    if(!data.items.length)elem(items,'p','Für diese Auswahl gibt es keine Einträge.','help');
    for(const item of data.items){
      const card=elem(items,'article','','case49');
      const info=elem(card,'div');
      elem(info,'small',[names[item.group],pageNames[item.page],time(item.at)].filter(Boolean).join(' · '));
      elem(info,'h3',item.title);
      elem(info,'p',item.reason||'Im Modul prüfen.');
      if(item.due)elem(info,'p','Frühestens '+time(item.due),'help');
      if(item.job)details(info,item.job);
      if(item.diagnostics72?.length){
        const status={verified:'Import bestätigt',uncertain:'Import unbestätigt',held:'Album zurückgestellt'};
        if(status[item.state])elem(info,'small',status[item.state]);
      }
      for(const issue of item.diagnostics72||[]){
        elem(info,'p',issue.title+' · '+issue.reason);
        const diagnosis=elem(info,'a','Befund öffnen →');
        diagnosis.href='#problems68';
        diagnosis.onclick=()=>{window.BAcase70=issue.case70;};
      }
      const buttons=elem(card,'div','','caseactions49');
      if(item.approval){
        const label=elem(buttons,'label',item.tracks+' fehlende Titel');
        const box=elem(label,'input');box.type='checkbox';label.prepend(box);
        box.onchange=()=>{
          if(box.checked&&selected.size>=20){box.checked=false;showError(new Error('Höchstens 20 Aufträge pro Freigabe.'));return;}
          if(box.checked)selected.set(item.job,item);else selected.delete(item.job);
          approve.disabled=!selected.size;approve.textContent='Lücken freigeben ('+selected.size+')';
        };
      }
      const link=elem(buttons,'a',pageNames[item.page]+' öffnen →');link.href='#'+item.page;
      if(item.page==='music22'&&item.job&&(['uncertain','held'].includes(item.state)
           ||(item.state==='verified'&&item.diagnostics72?.length)))
        link.onclick=()=>{window.BAfocusMusic70=item.job;};
      if(item.dav71)link.onclick=()=>{window.BAdavFocus71=item.dav71;};
      if(item.notices71?.length)elem(info,'small','Letzte Meldung · '+time(item.notices71[0].at));
      if(item.reports70)link.onclick=()=>{window.BAreports70=true;};
      if(item.page==='problems68'&&item.case70)link.onclick=()=>{window.BAcase70=item.case70;};
    }
    if(offset)action(nav,'Zurück',()=>refresh(Math.max(0,offset-40)));
    if(data.total)elem(nav,'span',(offset+1)+'–'+(offset+data.items.length)+' von '+data.total,'help');
    if(offset+data.items.length<data.total)action(nav,'Weiter',()=>refresh(offset+40));
    health(data);
  }
  await refresh();
};
