/* Session-bound durable commands. Never retry a write with a different id on network loss. */
(() => {
  'use strict';
  const names={series22:'Hörspiele',music22:'Musik',maintenance22:'Wartung',ai22:'KI'};
  const extra=['books','audiobooks','podcasts','deliveries','events','reviews','activity','overview'];
  let generation=0;
  const make=(p,t,txt='',cls='')=>{const el=document.createElement(t);el.className=cls;el.textContent=txt;p.append(el);return el;};
  const go=(p,page)=>{const a=make(p,'a',names[page]+' öffnen →');a.href='#'+page;};
  const error=(p,e)=>make(p,'p',e.message||'Modul nicht erreichbar.','notice error').setAttribute('role','alert');
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const callFor=module=>async(action,payload={})=>{
    if(!state.authenticated)throw new Error('Bitte neu anmelden.');
    const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
    try{await api('/api/modules',{id,module,action,payload});}
    catch(e){if(!e.network)throw e;}
    for(let i=0;i<180;i++){
      await sleep(i<4?250:1300);
      if(!state.authenticated)throw new Error('Sitzung beendet.');
      let data;
      try{data=await api('/api/modules/'+id);}catch(e){if(e.network)continue;throw e;}
      if(data.state==='done'&&data.result)return data.result;
      if(data.state==='error')throw new Error(data.result?.error||'Die Anfrage ist fehlgeschlagen.');
      if(!['queued','running'].includes(data.state))break;
    }
    throw new Error('Ergebnis noch offen. Auftrag '+id.slice(0,10)+' im Protokoll prüfen.');
  };
  function assistant(parent,page){
    const tasks={books:'books.match',audiobooks:'audiobooks.match',podcasts:'podcasts.match',deliveries:'podcasts.delivery',events:'admin.diagnose',reviews:'admin.review'};
    const task=tasks[page];if(!task)return;
    const d=make(parent,'details','','panel');
    make(d,'summary','KI-Vorschlag anfordern');
    const field=make(d,'textarea');
    field.placeholder='Titel oder konkrete Frage ohne Zugangsdaten';
    field.setAttribute('aria-label','Aufgabe für die KI');
    field.maxLength=1000;
    const button=make(d,'button','Datenvorschau','secondary');
    const out=make(d,'div');
    button.onclick=async()=>{
      const call=callFor('ai22'), data={task,data:{title:pages[page][0],context:field.value}};
      out.replaceChildren();
      try{
        const projection=await call('preview',data);
        data.preview_id=projection.preview_id;
        make(out,'pre',JSON.stringify({system:projection.system,data:projection.data},null,2));
        if(data.data.context.trim()&&!projection.data?.context){
          make(out,'p','Deine Eingabe fehlt in der Vorschau. Bitte in den KI-Aufgaben die Datenart Diagnose freigeben.','notice');
          return;
        }
        const start=make(out,'button','Mit freigegebenem Profil prüfen','primary');
        start.onclick=async()=>{
          start.disabled=true;
          try{const r=await call('run',data);make(out,'p',r.reason||'Kein Vorschlag.');}catch(e){error(out,e);}
        };
      }catch(e){error(out,e);}
    };
  }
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
  async function overview(root,page){
    const data=await api('/api/modules');
    if(page==='overview'){
      const box=make(root,'div','','panel');
      make(box,'h2','Nächste Wartung');
      const list=Object.entries(data.timeline.decisions||{});
      if(!list.length)make(box,'p','Noch keine aktiven Aufgaben. Vorhandene Serverzeitpläne laufen unabhängig weiter.','muted');
      for(const [name,why] of list.slice(0,4))make(box,'p',name+' · '+why);
      go(box,'maintenance22');
      return;
    }
    const box=make(root,'details','','panel');
    make(box,'summary',page==='events'?'Modulprotokoll und Benachrichtigungen':page==='reviews'?'Freigaben der neuen Bereiche':'Zugriffe und Aufträge nach Bereich');
    const filter=make(box,'select');
    filter.setAttribute('aria-label','Bereich filtern');
    for(const [key,name] of Object.entries(names))make(filter,'option',name).value=key;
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
    window.BAmcpCount=0;
    for(const page of [...Object.keys(names),...extra])$(Object.hasOwn(names,page)?'page-'+page:'extra-'+page)?.replaceChildren();
  };
  window.BAopen=async page=>{
    const mod=Object.hasOwn(names,page);
    const el=$(mod?'page-'+page:'extra-'+page);
    const id=++generation;
    if(!el)return;
    el.replaceChildren();
    const host=make(el,'div');
    if(!mod)el.hidden=false;
    try{
      if(mod){
        const wait=make(host,'p','Lade '+names[page]+' …','help');
        const mount=make(host,'div');
        await window['BA'+page](mount,callFor(page));
        wait.remove();
      }else{
        const requests=['overview','reviews'].includes(page)?mcpQueue(host,page,id):null;
        assistant(host,page);
        if(['overview','events','reviews','activity'].includes(page))await Promise.all([requests,overview(host,page)]);
      }
    }catch(e){if(id===generation)error(host,e);}
  };
})();
