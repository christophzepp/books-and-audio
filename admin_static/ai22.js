/* GUI only. Provider credentials and MCP tokens are never put in local storage. */
window.BAai22 = async function (root, call, focusTask) {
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
    'video.probe':'Videodatei prüfen','video.remux':'Container und Spuren','video.replace':'Ersatzdatei prüfen',
    'video.catalog':'Videokatalog und Bibliothek','video.subtitles':'Untertitel',
    'music.quality':'Audioqualität und Defekte','music.import':'Importsperren',
    'series.numbering':'Staffeln und Folgennummern','books.catalog':'Katalogabgleich und Wachstum',
    'maintenance.repair':'Probleme und Reparaturen','maintenance.server':'Serverdiagnose',
    'maintenance.snapraid':'SnapRAID und Schutzsperren','maintenance.kopia':'Kopia-Sicherungsnachweis',
    'maintenance.docker':'Containerereignisse','maintenance.ntfy':'ntfy-Zustellung',
    'maintenance.outcome':'Ergebnis einer Reparatur',
    'music.match':'Ausgabe und Tracks','music.metadata':'Tags und Titelliste','music.gaps':'Kataloglücken',
    'music.second':'Unabhängige Zweitmeinung','music.discard':'Doppelte Arbeitskopien aussondern',
    'music.importarr':'Importarr · Fehlgeschlagene Zuordnung',
    'music.recommend':'Empfehlungen','music.playlist':'Playlist-Text','music.cleanup':'Aufräumvorschläge',
    'series.match':'Zuordnung und Alias','series.chapters':'Kapitelgruppen','books.match':'Ausgaben und Autoren',
    'audiobooks.match':'Kapitel und Fortschritt','podcasts.match':'Identität und Länge','podcasts.delivery':'Zustellung',
    'maintenance.summary':'Nachtlauf und Berichte','maintenance.schedule':'Zeitfenster',
    'admin.diagnose':'Fehlermuster im Protokoll','admin.review':'Freigaben',
    'admin.overview':'Handlungsbedarf','admin.activity':'Medienzugriffe',
    'admin.connections':'Verbindungsstatus','admin.folders':'Ordnerprofile','admin.schedule':'Zeitpläne'
  };
  for(const name of ['Sonarr','Radarr','Lidarr','Readarr','Whisparr'])
    for(const base of ['music.match','music.second','music.cleanup'])
      title[base+'.'+name.toLowerCase()]=name+' · '+title[base];
  function checks(p, items, values=[]) {
    const g=grid(p);
    const all=Object.entries(items).map(([k,label])=>[k,field(g,label,values.includes(k),'checkbox')]);
    return ()=>all.filter(([,v])=>v.checked).map(([k])=>k);
  }
  function models(p, profile, value) {
    const input=field(p,'Modell oder Deployment-ID',value);
    // Presets from Powarr frontend/src/pages/Integrations/integration-cards/OllamaCard.tsx.
    const presets=['qwen2.5:3b','llama3.2:3b','llama3.2:1b','phi3.5','qwen2.5:7b','mistral'];
    const picker=select(p,'Kompakte Ollama-Modelle',{'':'Modellvorlage wählen'},'');
    picker.onchange=()=>{
      if(input.disabled||!picker.value)return;
      input.value=picker.value;
      input.dispatchEvent(new Event('input',{bubbles:true}));
      picker.value='';
    };
    const list=e(p,'datalist');
    list.id='models22-'+(++serial);
    input.setAttribute('list',list.id);
    input.update=(prof)=>{
      picker.parentNode.hidden=prof?.provider!=='Ollama';
      picker.replaceChildren();
      e(picker,'option','Modellvorlage wählen').value='';
      for(const model of presets)e(picker,'option',model+((prof?.models||[]).includes(model)?'':' · Installation prüfen')).value=model;
      list.replaceChildren();
      for(const model of prof?.models||[]) e(list,'option').value=model;
    };
    input.update(profile);
    return input;
  }
  const providerName=id=>state.profiles[id]?.name||'Entfernt';
  const display=t=>t?providerName(t.profile)+' · '+t.model:'Nicht zugewiesen';
  const roles={primary:'Bevorzugt',fallback:'Ersatz',second:'Zweitmeinung'};
  const sources={provider:'Anbieter',estimate:'Schätzung',reserved:'Reservierung',unknown:'Unbekannt',
    cache:'Cache',blocked:'Keine Anfrage',legacy:'Älterer Betrag ohne Preisbeleg'};
  const statusLabel=s=>({ok:'Erfolgreich',cache:'Cache',running:'Läuft',ready:'Konfiguriert',off:'Aus'})[s]||state.errors[s]||s;
  const money=n=>Number.isFinite(n)?n.toLocaleString('de-DE',{maximumSignificantDigits:6}):'Unbekannt';
  const cost=r=>r.basis==='unknown'?'Unbekannt':r.basis==='blocked'?'–':money(r.cost);
  const total=r=>r.unknown?(r.cost?money(r.cost)+' erfasst · ':'')+'Kosten unbekannt bei '+r.unknown+
    (r.unknown===1?' Anfrage':' Anfragen'):money(r.cost);
  const saving=r=>!r.cache?'–':r.saved_tokens.toLocaleString('de-DE')+' Tokens · '+
    (r.avoided_unknown===r.cache?'Betrag unbekannt':money(r.avoided)+(r.avoided_unknown?' · teilweise unbekannt':''));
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
    const draft=window.BAhub74?.take('ai',provider);
    if(draft&&!v.id&&Object.hasOwn(state.presets,draft.name)){
      provider.value=draft.name;provider.onchange();
      if(draft.url){url.value=draft.url;local.checked=['docker','lan'].includes(draft.network);}
    }
    help(box,'Bei unverändertem Ziel das Schlüsselfeld leer lassen, um den bisherigen Zugang zu behalten. Für Azure, Vertex und Bedrock Platzhalter in der URL ersetzen. Vertex verwendet ein Zugriffstoken. Private Anbieter nur in einem vertrauenswürdigen Netz betreiben.');
    const limits=grid(box);
    const wait=field(limits,'Zeitlimit je Versuch (s)',v.timeout??30,'number');
    const context=field(limits,'Kontext (Tokens)',v.context??8192,'number');
    const keep=field(limits,'Ollama im Speicher halten (Minuten, 0 zum Entladen)',v.keep_alive_minutes??2,'number');
    keep.min=0;keep.max=1440;
    const toggle=()=>keep.parentNode.hidden=provider.value!=='Ollama';
    provider.addEventListener('change',toggle);toggle();
    const rate=field(limits,'Höchstpreis pro Million Tokens',v.rate??0,'number');
    const daily=field(limits,'Tageslimit ab 0 Uhr UTC',v.daily??0,'number');
    help(box,'Gleiche Währung für beide Felder verwenden. Bei 0 gilt kein Kostenlimit. Der Höchstpreis gilt für Eingabe und Ausgabe. Bei fehlenden Verbrauchsdaten wird die reservierte Obergrenze angerechnet.');
    const kinds=checks(box,fields,v.fields||['metadata']);
    help(box,'Für Fallanalysen in den bisherigen Modulen die Datenart „Diagnose, Hinweise und Status“ auswählen. Danach musst du den Zugriff je Aufgabe freigeben.');
    const bar=actions(box);
    button(bar,'Verbindung speichern',async()=>{
      const result=await call('profile',{id:v.id,provider:provider.value,name:name.value,url:url.value,
        key:key.value,clear:clear.checked,local:local.checked,timeout:+wait.value,context:+context.value,
        daily:+daily.value,rate:+rate.value,fields:kinds(),keep_alive_minutes:+keep.value});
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

  function health(){
    const box=panel(root,'Funktionsprüfung je KI-Aufgabe');
    help(box,'Eine konfigurierte Verbindung hat die Modellprüfung bestanden. Die Spalten für Betrieb und Funktionstest zeigen getrennt, wann die Aufgabe tatsächlich lief. Der Test wird erst nach Vorschau und Bestätigung gestartet.');
    const filter=select(box,'Anzeigen',{all:'Alle Aufgaben',issue:'Offen oder unvollständig',error:'Letzter Aufruf fehlerhaft',untested:'Noch kein aktueller Test'},'all');
    const list=e(box,'div');
    function render(){
      list.replaceChildren();
      const recent=r=>r?statusLabel(r.status)+' · '+date(r.at):'Noch kein Aufruf';
      const rows=[];
      for(const [task,h] of Object.entries(state.health69)){
        const o=state.tasks[h.owner];
        const stale=h.check&&h.check.revision!==o.revision;
        if(filter.value==='issue'&&h.code==='ready'&&h.routes.every(t=>t.code==='ready'&&
           ((t.priced&&t.limited)||state.profiles[t.profile]?.local)))continue;
        if(filter.value==='error'&&(!h.live||['cache','ok','running'].includes(h.live.status)))continue;
        if(filter.value==='untested'&&!stale&&h.check?.status==='ok')continue;
        const notes=[...new Set(h.routes.flatMap(t=>t.code!=='ready'?[roles[t.role]+' · '+statusLabel(t.code)]:
          state.profiles[t.profile]?.local?[]:[!t.priced&&'Kein Preis hinterlegt',!t.limited&&'Kein Kostenlimit'].filter(Boolean)))];
        rows.push([state.areas[task.split('.')[0]],title[task],display(o.effective),
          (h.owner!==task?'Wie '+title[h.owner]+' · ':'')+(notes.join(' · ')||statusLabel(h.code)),
          recent(h.live),recent(h.check)+(stale?' · ältere Version':''),td=>button(td,'Prüfen',()=>{
            selected=task;area=task.split('.')[0];tab='tasks';draw();
          })]);
      }
      table(list,['Bereich','Aufgabe','Anbieter und Modell','Konfiguration','Betrieb','Funktionstest',''],rows);
    }
    filter.onchange=render;
    render();
  }
  function diagnostics(task,h){
    const box=panel(root,'Funktionsprüfung · '+title[task]);
    if(h.owner!==task)help(box,'Der Test und die Ergebnisse beziehen sich auf die übergeordnete Aufgabe „'+title[h.owner]+'“.');
    if(h.routes.length)table(box,['Ziel','Verbindung','Status','Modellpreis','Limit'],h.routes.map(r=>[
      roles[r.role],display(r),statusLabel(r.code),r.priced?'Hinterlegt':'Unbekannt',r.limited?'Aktiv':'Keines']));
    else help(box,'Für diese Aufgabe ist kein Modell ausgewählt.');
    const recent=[['Letzter Aufruf',h.live],['Letzte Anbieterantwort',h.success],['Letzter Fehler',h.failure],['Funktionstest',h.check]];
    if(recent.some(([,r])=>r))table(box,['Verlauf','Zeit','Ziel','Ergebnis','Dauer','Kosten'],recent.filter(([,r])=>r).map(([label,r])=>[
      label,date(r.at),display(r),statusLabel(r.status)+(r.revision!==state.tasks[h.owner].revision?' · ältere Version':''),r.latency+' ms',cost(r)]));
    if(!h.usable)return;
    help(box,'Der Test verwendet ein erfundenes Beispiel. Er prüft die gespeicherte Anweisung und das Antwortformat. Er ruft keine Werkzeuge auf und verändert weder den Bestand noch Freigaben. Anfragen einschließlich Ersatz und Zweitmeinung können Kosten verursachen.');
    const bar=actions(box), output=e(box,'div');
    const show=button(bar,'Funktionstest vorbereiten',async()=>{
      output.replaceChildren();
      const r=await call('check69.preview',{task});
      help(output,r.system);e(output,'pre',JSON.stringify(r.data,null,2));
      for(const t of r.routes)help(output,roles[t.role]+' · '+t.provider+' · '+t.model+' · '+(t.local?'lokal':'extern'));
      if(!r.routes.some(t=>t.role!=='second')){help(output,'Kein Ziel für diese Daten freigegeben.');return;}
      const run=button(actions(output),'Funktionstest jetzt ausführen',async()=>{
        show.disabled=true;
        try{
          const result=await call('check69.run',{task,preview_id:r.preview_id,confirmed:true});
          run.remove();
          for(const answer of [result,result.second].filter(Boolean)){
            e(output,'strong',(answer.ok?'Antwort geprüft':'Prüfung fehlgeschlagen')+
              (answer.model?' · '+answer.provider+' · '+answer.model:''));
            help(output,answer.reason);
            if(answer.basis)help(output,(answer.tokens||0)+' Tokens · '+sources[answer.basis]+' · '+cost(answer));
          }
          if(result.warning)help(output,result.warning);
          button(actions(output),'Prüfstatus neu laden',reload);
        }finally{show.disabled=false;}
      },true);
    });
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
      const base=k.split('.').slice(0,2).join('.'),shared=k!==base&&o.selection==='inherit';
      return [title[k],shared?'Wie '+title[base]:selections[o.selection], display(o.effective),granted(shared?state.tasks[base].grants:o.grants,o.effective)?'Ja':'Aus',
        modes[shared?state.tasks[base].mode:o.mode], td=>button(td,'Einstellen',()=>{selected=k; draw();})];
    }));
    if(!selected) return;
    const task=selected, o=state.tasks[task];
    const diag=state.health69?.[task];
    if(diag)diagnostics(task,diag);
    if(task==='music.discard'&&state.discard){
      const d=state.discard, box=panel(root,'Löschberechtigung für doppelte Arbeitskopien');
      help(box,'Nur geprüfte, ungebundene Kopien auf der NVMe sind zugelassen. Eine identische aktive Kopie bleibt erhalten. Die Wartung prüft die Dateien erneut. Originale, Bibliotheken und Hörstände bleiben unberührt.');
      const row=grid(box);
      const level=select(row,'Berechtigung',{off:'Aus',trash:'In den Papierkorb verschieben',purge:'Zusätzlich nach Ablauf der Aufbewahrung endgültig löschen'},d.mode);
      const limit=field(row,'Höchstens so viele Aktionen in 24 Stunden',d.limit,'number');
      const interval=field(row,'Prüfintervall in Minuten',d.interval,'number');
      if(d.stale||!d.ready)help(box,'Inaktiv. Zuerst unten das Modell, begrenzte Automatik und die Freigabe für Metadaten und Diagnose speichern. Bei Änderungen erneut freigeben.');
      const confirmation=field(box,'Zur Freigabe PAPIERKORB oder ENDGÜLTIG LÖSCHEN eingeben');
      button(actions(box),'Berechtigung speichern',async()=>{
        await call('discard',{revision:d.revision,mode:level.value,interval:Number(interval.value),limit:Number(limit.value),confirmation:confirmation.value});await reload();
      });
      table(box,['Zeit','Vorgang','Ergebnis','Arbeitskopie'],d.history.map(r=>[date(r.at),r.action,r.status,r.id]));
    }
    const box=panel(root,title[task]);
    const settings=grid(box);
    const scoped=task.split('.').length===3;
    const source=select(settings,'Vererbung',scoped?{...selections,inherit:'Gesamte übergeordnete Aufgabe übernehmen'}:selections,o.selection);
    if(scoped) help(box,'Bei Vererbung gelten alle Einstellungen und Freigaben der übergeordneten Aufgabe. Für abweichende Regeln „Eigene Auswahl“ wählen.');
    const mode=select(settings,'Entscheidung',diag?.incidentOnly?{hint:modes.hint}:modes,diag?.incidentOnly?'hint':o.mode);
    if(diag?.incident)help(box,'Die Bewertung eines Problems erfordert die Datenart „Diagnose, Hinweise und Status“. Sie gibt ausschließlich Hinweise und verwendet keine Werkzeuge.');
    help(box,'Die KI kann nur vorhandene Kandidaten vorschlagen. Ausnahmen bleiben prüfpflichtig. Konten, Hörstände und Dateien werden durch den KI-Test nie geändert.');
    const chooser=e(box,'div');
    let primary;
    function route(){
      chooser.replaceChildren();
      const inherited=source.value==='inherit';
      if(scoped&&inherited){
        const base=task.split('.').slice(0,2).join('.');
        primary=null;
        help(chooser,'Übernommen von „'+title[base]+'“ · '+display(state.tasks[base].effective));
      }else primary=source.value==='off'?null:target(chooser,'Bevorzugtes Ziel',inherited?state.defaults[area]:o.target,o.grants,inherited);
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
    const casePage=window.BAassist?.pageFor(task);
    if(casePage) help(box,'Für die Fallanalyse „Diagnose, Hinweise und Status“ erlauben. Titel und Dienstangaben sind separat wählbar. Bei Zeitplänen die Dienstangaben für den Vergleich der Uhrzeiten aktivieren. Zusätzliche Werkzeuge bleiben bei Fallanalysen aus.');
    help(box,'Bei einem Ausfall werden nur freigegebene und getestete Ziele versucht. Eine fehlende oder abweichende Zweitmeinung führt zur manuellen Prüfung.');
    const instruction=field(box,'Anweisung · Version '+o.revision,o.instruction,'textarea');
    const controls=grid(box);
    const params={};
    for(const [k,v] of Object.entries({temperature:'Temperatur',tokens:'Ausgabetokens',batch:'Max. Einträge',
      wait:'Wartezeit gesamt (s)',rounds:'Max. Werkzeugabfragen'})) params[k]=field(controls,v,o[k],'number');
    const stream=field(controls,'Streaming verwenden',o.stream,'checkbox');
    const choices=diag?.incidentOnly?{}:Object.fromEntries(state.mcp.allowed.map(k=>[k,state.mcp.catalog[k]?.label||k]));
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
    if(diag?.incidentOnly)return;
    const test=panel(root,'Vorschau der gespeicherten Aufgabe');
    help(test,'Für den Test werden nur die Daten aus der Vorschau verwendet. Die Aufgabe bleibt ohne Wirkung auf die Medienbibliothek.');
    const bar2=actions(test), output=e(test,'div');
    let payload, preview_id;
    async function preview(sample){
      output.replaceChildren(); run.disabled=true;
      const r=await call('preview',{task,data:sample?state.sample:undefined});
      if(r.empty) {help(output,'Für diese Aufgabe liegen keine aktuellen Daten vor.');return;}
      help(output,r.system); e(output,'pre',JSON.stringify(r.data,null,2));
      if(r.limited71)help(output,'Eingeschränkte Vorschau. Die Diagnosewerte der Wartung sind für diese Aufgabe nicht freigegeben.');
      payload=sample?state.sample:undefined; preview_id=r.preview_id;
      run.disabled=false;
    }
    button(bar2,'Beispiel anzeigen',()=>preview(true));
    if(casePage) button(bar2,'Zur Fallanalyse · '+pages[casePage][0],()=>navigate(casePage));
    else button(bar2,'Aktuelle Daten anzeigen',()=>preview(false));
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
    if(window.BAarr23)window.BAarr23(root,call,reload,m);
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
    const auth=e(box,'details');
    e(auth,'summary','OAuth und vertrauenswürdige Proxys');
    help(auth,'Ein externer OAuth-Client kann ausgewählte Abfragen lesen. Aussteller und Schlüsseldienst müssen auf demselben HTTPS-Host liegen. Benutzer, Client und Berechtigung müssen genau passen.');
    const opt=m.oauth||{},inputs=grid(auth);
    const use=field(inputs,'OAuth aktiv',!!opt.issuer,'checkbox');
    const form={};
    for(const [k,text] of Object.entries({name:'Kontoname',issuer:'Aussteller',jwks_uri:'JWKS-Adresse',subject:'Benutzerkennung (sub)',client:'Client-ID',audience:'Zielgruppe (aud)',scope:'Berechtigung (scope)'}))
      form[k]=field(inputs,text,opt[k]||'');
    const grants=checks(auth,readable,opt.allowed||[]);
    const rights31=window.BAmcp31?.oauth({m,auth,form,inputs,e,field,help,button,checks,call});
    button(auth,'OAuth speichern',()=>save('oauth',{...rights31?.(),enabled:use.checked,allowed:grants(),...Object.fromEntries(Object.entries(form).map(([k,f])=>[k,f.value.trim()]))}));
    const hosts=field(auth,'MCP-Hostnamen mit optionalem Port, durch Kommas getrennt',(m.transport?.hosts||[]).join(', '));
    const proxies=field(auth,'Vertrauenswürdige Proxy-IP-Adressen oder CIDR-Netze',(m.transport?.proxies||[]).join(', '));
    const urlToken=field(auth,'MCP-Schlüssel in der URL für ältere Clients erlauben',!!m.transport?.url_token,'checkbox');
    const confirmed=field(auth,'HTTPS-Proxy und feste Hosts eingerichtet, URLs aus Zugriffsprotokollen entfernt',false,'checkbox');
    help(auth,'Standardmäßig aus. Nur mit eingetragenem HTTPS-Proxy und ohne OAuth nutzbar. URLs können im Verlauf oder in Protokollen gespeichert werden.');
    button(auth,'Netzwerkregeln speichern',()=>save('transport',{hosts:hosts.value,proxies:proxies.value,url_token:urlToken.checked,confirmed:confirmed.checked}));
    help(box,'Lokaler Lesezugriff über die Standardein- und -ausgabe im Container mit python /app/mcp_stdio24.py und BA_MCP_TOKEN. Der externe Zugang muss freigegeben sein. Der lokale Modus erlaubt keine Änderungen.');
    if(m.internal&&m.allowed.length){
      const choice=select(box,'Diagnose',Object.fromEntries(m.allowed.map(k=>[k,labels[k]||k])),m.allowed[0]);
      const result=e(box,'pre');
      button(box,'Diagnose testen',async()=>{result.textContent=JSON.stringify((await call('mcp.test',{tool:choice.value})).result,null,2);});
    }
    const accounts=panel(root,'Externe Zugänge');
    window.BAmcp31?.active({m,accounts,button,help,call,reload});
    table(accounts,['Konto','Gültig bis','Freigegebene Werkzeuge','Einzelaktionen',''],m.accounts.map(a=>[a.name,a.expires?date(a.expires)+(a.expires*1000<Date.now()?' (abgelaufen)':a.expires*1000-Date.now()<604800000?' (läuft bald ab)':''):'Unbefristet',a.allowed.join(', '),(a.actions||[]).join(', ')||'Aus',
      td=>button(td,'Zugriff widerrufen',()=>save('remove',{name:a.name}))]));
    const token=e(accounts,'div');token.id='ai22-token';
    const name=field(accounts,'Neuer Kontoname');
    const days=field(accounts,'Gültigkeit in Tagen (0 für unbefristeten Lesezugriff)',30,'number');
    const allowed=checks(accounts,labels);
    const extra=e(accounts,'details');
    e(extra,'summary','Optionale Einzelaktionen und Löschberechtigung');
    help(extra,'Für jede Aktion muss ein Administrator das genaue Ziel und die Wirkung in den Medienwerkzeugen freigeben. Die KI kann diesen einen Auftrag innerhalb von zwei Minuten ausführen. Dafür ist ein Ablaufdatum erforderlich.');
    const once=field(extra,'Bestätigte Einzelaktionen für dieses Konto zulassen',false,'checkbox');
    const mutations=checks(extra,Object.fromEntries((m.mutations||[]).filter(k=>!m.deletions.includes(k)).map(k=>[k,k])));
    const deletion=field(extra,'Auch Löschaktionen zulassen',false,'checkbox');
    const deletes=checks(extra,Object.fromEntries((m.deletions||[]).map(k=>[k,k])));
    const proof=field(extra,'Für Löschaktionen LÖSCHEN eingeben');
    button(actions(accounts),'Zugang erstellen',async()=>{
      const r=await save('add',{name:name.value,allowed:allowed(),days:Number(days.value),allow_once:once.checked,
        actions:[...mutations(),...deletes()],deletion:deletion.checked,confirm_delete:proof.value});
      const box=root.querySelector('#ai22-token');
      if(!box) return;
      help(box,'Einmalige Anzeige. Token jetzt im Assistenten speichern.');
      const secret=field(box,'Bearer-Token',r.token,'password'); secret.readOnly=true;
      button(box,'Anzeigen',()=>{secret.type='text';secret.select();});
      const endpoint=field(box,'MCP-Adresse hinter TLS', 'https://'+(window.location?.hostname||'localhost')+':'+m.port+'/mcp');
      button(box,'Client-Konfiguration kopieren',async()=>{
        const url=new URL(endpoint.value);
        if(url.protocol!=='https:'||url.password||url.username||url.search||url.hash)throw Error('HTTPS-Adresse ohne Zugangsdaten angeben.');
        await navigator.clipboard.writeText(JSON.stringify({mcpServers:{books:{url:url.href,headers:{Authorization:'Bearer '+r.token}}}},null,2));
        help(box,'Konfiguration mit geheimem Token kopiert. Zwischenablage nach dem Einfügen leeren.');
      });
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
      e(row,'h4',(title[r.task]||r.task)+(r.title?' · '+r.title:''));
      if(r.owner&&r.owner!==r.task) help(row,'Übernimmt das Profil von '+(title[r.owner]||r.owner)+'. Die Entscheidung gilt nur für diese Dienstaufgabe.');
      if(r.stale&&r.state==='pending') help(row,'Aufgabe, Profil oder Dienstzuordnung nicht mehr aktuell. Bitte erneut bewerten lassen.');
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

  function budgets(){
    const b=state.budget46;
    if(!b)return;
    const box=panel(root,'Kosten für alle Aufgaben');
    help(box,'UTC · 0 deaktiviert die jeweilige Grenze. Modellpreise und Anbieterbeträge müssen in derselben Währung vorliegen. Kontolimits beim Anbieter bleiben maßgeblich.');
    const form=grid(box);
    const day=field(form,'Tageslimit',b.day,'number');
    const month=field(form,'Monatslimit',b.month,'number');
    if(b.usageDay){
      table(box,['Zeitraum','Anbieterbetrag','Schätzung','Reserviert','Ohne Beleg','Angerechnet','Limit','Cache-Treffer','Geschätzt vermieden'],
        [['Heute',b.usageDay,b.spentDay,b.day],['Diesen Monat',b.usageMonth,b.spentMonth,b.month]].map(([label,r,n,limit])=>[
          label,money(r.provider),money(r.estimate),money(r.reserved),money(r.legacy),total({...r,cost:n}),
          limit?money(limit):'Keines',r.cache,saving(r)]));
      help(box,'Zum Limit zählen auch offene Reservierungen. Unbekannte Beträge sind in der Summe unberücksichtigt. Die Cache-Schätzung verwendet die ursprüngliche Antwort und ist keine Gutschrift.');
      table(box,['Verbindung','Heute angerechnet','Tageslimit','Verbleibend'],Object.values(state.profiles).map(p=>[
        p.name,total({cost:p.spentDay,unknown:b.unknownByProfile?.[p.id]}),p.daily?money(p.daily):'Keines',
        p.daily?money(Math.max(0,p.daily-p.spentDay)):'–']));
    }
    help(box,'Pro Million Tokens. Bei 0 oder ohne Modellpreis gilt der Höchstpreis der Verbindung. Ohne Preis können externe Anfragen bei aktivem Budget gesperrt werden.');
    const prices=new Set(), rows=e(box,'div');
    function row(rate={}){
      const f=grid(rows);
      const profile=select(f,'Verbindung',Object.fromEntries(Object.entries(state.profiles).map(([id,p])=>[id,p.name])),rate.profile||Object.keys(state.profiles)[0]);
      const model=field(f,'Modell-ID',rate.model);
      const input=field(f,'Eingabe',rate.input??0,'number'),output=field(f,'Ausgabe',rate.output??0,'number');
      const value=()=>({profile:profile.value,model:model.value,input:amount(input),output:amount(output)});
      prices.add(value);
      button(f,'Preis entfernen',()=>{prices.delete(value);f.remove();});
    }
    function amount(f){
      if(f.value===''||!Number.isFinite(+f.value)||+f.value<0)throw new Error('Bitte einen gültigen Betrag eingeben.');
      return +f.value;
    }
    b.rates.filter(v=>state.profiles[v.profile]).forEach(row);
    const bar=actions(box);
    button(bar,'Modellpreis ergänzen',()=>row());
    button(bar,'Budgets speichern',async()=>{
      await call('budget46',{day:amount(day),month:amount(month),rates:Array.from(prices,f=>f()),revision:b.revision});
      await reload();
    },true);
  }
  function history(){
    budgets();
    const previous=new Map((state.budget46?.receipts||[]).map(r=>[r.id,r.basis]));
    const attempts=state.attempts.map(a=>({...a,basis:a.basis||previous.get(a.id)||(a.status==='cache'?'cache':'unknown')}));
    table(panel(root,'Letzte sieben Tage'),['Aufgabe','Verbindung','Modell','Versuche','Fehler','Tokens','Anbieterbetrag','Schätzung','Reserviert','Gesamt','Cache','Geschätzt vermieden'],
      state.totals.map(a=>[title[a.task]||a.task,providerName(a.profile),a.model,a.attempts,a.failures,a.tokens,
        money(a.provider),money(a.estimate),money(a.reserved),total(a),a.cache,saving(a)]));
    table(panel(root,'Letzte 100 Versuche'),['Zeit','Aufgabe','Verbindung','Modell','Grund','Ergebnis','ms','Tokens','Kosten','Beleg'],
      attempts.map(a=>[date(a.at),title[a.task]||a.task,providerName(a.profile),a.model,
        a.route?.startsWith('fallback:')?'Ersatz · '+statusLabel(a.route.slice(9)):
          a.route?.startsWith('check69.')?'Funktionstest · '+(roles[a.route.slice(8)]||a.route.slice(8)):roles[a.route]||a.route,
        statusLabel(a.status),a.latency,a.tokens,cost(a),sources[a.basis]||'–']));
  }
  function draw(){
    root.replaceChildren();
    if(root.isConnected!==false&&!root.closest?.('[hidden]'))window.BAsetMcpCount?.(state.mcp.requests.length);
    const nav=actions(root);
    for(const [id,label] of Object.entries({tasks:'Aufgaben',...(state.health69?{health:'Funktionsprüfung'}:{}),profiles:'KI-Anbieter',reviews:'Vorschläge · '+state.pending,mcp:'Werkzeuge · '+state.mcp.requests.length,history:'Verbrauch und Fehler'}))
      button(nav,label,()=>{tab=id;draw();},id===tab);
    button(nav,'Neu laden',reload);
    ({tasks,health,profiles,reviews,mcp,history})[tab]();
  }
  async function reload(){state=await call('state');draw();}
  state=await call('state');
  if(focusTask && Object.hasOwn(state.tasks,focusTask)){
    selected=focusTask;
    area=focusTask.split('.')[0];
  }
  if(!Object.keys(state.profiles).length&&!selected) tab='profiles';
  if(window.BAhub74?.wants('ai')){tab='profiles';editing='';}
  else if(window.BAopenMediaTools23||window.BAhub74?.wants('mcp'))tab='mcp';
  draw();
};
