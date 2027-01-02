/* Session-bound durable commands. Never retry a write with a different id on network loss. */
(() => {
  'use strict';
  const names={problems68:'Probleme und Reparaturen',attention49:'Handlungsbedarf',series22:'Hörspiele & Kataloge',music22:'Musik',maintenance22:'Wartung',ai22:'KI'};
  const extra=['books','audiobooks','podcasts','deliveries','events','reviews','activity','overview'];
  let generation=0;
  const make=(p,t,txt='',cls='')=>{const el=document.createElement(t);el.className=cls;el.textContent=txt;p.append(el);return el;};
  const go=(p,page)=>{const a=make(p,'a',names[page]+' öffnen →');a.href='#'+page;};
  const error=(p,e)=>make(p,'p',e.message||'Modul nicht erreichbar.','notice error').setAttribute('role','alert');
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const callFor=module=>async(action,payload={},progress)=>{
    if(!state.authenticated)throw new Error('Bitte neu anmelden.');
    const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
    try{await api('/api/modules',{id,module,action,payload});}
    catch(e){if(!e.network)throw e;}
    for(let i=0;i<180;i++){
      await sleep(i<4?250:1300);
      if(!state.authenticated)throw new Error('Sitzung beendet.');
      let data;
      try{data=await api('/api/modules/'+id);}catch(e){if(e.network)continue;throw e;}
      if(data.state==='running'&&typeof progress==='function'&&typeof data.draft==='string')progress(data.draft);
      if(data.state==='done'&&data.result)return data.result;
      if(data.state==='error')throw new Error(data.result?.error||'Die Anfrage ist fehlgeschlagen.');
      if(!['queued','running'].includes(data.state))break;
    }
    throw new Error('Ergebnis noch offen. Auftrag '+id.slice(0,10)+' im Protokoll prüfen.');
  };
  const pending=(globalThis.location?.hash||'').match(/^#decision25=([a-zA-Z0-9_-]{80,210})$/);
  if(pending){
    sessionStorage.setItem('pendingImport',pending[1]);
    history.replaceState(null,'','#music22');
  }
  window.BADecision25=async()=>{
    const token=globalThis.sessionStorage?.getItem('pendingImport');
    if(!token||!state.authenticated)return;
    sessionStorage.removeItem('pendingImport');
    const d=make(document.body,'dialog','','panel');
    const close=make(d,'button','Schließen','secondary');
    close.onclick=()=>d.close();
    d.onclose=()=>d.remove();
    d.showModal();
    const h=make(d,'h2','Vorschlag wird geprüft …'), send=more=>callFor('music22')('notification25',{...more,token});
    try {
      const current=await send({});
      if(!d.open)return;
      const accept=current.decision==='accept';
      h.textContent=accept?'Import bestätigen':'Vorschlag ablehnen';
      make(d,'p',current.service+' · '+current.title);
      make(d,'p',current.candidate);
      for(const row of current.preview?.files||[])make(d,'p',row.file+' → '+row.targets.join(', '));
      const button=make(d,'button',accept?'Geprüften Import freigeben':'Nur den Vorschlag ablehnen','primary');
      button.onclick=async()=>{
        button.disabled=true;
        try{const result=await send({confirm:true,key:current.preview?.key});button.remove();make(d,'p',result.outcome);}
        catch(e){error(d,e);}
      };
    }catch(e){h.textContent='Keine Änderung';error(d,e);}
  };
  window.BAsetMcpCount=n=>{
    if(!state.authenticated)return;
    window.BAmcpCount=n;
    const count=blockedBooks().length+podcastIssues().length+n;
    for(const key of ['review-count','metric-blocked']){
      const el=$(key);
      if(el)el.textContent=String(count);
    }
    if($('review-count'))$('review-count').hidden=!count;
  };
  async function mcpQueue(root,page,id){
    const panel=make(root,'section','','panel');
    panel.hidden=true;
    const call=callFor('ai22');
    const active=()=>generation===id&&state.authenticated;
    let revision=0;
    async function refresh(){
      const current=++revision;
      try{
        const {requests}=await call('list');
        if(!active()||current!==revision)return;
        panel.replaceChildren();
        window.BAsetMcpCount(requests.length);
        panel.hidden=!requests.length;
        if(!requests.length)return;
        make(panel,'h2','Offene MCP-Anfragen · '+requests.length);
        if(page==='overview'){
          make(panel,'a','Anfragen prüfen →').href='#reviews';
          return;
        }
        make(panel,'p','Hier dokumentierst du die Prüfung. Änderungen führst du bei Bedarf im zuständigen Dienst aus.','help');
        for(const r of requests){
          const row=make(panel,'article','','record');
          make(row,'h3',r.tool+' · ID '+r.target);
          make(row,'p',formatDate(r.at)+' · '+r.actor,'help');
          make(row,'p',r.reason);
          const controls=make(row,'div','','actions');
          for(const [decision,label] of [['reviewed','Als geprüft markieren'],['declined','Verwerfen']]){
            const button=make(controls,'button',label,'secondary');
            button.type='button';
            button.onclick=async()=>{
              if(!active()||button.disabled)return;
              for(const child of controls.children)child.disabled=true;
              try{
                await call('mcp.review',{id:r.id,decision});
                if(active())await refresh();
              }catch(e){
                if(active()){
                  error(row,e);
                  for(const child of controls.children)child.disabled=false;
                }
              }
            };
          }
        }
      }catch(e){
        if(active()&&current===revision){
          panel.hidden=false;
          panel.replaceChildren();
          make(panel,'h2','MCP-Anfragen');
          error(panel,e);
        }
      }
    }
    await refresh();
  }
  async function overview(root,page,id){
    const data=await api('/api/modules');
    if(id!==generation||!state.authenticated)return;
    if(page==='overview')state.overview70=data.overview70;
    if(page==='overview'){
      const box=make(root,'div','','panel');
      const view=data.overview70;
      make(box,'h2',view?.host?'Wartung auf dem Server':'Nächste Wartung');
      const list=Object.entries(view?.decisions||data.timeline?.decisions||{});
      if(view){
        const c=view.counts;
        make(box,'p',view.current?'Stand · '+formatDate(view.at):'Kein aktueller Zeitplanbeleg. Letzten Stand prüfen.',view.current?'help':'notice error');
        make(box,'p',c.maintenance_open+' offene Wartungsaufgaben · '+c.unverified+' unbestätigt · '+'Prognosehinweise · '+c.forecasts);
        make(box,'p','Wartende Schritte · '+(view.current&&Number.isInteger(view.waiting)?view.waiting:'unbekannt'));
        const jobs=view.current&&view.host_jobs;
        if(jobs)make(box,'p','Serveraufträge · '+jobs.pending+' vorgemerkt · '+jobs.running+' laufend · '+jobs.planned+' eingeplant · '+jobs.confirmed+' bestätigt','help');
      }else if(!list.length)make(box,'p','Noch keine aktiven Aufgaben. Vorhandene Serverzeitpläne laufen unabhängig weiter.','muted');
      for(const [name,why] of list.slice(0,4))make(box,'p',name+' · '+why);
      go(box,'maintenance22');
      const attention=make(root,'div','','panel');
      if(view){
        make(attention,'h2','Offene Befunde · '+view.counts.problems_open);
        if(view.counts.delivery_open)make(attention,'p','Berichtskanäle mit Zustellproblemen · '+view.counts.delivery_open);
        go(attention,'problems68');
      }
      go(attention,'attention49');
      return;
    }
    const box=make(root,'details','','panel');
    make(box,'summary',page==='events'?'Modulprotokoll und Benachrichtigungen':page==='reviews'?'Freigaben der neuen Bereiche':'Zugriffe und Aufträge nach Bereich');
    const filter=make(box,'select');
    filter.setAttribute('aria-label','Bereich filtern');
    for(const [key,name] of Object.entries(names))if(!['attention49','problems68'].includes(key))make(filter,'option',name).value=key;
    const target=make(box,'div');
    filter.onchange=async()=>{
      const peer=filter.value;
      target.replaceChildren();
      go(target,peer);
      if(page==='reviews'){
        try{
          if(['music22','series22'].includes(peer)){
            const s=await callFor(peer)('status');
            const rows=s.entries||s.jobs.filter(j=>['review','quarantine','ready','uncertain'].includes(j.status));
            make(target,'p','Status · '+Object.entries(s.counts).map(([k,v])=>k+' '+v).join(' · '));
            for(const row of rows)make(target,'p',row.title+' · '+(row.reason||row.state||row.status));
          }else make(target,'p',peer==='ai22'?'KI-Vorschläge im KI-Bereich prüfen. Offene MCP-Anfragen stehen direkt unter Freigaben.':'Vorlagen und Hostbestätigung im Wartungsbereich prüfen.');
        }catch(e){error(target,e);}
        return;
      }
      const rows=data.events.filter(r=>r.peer===peer);
      if(page==='activity')make(target,'p','Aufträge zeigen Ausführungen. Die darunter stehende Messung zählt tatsächliche Dateizugriffe.','help');
      for(const row of rows)make(target,'p',formatDate(row.created)+' · '+row.job.slice(0,10)+' · '+row.action+' · '+row.state);
      if(!rows.length)make(target,'p','Keine Einträge in der jüngsten Historie.','help');
      if(page==='events'){
        make(target,'h3','Benachrichtigungen');
        for(const n of [...data.errors,...data.notices])make(target,'p',formatDate(n.stamp)+' · '+(n.message||n.channel+' · '+n.state));
      }
    };
    box.ontoggle=()=>{if(box.open)filter.onchange();};
  }
  window.BAreset=()=>{
    generation++;
    $('page-ntfy35')?.replaceChildren();
    window.BAassist?.reset();
    window.BAmcpCount=0;
    delete state.overview70;
    delete window.BAdavFocus71;
    delete window.BAcase70;
    delete window.BAreports70;
    delete window.BAfocusMusic70;
    for(const page of [...Object.keys(names),...extra])$(Object.hasOwn(names,page)?'page-'+page:'extra-'+page)?.replaceChildren();
  };
  window.BAopen=async page=>{
    delete state.overview70;
    const focusTask=window.BAassist?.page(page,callFor('ai22'));
    // Drop unsaved access keys and private searches when leaving a library.
    for(const library of ['books','audiobooks']){
      if(page!==library)$('extra-'+library)?.replaceChildren();
    }
    if(page!=='ntfy35')$('page-ntfy35')?.replaceChildren();
    const mod=page==='ntfy35'||Object.hasOwn(names,page);
    const el=$(mod?'page-'+page:'extra-'+page);
    const id=++generation;
    if(!el)return;
    el.replaceChildren();
    const host=make(el,'div');
    if(!mod)el.hidden=false;
    try{
      if(mod){
        const wait=make(host,'p','Lade '+(page==='ntfy35'?'ntfy':names[page])+' …','help');
        const mount=make(host,'div');
        await window['BA'+page](mount,callFor(page==='attention49'?'music22':['ntfy35','problems68'].includes(page)?'maintenance22':page),focusTask);
        wait.remove();
      }else{
        if(page==='books'||page==='audiobooks')window.BAbookgui30?.(host,()=>generation===id&&state.authenticated);
        const requests=['overview','reviews'].includes(page)?mcpQueue(host,page,id):null;
        if(['overview','events','reviews','activity'].includes(page))await Promise.all([requests,overview(host,page,id)]);
      }
    }catch(e){if(id===generation)error(host,e);}
  };
})();
