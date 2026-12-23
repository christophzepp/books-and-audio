/* GUI only. Provider credentials and MCP tokens are never put in local storage. */
window.BAai22 = async function (root, call) {
  'use strict';
  let state, tab = 'tasks', area = 'music', selected = '', editing = '', serial = 0;
  const e = (p, tag, text='', cls='') => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (cls) node.className = cls;
    p.append(node);
    return node;
  };
  const panel = (p, label) => {const a=e(p,'section','','panel'); e(a,'h3',label); return a;};
  const actions = p => e(p,'div','','card-actions');
  const grid = p => e(p,'div','','schedule-fields');
  const help = (p,msg) => e(p,'p',msg,'help');
  const date = ts => new Date(ts*1000).toLocaleString('de-DE');
  function button(parent, label, fn, primary=false) {
    const b=e(parent,'button',label,primary?'primary':'secondary');
    b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      const before=b.textContent;
      b.textContent='Bitte warten …';
      try {await fn();}
      catch(err) {e(parent,'p',err.message||'Aktion fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally {b.disabled=false; b.textContent=before;}
    };
    return b;
  }
  function field(p, label, value='', type='text') {
    const l=e(p,'label',label+' ');
    const f=e(l,type==='textarea'?'textarea':'input');
    if(type==='textarea') {f.rows=5; f.cols=48;}
    else f.type=type;
    if(type==='checkbox') {f.checked=!!value; l.prepend(f);}
    else f.value=String(value??'');
    if(type==='password') f.autocomplete='new-password';
    if(type==='number') f.step='any';
    return f;
  }
  function select(p, label, entries, value) {
    const f=e(e(p,'label',label+' '),'select');
    for(const [id,title] of Object.entries(entries)) e(f,'option',title).value=id;
    f.value=value;
    return f;
  }
  function table(p, cols, rows) {
    const t=e(e(p,'div','','table-scroll'),'table');
    const head=e(e(t,'thead'),'tr');
    cols.forEach(c=>e(head,'th',c));
    const body=e(t,'tbody');
    for(const row of rows) {
      const tr=e(body,'tr');
      for(const value of row) {
        const td=e(tr,'td');
        if(typeof value==='function') value(td);
        else td.textContent=String(value??'–');
      }
    }
    if(!rows.length) help(p,'Noch keine Einträge.');
  }
  const fields={metadata:'Titel, Metadaten und Laufzeit', diagnosis:'Diagnose, Hinweise und Status', service:'Dienste, Versionen und Zeitplan'};
  const modes={hint:'Hinweis',review:'Freigabe',auto:'Begrenzte Automatik'};
  const selections={inherit:'Bereich übernehmen',own:'Eigene Auswahl',off:'KI aus'};
  const title={
    'music.match':'Ausgabe und Tracks','music.metadata':'Tags und Titelliste','music.gaps':'Kataloglücken',
    'music.recommend':'Empfehlungen','music.playlist':'Playlist-Text','music.cleanup':'Aufräumvorschläge',
    'series.match':'Zuordnung und Alias','series.chapters':'Kapitelgruppen','books.match':'Ausgaben und Autoren',
    'audiobooks.match':'Kapitel und Fortschritt','podcasts.match':'Identität und Länge','podcasts.delivery':'Zustellung',
    'maintenance.summary':'Nachtlauf und Berichte','maintenance.schedule':'Zeitfenster',
    'admin.diagnose':'Fehler und Verbindungen','admin.review':'Freigaben'
  };
  function checks(p, items, values=[]) {
    const g=grid(p);
    const all=Object.entries(items).map(([k,label])=>[k,field(g,label,values.includes(k),'checkbox')]);
    return ()=>all.filter(([,v])=>v.checked).map(([k])=>k);
  }
  function models(p, profile, value) {
    const input=field(p,'Modell oder Deployment-ID',value);
    const list=e(p,'datalist');
    list.id='models22-'+(++serial);
    input.setAttribute('list',list.id);
    input.update=(prof)=>{
      list.replaceChildren();
      for(const model of prof?.models||[]) e(list,'option').value=model;
    };
    input.update(profile);
    return input;
  }
  const providerName=id=>state.profiles[id]?.name||'Entfernt';
  const display=t=>t?providerName(t.profile)+' · '+t.model:'Nicht zugewiesen';
  const granted=(grants,t)=>!!t && grants.some(g=>g.profile===t.profile && g.model===t.model &&
    g.revision===state.profiles[t.profile]?.revision);
  function target(p, label, t, grants=null, locked=false) {
    const row=grid(p);
    const profiles={'':'Keine Auswahl'};
    for(const [id,v] of Object.entries(state.profiles)) profiles[id]=v.name+' · '+v.provider;
    const profile=select(row,label,profiles,t?.profile||'');
    const input=models(row,state.profiles[t?.profile],t?.model||'');
    const get=()=>profile.value?{profile:profile.value,model:input.value.trim()}:null;
    const info=help(row,'');
    const allow=grants?field(row,'Daten für dieses Ziel freigeben',granted(grants,t),'checkbox'):null;
    function describe(){
      const prof=state.profiles[profile.value], m=input.value.trim();
      info.textContent=prof?(prof.local?'Lokal':'Extern')+' · '+prof.url+
        (prof.tested[m]?.json?' · JSON geprüft':' · Testaufgabe erforderlich'):'';
      if(allow) allow.disabled=!prof||!m;
    }
    describe();
    profile.disabled=input.disabled=locked;
    profile.onchange=()=>{
      if(allow) allow.checked=false;
      input.update(state.profiles[profile.value]); input.value=''; describe();
    };
    input.oninput=()=>{if(allow) allow.checked=false; describe();};
    return {get,allow,ref:()=>allow?.checked&&get()?{...get(),revision:state.profiles[profile.value].revision}:null};
  }
  function profiles() {
    const p=panel(root,'KI-Anbieter');
    table(p,['Verbindung','Protokoll','Ziel','Schlüssel','Modelle',''],
      Object.values(state.profiles).map(v=>[v.name,v.provider,(v.local?'Lokal · ':'Extern · ')+v.url,
        v.has_key?'Gespeichert':'Ohne',v.models.length,td=>button(td,'Bearbeiten',()=>{editing=v.id; draw();})]));
    button(actions(p),'Neue Verbindung',()=>{editing=''; draw();});
    const v=state.profiles[editing]||{}, preset=v.provider||'Ollama';
    const box=panel(root,v.id?v.name:'Neue Verbindung');
    const row=grid(box);
    const provider=select(row,'Anbieter',Object.fromEntries(Object.keys(state.presets).map(n=>[n,n])),preset);
    const name=field(row,'Anzeigename',v.name||preset);
    const url=field(row,'Basis-URL',v.url||state.presets[preset][1]);
    const local=field(row,'Nur lokales Netz',v.local??state.presets[preset][2],'checkbox');
    const key=field(row,'API-Schlüssel oder Bearer-Token','','password');
    const clear=field(row,'Gespeicherten Schlüssel entfernen',false,'checkbox');
    clear.disabled=!v.has_key;
    provider.onchange=()=>{
      const preset=state.presets[provider.value];
      url.value=preset[1]; local.checked=preset[2]; name.value=provider.value; key.value='';
    };
    help(box,'Bei unverändertem Ziel das Schlüsselfeld leer lassen, um den bisherigen Zugang zu behalten. Für Azure, Vertex und Bedrock Platzhalter in der URL ersetzen. Vertex verwendet ein Zugriffstoken. Private Anbieter nur in einem vertrauenswürdigen Netz betreiben.');
    const limits=grid(box);
    const wait=field(limits,'Zeitlimit je Versuch (s)',v.timeout??30,'number');
    const context=field(limits,'Kontext (Tokens)',v.context??8192,'number');
    const rate=field(limits,'Höchstpreis pro Million Tokens',v.rate??0,'number');
    const daily=field(limits,'Tageslimit ab 0 Uhr UTC',v.daily??0,'number');
    help(box,'Gleiche Währung für beide Felder verwenden. Bei 0 gilt kein Kostenlimit. Der Höchstpreis gilt für Eingabe und Ausgabe. Bei fehlenden Verbrauchsdaten wird die reservierte Obergrenze angerechnet.');
    const kinds=checks(box,fields,v.fields||['metadata']);
    const bar=actions(box);
    button(bar,'Verbindung speichern',async()=>{
      const result=await call('profile',{id:v.id,provider:provider.value,name:name.value,url:url.value,
        key:key.value,clear:clear.checked,local:local.checked,timeout:+wait.value,context:+context.value,
        daily:+daily.value,rate:+rate.value,fields:kinds()});
      key.value=''; editing=result.id; await reload();
    },true);
    if(!v.id) return;
    button(bar,'Entfernen',async()=>{
      if(!confirm('Verbindung entfernen und abhängige Aufgaben deaktivieren?')) return;
      await call('remove',{id:v.id}); editing=''; await reload();
    });
    const check=panel(root,'Verbindung und Modell prüfen');
    help(check,'Die Prüfungen verwenden den gespeicherten Zugang. Tests verwenden fiktive Daten und können Kosten verursachen. Die Bildprüfung sendet eine blaue Testfläche. Ein Werkzeugaufruf wird geprüft, ohne ihn auszuführen.');
    const tools=actions(check), connection=help(check,''), count=help(check,'');
    const probe=grid(check);
    const model=models(probe,v,v.models[0]||'');
    const feature=select(probe,'Test',{json:'Text und JSON',stream:'JSON mit Streaming',image:'Testbild',
      tools:'Werkzeugaufruf ohne Ausführung',embedding:'Embedding'},'json');
    const results=e(check,'div');
    button(tools,'Verbindung prüfen',async()=>{
      const r=await call('connect',{id:v.id}); connection.textContent='Modellkatalog erreichbar · '+r.count+' Einträge';
    });
    button(tools,'Modelle laden',async()=>{
      const r=await call('models',{id:v.id}); count.textContent=r.count+' Modelle geladen.';
      v.models=r.models; model.update(v); if(!model.value) model.value=r.models[0]||'';
    });
    button(tools,'Testaufgabe',async()=>{
      const r=await call('probe',{id:v.id,model:model.value,stream:feature.value==='stream',capability:feature.value==='stream'?'json':feature.value});
      help(results,model.value+' · '+(r.ok?'Prüfung bestanden · ':'')+r.reason);
      if(r.ok) {state=await call('state'); caps();}
    });
    if(v.protocol==='ollama'&&v.local) button(tools,'Qwen3 und Phi-4 Mini vergleichen',async()=>{
      const ids=['qwen3:8b','phi4-mini:latest'];
      if(ids.some(id=>!v.models.includes(id))) throw new Error('Zuerst Modelle laden. Beide Testmodelle müssen lokal installiert sein.');
      results.replaceChildren();
      for(const id of ids){
        const started=Date.now();
        const r=await call('probe',{id:v.id,model:id});
        const verdict=r.ok?(r.candidate_id==='a'?'Richtig zugeordnet':'Zuordnung unklar'):'Fehler';
        help(results,id+' · '+verdict+' · '+(Date.now()-started)+' ms · '+(r.tokens||0)+' Tokens · '+r.reason);
      }
      state=await call('state'); caps();
    });
    const capabilities=e(check,'div');
    function caps(){
      capabilities.replaceChildren();
      table(capabilities,['Geprüft','Modell','Text','JSON','Streaming','Bild','Werkzeuge','Embedding'],Object.entries(state.profiles[v.id].tested)
        .map(([k,c])=>[date(c.at),k,c.text?'Ja':'Aus',c.json?'Ja':'Aus',c.stream?'Ja':'Aus',c.image?'Ja':'Aus',c.tools?'Ja':'Aus',c.embedding?'Ja':'Aus']));
      help(capabilities,'Ungeprüfte Funktionen bleiben aus. Die Diagnose verwendet unabhängig von den Modelltests ausschließlich freigegebene Werkzeuge.');
    }
    caps();
  }

  function tasks(){
    const p=panel(root,'Aufgaben und Modelle');
    const row=grid(p), selectArea=select(row,'Bereich',state.areas,area);
    selectArea.onchange=()=>{area=selectArea.value; selected=''; draw();};
    const names=Object.keys(state.tasks).filter(t=>t.startsWith(area+'.'));
    const affected=names.filter(t=>state.tasks[t].selection==='inherit');
    const def=target(p,'Bereichsprofil',state.defaults[area]);
    help(p,'Eine Änderung setzt die Datenfreigaben folgender Aufgaben zurück: '+(affected.map(t=>title[t]).join(', ')||'keine')+'.');
    button(actions(p),'Bereichsprofil speichern',async()=>{
      await call('area',{area,target:def.get()}); await reload();
    });
    table(p,['Aufgabe','Auswahl','Verbindung und Modell','Datenfreigabe','Modus',''],names.map(k=>{
      const o=state.tasks[k];
      return [title[k],selections[o.selection], display(o.effective),granted(o.grants,o.effective)?'Ja':'Aus',
        modes[o.mode], td=>button(td,'Einstellen',()=>{selected=k; draw();})];
    }));
    if(!selected) return;
    const task=selected, o=state.tasks[task];
    const box=panel(root,title[task]);
    const settings=grid(box);
    const source=select(settings,'Vererbung',selections,o.selection);
    const mode=select(settings,'Entscheidung',modes,o.mode);
    help(box,'Die KI kann nur vorhandene Kandidaten vorschlagen. Ausnahmen bleiben prüfpflichtig. Konten, Hörstände und Dateien werden durch den KI-Test nie geändert.');
    const chooser=e(box,'div');
    let primary;
    function route(){
      chooser.replaceChildren();
      const inherited=source.value==='inherit';
      primary=source.value==='off'?null:target(chooser,'Bevorzugtes Ziel',inherited?state.defaults[area]:o.target,o.grants,inherited);
    }
    route(); source.onchange=route;
    e(box,'h4','Ersatzreihenfolge');
    const backups=e(box,'div'), chain=[];
    function add(item){
      const group=e(backups,'div');
      const control=target(group,'Ersatz',item,o.grants);
      chain.push(control);
      button(group,'Ersatz entfernen',()=>{chain.splice(chain.indexOf(control),1);group.remove();});
    }
    o.fallback.forEach(add);
    button(box,'Ersatz anhängen',()=>{if(chain.length<8) add(null);});
    const second=target(box,'Unabhängige zweite Meinung',o.second,o.grants);
    e(box,'h4','Erlaubte Daten für die markierten Ziele');
    const kinds=checks(box,fields,o.fields);
    help(box,'Bei einem Ausfall werden nur freigegebene und getestete Ziele versucht. Eine fehlende oder abweichende Zweitmeinung führt zur manuellen Prüfung.');
    const instruction=field(box,'Anweisung · Version '+o.revision,o.instruction,'textarea');
    const controls=grid(box);
    const params={};
    for(const [k,v] of Object.entries({temperature:'Temperatur',tokens:'Ausgabetokens',batch:'Max. Einträge',
      wait:'Wartezeit gesamt (s)',rounds:'Max. Werkzeugabfragen'})) params[k]=field(controls,v,o[k],'number');
    const stream=field(controls,'Streaming verwenden',o.stream,'checkbox');
    const choices=Object.fromEntries(state.mcp.allowed.map(k=>[k,state.mcp.catalog[k]?.label||k]));
    if(Object.keys(choices).length) e(box,'h4','Zusätzliche interne Diagnosen');
    const toolList=checks(box,choices,o.tools);
    const bar=actions(box);
    button(bar,'Aufgabe speichern',async()=>{
      const grants=[primary,...chain,second].filter(Boolean).map(r=>r.ref()).filter(Boolean);
      const data={task,selection:source.value,mode:mode.value,revision:o.revision,target:primary?.get(),
        fallback:chain.map(r=>r.get()),second:second.get(),grants,fields:kinds(),instruction:instruction.value,
        tools:toolList(),stream:stream.checked};
      for(const [key,f] of Object.entries(params)) data[key]=+f.value;
      if(grants.some(g=>!state.profiles[g.profile].local) &&
          !confirm('Die ausgewählten Datenarten für folgende externe Ziele freigeben?\n'+grants.filter(g=>!state.profiles[g.profile].local)
            .map(g=>display(g)+' · '+state.profiles[g.profile].url).join('\n')+'\n'+kinds().map(k=>fields[k]).join(', '))) return;
      await call('task',data); await reload();
    },true);
    const history=e(box,'div');
    button(bar,'Versionen anzeigen',async()=>{
      const r=await call('history',{task});
      history.replaceChildren();
      table(history,['Version','Datum','Anweisung',''],r.entries.map(h=>[h.revision,date(h.at),h.instruction,
        td=>button(td,'In Entwurf übernehmen',()=>{instruction.value=h.instruction;})]));
    });
    const test=panel(root,'Vorschau der gespeicherten Aufgabe');
    help(test,'Für den Test werden nur die Daten aus der Vorschau verwendet. Die Aufgabe bleibt ohne Wirkung auf die Medienbibliothek.');
    const bar2=actions(test), output=e(test,'div');
    let payload, preview_id;
    async function preview(sample){
      output.replaceChildren(); run.disabled=true;
      const r=await call('preview',{task,data:sample?state.sample:undefined});
      if(r.empty) {help(output,'Für diese Aufgabe liegen keine aktuellen Daten vor.');return;}
      help(output,r.system); e(output,'pre',JSON.stringify(r.data,null,2));
      payload=sample?state.sample:undefined; preview_id=r.preview_id;
      run.disabled=false;
    }
    button(bar2,'Beispiel anzeigen',()=>preview(true));
    button(bar2,'Aktuelle Daten anzeigen',()=>preview(false));
    const run=button(bar2,'Mit diesen Daten testen',async()=>{
      const r=await call('run',{task,data:payload,preview_id});
      help(output,(r.provider?r.provider+' · '+r.model+' · ':'')+r.reason);
      if(r.warning) help(output,r.warning);
      if(r.second) help(output,'Zweite Meinung · '+r.second.reason);
    });
    run.disabled=true;
  }

  function mcp(){
    const m=state.mcp;
    const box=panel(root,'MCP-Werkzeuge');
    const choices=grid(box);
    const internal=field(choices,'Interne Werkzeuge aktiv',m.internal,'checkbox');
    const external=field(choices,'Externen MCP-Dienst aktivieren',m.external,'checkbox');
    help(box,'Intern sind nur ausgewählte Lesezugriffe verfügbar. Extern benötigt jeder Assistent ein eigenes Zugriffstoken. Port '+m.port+' und /mcp nur hinter TLS im geschützten Netz veröffentlichen. Entfernen des letzten Kontos schaltet den externen Dienst ab.');
    help(box,m.listening?'MCP-Dienst läuft.':'MCP-Dienst lauscht nicht.');
    const labels=Object.fromEntries(Object.entries(m.catalog).map(([k,v])=>[k,v.label]));
    e(box,'h4','Intern erlaubte Diagnosen');
    const readable=Object.fromEntries(Object.entries(labels).filter(([k])=>m.catalog[k].readonly));
    const internalTools=checks(box,readable,m.allowed);
    const save=async(action,options)=>{
      const r=await call('mcp.'+action,{...options,revision:m.revision}); await reload(); return r;
    };
    button(actions(box),'Werkzeuge speichern',()=>save('configure',{internal:internal.checked,external:external.checked,allowed:internalTools()}),true);
    if(m.internal&&m.allowed.length){
      const choice=select(box,'Diagnose',Object.fromEntries(m.allowed.map(k=>[k,labels[k]||k])),m.allowed[0]);
      const result=e(box,'pre');
      button(box,'Diagnose testen',async()=>{result.textContent=JSON.stringify((await call('mcp.test',{tool:choice.value})).result,null,2);});
    }
    const accounts=panel(root,'Externe Zugänge');
    table(accounts,['Konto','Freigegebene Werkzeuge',''],m.accounts.map(a=>[a.name,a.allowed.join(', '),
      td=>button(td,'Zugriff widerrufen',()=>save('remove',{name:a.name}))]));
    const token=e(accounts,'div');token.id='ai22-token';
    const name=field(accounts,'Neuer Kontoname');
    const allowed=checks(accounts,labels);
    button(actions(accounts),'Zugang erstellen',async()=>{
      const r=await save('add',{name:name.value,allowed:allowed()});
      const box=root.querySelector('#ai22-token');
      if(!box) return;
      help(box,'Einmalige Anzeige. Token jetzt im Assistenten speichern.');
      const secret=field(box,'Bearer-Token',r.token,'password'); secret.readOnly=true;
      button(box,'Anzeigen',()=>{secret.type='text';secret.select();});
      button(box,'Schließen',()=>box.replaceChildren());
    });
    const proposals=panel(root,'Vorschläge prüfen');
    help(proposals,'Vorschläge sind Hinweise. Änderungen im zuständigen Dienst prüfen und freigeben. Hier wird nur die Prüfung vermerkt.');
    table(proposals,['Datum','Konto','Werkzeug','ID','Begründung',''],m.requests.map(r=>
      [date(r.at),r.actor,r.tool,r.target,r.reason,td=>{
        button(td,'Als geprüft markieren',()=>save('review',{id:r.id}));
        button(td,'Verwerfen',()=>save('review',{id:r.id,decision:'declined'}));
      }]));
    table(panel(root,'Werkzeugprotokoll'),['Datum','Konto','Werkzeug','Ergebnis'],m.events.map(r=>[date(r.at),r.actor,r.tool,r.status]));
  }

  function reviews(){
    const box=panel(root,'Vorschläge prüfen');
    help(box,'Freigaben bestätigen die Einschätzung. Änderungen an Medien oder Hörständen bleiben im zuständigen Bereich. Die Automatik vermerkt ausschließlich eindeutige Titel mit übereinstimmenden Zusatzmerkmalen.');
    const labels={accepted:'Bestätigt',declined:'Verworfen',verified:'Zuordnung geprüft',pending:'Offen'};
    for(const r of state.reviews){
      const row=e(box,'article','','record');
      e(row,'h4',title[r.task]+' · '+(r.title||'Ohne Titel'));
      help(row,date(r.at)+' · '+r.provider+' · '+r.model+' · '+labels[r.state]+(r.stale?' · Veraltet':''));
      if(r.candidate) e(row,'strong',r.candidate+' · '+Math.round(r.confidence*100)+' %');
      e(row,'p',r.reason);
      if(r.second) help(row,'Zweite Meinung · '+r.second);
      if(r.warning) e(row,'p',r.warning,'notice');
      if(r.state==='pending'){
        const bar=actions(row);
        const decide=async decision=>{await call('decide',{id:r.id,decision}); await reload();};
        if(!r.stale) button(bar,'Einschätzung bestätigen',()=>decide('accepted'),true);
        button(bar,'Verwerfen',()=>decide('declined'));
      }
    }
    if(!state.reviews.length) help(box,'Keine Vorschläge vorhanden.');
    if(state.pending>100) help(box,'Zuerst werden die neuesten 100 offenen Vorschläge angezeigt.');
  }

  function history(){
    table(panel(root,'Letzte sieben Tage'),['Aufgabe','Verbindung','Modell','Versuche','Fehler','Tokens','Kosten'],
      state.totals.map(a=>[title[a.task]||a.task,providerName(a.profile),a.model,a.attempts,a.failures,a.tokens,a.cost.toFixed(5)]));
    table(panel(root,'Letzte 100 Versuche'),['Zeit','Aufgabe','Verbindung','Modell','Grund','Ergebnis','ms','Tokens','Kosten'],
      state.attempts.map(a=>[date(a.at),title[a.task]||a.task,providerName(a.profile),a.model,
        a.route.startsWith('fallback:')?'Ersatz · '+(state.errors[a.route.slice(9)]||a.route.slice(9)):a.route,
        state.errors[a.status]||a.status,a.latency,a.tokens,a.cost.toFixed(5)]));
  }
  function draw(){
    root.replaceChildren();
    if(root.isConnected!==false&&!root.closest?.('[hidden]'))window.BAsetMcpCount?.(state.mcp.requests.length);
    const nav=actions(root);
    for(const [id,label] of Object.entries({tasks:'Aufgaben',profiles:'KI-Anbieter',reviews:'Vorschläge · '+state.pending,mcp:'Werkzeuge · '+state.mcp.requests.length,history:'Verbrauch und Fehler'}))
      button(nav,label,()=>{tab=id;draw();},id===tab);
    button(nav,'Neu laden',reload);
    ({tasks,profiles,reviews,mcp,history})[tab]();
  }
  async function reload(){state=await call('state');draw();}
  state=await call('state');
  if(!Object.keys(state.profiles).length) tab='profiles';
  draw();
};
