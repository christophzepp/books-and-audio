/* Only an explicit test or save may connect to a peer. */
(() => {
  'use strict';
  const base='/api/connections74/', roles=window.BAroles74||[];
  const byId=id=>document.getElementById(id);
  const tabs={map:'Verbindungen',catalog:'Programme',inventory:'Erkennung',links:'Zugriffe',checks:'Prüfungen'};
  const results={missing:'Angaben fehlen',failed:'Prüfung fehlgeschlagen',accepted:'Versand angenommen',
    verified:'Lesezugriff geprüft',partial:'Teilweise geprüft',expired:'Erneut prüfen',untested:'Ungeprüft'};
  const stages={address:'Adresse',transport:'Erreichbar',login:'Anmeldung',scope:'Freigabe',operation:'Datenabruf / Versand'};
  const states={new:'Neu',configured:'Eingerichtet',changed:'Adresse prüfen',other_network:'Anderes Netz',
    duplicate:'Mehrfach',conflict:'Konflikt',incomplete:'Unvollständig',ok:'Erfasst',available:'Verfügbar',missing:'Fehlt',
    unavailable:'Nicht verfügbar',empty:'Leer',disabled:'Aus',error:'Fehler',unknown:'Unbekannt'};
  const programs={...Object.fromEntries(roles.filter(r=>!r.name.includes(' ·')&&!r.name.includes(' →')).map(r=>[r.kind,r.name])),
    auto:'Ohne Vorrang',podcasts:'Podcasts',folders:'Ordner',dav:'DAV',rpodder:'rPodder',minuspod:'MinusPod',ntfy:'ntfy'};
  const label=kind=>String(kind).split(', ').map(k=>programs[k]||k).join(', ');
  const when=sec=>new Date(sec*1000).toLocaleString('de-DE',{dateStyle:'short',timeStyle:'short'});
  let current='',tab='map',seq=0,pending=null,view=null,inventory=null,links=null,errors=[],busy=false;
  let filter='',area='',chosen=0;
  function add(p,t,v='',cl=''){
    const n=document.createElement(t);if(cl)n.className=cl;n.textContent=String(v??'');p.append(n);return n;
  }
  const note=(p,v)=>add(p,'p',v,'muted');
  const bar=p=>add(p,'div','','h74bar');
  const row=p=>add(p,'div','','h74row');
  function button(p,v,action,cl='secondary'){
    const b=add(p,'button',v,cl);b.type='button';b.onclick=async()=>{
      if(b.disabled)return;
      b.disabled=true;
      try{await action(b);}catch{if(b.isConnected)toast('Vorgang fehlgeschlagen. Bitte neu laden und die Angaben prüfen.',true);}
      finally{b.disabled=false;}
    };return b;
  }
  function select(p,title,options){
    const l=add(p,'label',title),s=add(l,'select');
    for(const [key,value] of options)add(s,'option',value).value=key;
    return s;
  }
  function reveal(n){
    for(let a=n;a;a=a.parentElement)if(a.tagName==='DETAILS')a.open=true;
    setTimeout(()=>{if(n?.isConnected){n.scrollIntoView?.({block:'center'});n.focus?.({preventScroll:true});}},0);
  }
  function wants(method){return pending?.method===method&&pending.expires>Date.now();}
  function take(method,node,kind){
    if(!wants(method)||(kind&&kind!==pending.kind)||!node||node.isConnected===false)return null;
    const draft=pending;pending=null;reveal(node);return draft;
  }
  function go(r,url=''){
    if(r.method==='inventory')return switchTo('inventory');
    if(r.method==='reader')return reveal(byId('provider-choice'));
    if(r.method==='account')return byId('account24').click();
    if(r.method==='core'){
      if(!state.connections?.schemas?.[r.kind])return toast('Dienstprofile werden geladen. Bitte erneut versuchen.',true);
      editConnection();byId('connection-kind').value=r.kind;renderFields();
      const f=byId('connection-fields').querySelector('[data-key="url"]');
      if(f&&url)f.value=url;
      return;
    }
    pending={...r,url,expires:Date.now()+30000};
    if(r.method==='tools')window.BAopenMediaTools23=true;
    navigate(r.page);
    const anchor={native:'minusabs74',podcast:'podcast-primary',paths:'add-folder',reader:'provider-choice'}[r.method];
    if(anchor)reveal(byId(anchor));
  }
  function profile(kind,id){return (state.connections?.profiles||[]).find(p=>p.kind===kind&&p.id===id);}
  function checks(p){
    note(p,'Die Leseprüfung gilt 24 Stunden für den geprüften Profilstand. Ein grauer Schritt ist unbelegt. Die Zustellung an ein Handy wird separat unter ntfy bestätigt.');
    if(view&&!view.profiles.length)note(p,'Noch keine Dienstprofile vorhanden.');
    for(const r of view?.profiles||[]){
      const box=row(p),head=bar(box),record=profile(r.kind,r.id);
      add(head,'strong',label(r.kind)+(record?' · '+record.name:''));
      add(head,'span',results[r.result],r.result==='verified'?'h74good':'h74status');
      note(box,[r.active?'Aktiv':'Inaktiv',r.origin,r.checked?when(r.checked):'',r.missing.join(', ')].filter(Boolean).join(' · '));
      const checklist=bar(box);
      for(const [k,v] of Object.entries(stages)){
        const ok=r.steps.includes(k);add(checklist,'span',(ok?'✓ ':'– ')+v,ok?'h74good':'muted');
      }
      const actions=bar(box);
      function open(test){
        const pr=profile(r.kind,r.id);
        if(!pr||view.revision!==state.connections.revision)return toast('Profilstand geändert. Bitte neu laden.',true);
        return test?connectionCommand('test',pr):editConnection(pr);
      }
      button(actions,r.kind==='ntfy'?'Testmeldung …':'Jetzt prüfen',()=>open(true));
      button(actions,'Profil bearbeiten',()=>open(false),'quiet');
    }
    for(const r of view?.companions||[]){
      const box=row(p);add(box,'strong',label(r.kind)+' · '+(r.authenticated?'Zugang bestätigt':!r.configured?'Nicht eingerichtet':r.enabled?'Zugang prüfen':'Ausgeschaltet'));
      note(box,r.origin);button(box,'Zugang und Abgleich prüfen',()=>go(roles.find(i=>i.kind===r.kind&&i.method==='companion')));
    }
    button(row(p),'Audioübergaben und Downloadregeln prüfen',()=>go({page:'podcasts',method:'native'}));
  }
  function map(p){
    const all=[...(view?.conflicts||[]),...(inventory?.conflicts||[])];
    for(const c of inventory?.candidates||[]){
      if(['conflict','changed','other_network','duplicate'].includes(c.status))
        all.push({kind:c.kind,message:c.message});
    }
    const head=bar(p);
    for(const [t,n,k] of [['aktive Dienstprofile',view?.profiles.filter(x=>x.active).length,'checks'],
       ['erkannte Ziele',inventory?.total,'inventory'],['Zugriffsfreigaben',links?.links.length,'links']]){
      button(head,(n??'–')+' '+t,()=>switchTo(k));
    }
    if(all.length){
      const issues=add(p,'details','','h74row');add(issues,'summary',all.length+' Hinweise zu Zuordnung und Überschneidungen');
      for(const a of all)add(issues,'p',label(a.kind)+' · '+a.message);
    }
    add(p,'h3','Quellen und Ziele');
    note(p,'Die Pfeile zeigen die eingestellte Richtung. Der Prüfstatus steht unter „Prüfungen“.');
    for(const e of [...(view?.edges||[]),...(inventory?.edges||[])]){
      const box=row(p),title={audio:'Hörbücher',reader:'Lesezuordnung',podcast:'Podcast-Vorrang',both:'Hörstände',watch:'Vergleich',backup:'Paralleler Abgleich',
        catalog:'Katalog',calendar:'Kalender',tasks:'Aufgaben',contacts:'Kontakte',dav:'DAV',native:'Audioübergabe'}[e.mode];
      const direction=e.mode==='watch'||e.left==='auto'?' · ':e.both===false||['catalog','native'].includes(e.mode)?' → ':' ↔ ';
      add(box,'strong',title+' · '+label(e.left)+direction+label(e.right));
      if(e.mode==='native')note(box,e.ready?'Letzter Einzellauf bestätigt · '+when(e.checked):'Zugang vorhanden. Aktuellen Stand unter Podcasts abrufen.');
      else if(e.mode==='catalog')note(box,e.ready?'Referenzbestand hinterlegt':'Referenzbestand prüfen');
      else note(box,e.ready?'Beteiligte Profile ausgewählt':'Einrichtung prüfen');
    }
    const actions=bar(p);
    for(const [title,page,method] of [['Katalogquelle und Ziele','series22','rules'],['Vorrang bei Podcasts','podcasts','podcast'],
      ['MinusPod → Audiobookshelf','podcasts','native'],['Buchzuordnung','connections','reader'],
      ['Floppy-Zustellungen','deliveries','tracking'],['Adressen und Aufgaben','cardcal26','dav']]){
      button(actions,title,()=>go({page,method}));
    }
    note(p,'Jede Aufgabe nutzt die von ihrem Dienst unterstützte Richtung. Neue Ziele werden erst nach deiner Auswahl und der jeweiligen Freigabe wirksam.');
  }
  function catalog(p){
    note(p,'Der Netzwerkweg bestimmt die Adresse. Welche Anmeldung und Datenrichtung möglich sind, hängt von der Aufgabe des Dienstes ab.');
    const group=bar(p),term=add(add(group,'label','Programm oder Aufgabe'),'input');
    term.type='search';term.value=filter;term.placeholder='z. B. Audiobookshelf';
    const groupSelect=select(group,'Bereich',[['','Alle Bereiche'],...Array.from(new Set(roles.map(r=>r.area))).map(s=>[s,s])]);groupSelect.value=area;
    const matches=add(p,'div','','h74grid'),list=add(matches,'div'),summary=add(matches,'div');
    function show(i){
      chosen=i;summary.replaceChildren();
      for(const b of list.querySelectorAll('button'))b.setAttribute('aria-pressed',String(Number(b.dataset.position)===i));
      const r=roles[i];if(!r)return;
      add(summary,'p',r.area+' · '+r.type,'eyebrow');add(summary,'h3',r.name);
      add(summary,'p',r.job);add(summary,'strong','Zugang');
      const methods=add(summary,'ul');for(const a of r.auth)add(methods,'li',a);
      note(summary,r.where);
      let input,network;
      const configured=r.method==='companion'&&view?.companions.some(item=>item.kind===r.kind&&item.configured);
      if(configured)note(summary,'Adresse und Zugang im vorhandenen Profil bearbeiten.');
      if(!configured&&['core','tools','download','catalog','companion','ai'].includes(r.method)){
        network=select(summary,'Verbindungsweg',[['','Im Dienstprofil wählen'],['https','HTTPS / Reverse Proxy'],['docker','Gemeinsames Docker-Netz'],['lan','LAN / eigener Host']]);
        const l=add(summary,'label','Vollständige Dienstadresse');input=add(l,'input');input.type='url';input.autocomplete='off';l.hidden=true;
        const help=note(summary,'');network.onchange=()=>{
          l.hidden=!network.value;input.value='';
          input.placeholder=({https:'https://dienst.example.org',docker:'http://dienst:8080',lan:'http://server.lan:8080'})[network.value]||'';
          help.textContent=network.value==='docker'?'Der Dienstname muss im Netz des ausführenden Containers auflösbar sein. Netzwerk und Ports bleiben unverändert.':network.value?'Ohne Kennwort oder Token. Die Freigaben des Zielmoduls gelten weiterhin.':'';
        };
      }
      button(bar(summary),r.method==='core'?'Neues Dienstprofil':'Einstellungen öffnen',()=>{
        const url=input?.value.trim()||'';
        if(network?.value){
          let u;try{u=new URL(url);}catch{}
          if(!u||!['http:','https:'].includes(u.protocol)||network.value==='https'&&u.protocol!=='https:'||u.username||u.password||u.search||u.hash){
            input.setCustomValidity('Bitte eine passende HTTP(S)-Adresse ohne Zugangsdaten, Suchparameter oder Fragment eingeben.');
            input.reportValidity();input.oninput=()=>input.setCustomValidity('');return;
          }
        }
        go({...r,network:network?.value},url);
      },'primary');
    }
    function search(){
      list.replaceChildren();summary.replaceChildren();
      const words=filter.trim().toLocaleLowerCase().split(/\s+/);
      const subset=roles.map((r,i)=>[r,i]).filter(([r])=>(!area||r.area===area)&&words.every(w=>[r.name,r.kind,r.job,r.where,...r.auth].join(' ').toLocaleLowerCase().includes(w)));
      note(list,subset.length+' von '+roles.length+' Aufgaben');
      const results=add(list,'div','','h74list');
      for(const [r,i] of subset){
        const b=button(results,r.name,()=>show(i),'quiet');b.dataset.position=String(i);
      }
      if(subset.length)show(subset.some(([,i])=>i===chosen)?chosen:subset[0][1]);
    }
    term.oninput=()=>{filter=term.value;search();};groupSelect.onchange=()=>{area=groupSelect.value;search();};search();
  }
  function discovery(p){
    note(p,'Gespeicherte Profile und freigegebene Bestandsdaten. Die Host-Abfrage liest das Inventar. Sie ändert keine Netzwerkfreigabe und meldet sich an keinem erkannten Ziel an.');
    button(p,'Host-Inventar aktualisieren',()=>load(true));
    if(!inventory)return;
    const meta=add(p,'details','','h74row');
    add(meta,'summary','Quellen · '+when(inventory.checked));
    for(const s of inventory.sources)note(meta,s.label+' · '+(states[s.status]||s.status)+' · '+s.count);
    if(inventory.truncated)note(p,'Die Ansicht ist begrenzt. Bitte auch die einzelnen Quellen kontrollieren.');
    const filter=add(add(p,'label','Ziele filtern'),'input');filter.type='search';
    const list=add(p,'div','','h74list');
    for(const c of inventory.candidates){
      const box=row(list),title=bar(box);
      add(title,'strong',c.label+' · '+(c.url||'Adresse fehlt'));
      add(title,'span',states[c.status]||c.status,'h74status');
      note(box,c.origin+' · '+c.message);
      if(c.aliases.length)note(box,'Netznamen · '+c.aliases.join(', '));
      if(c.alternatives.length)note(box,'Weitere Adressen · '+c.alternatives.join(', '));
      const actions=bar(box);
      const choices=roles.filter(r=>r.kind===c.kind&&['core','tools','ai','catalog','companion','download','source'].includes(r.method));
      const eligible=choices.filter(r=>r.method!=='companion'||!view?.companions.some(item=>item.kind===r.kind&&item.configured));
      if(c.actionable&&c.url)for(const r of eligible)button(actions,'Übernehmen · '+r.name,()=>go(r,c.url));
      if(!eligible.length||!c.actionable)button(actions,'Im Verzeichnis suchen',()=>{
        area='';filterRole(c.kind);
      },'quiet');
    }
    filter.oninput=()=>{for(const n of list.children)n.hidden=!n.textContent.toLowerCase().includes(filter.value.trim().toLowerCase());};
    if(!inventory.candidates.length)note(p,'Keine Ziele in den verfügbaren Quellen.');
  }
  function filterRole(q){filter=q;switchTo('catalog');}
  function access(p){
    note(p,'Jede Freigabe gilt für eine Aufgabe am selben Dienst. Ein Schlüsselwechsel oder ein anderes Konto erfordert eine neue Prüfung. Schreibrechte werden im Zielmodul geregelt.');
    if(!links)return;
    async function change(action,data,title){
      if(busy)return;
      const before=seq,revision=links.revision;
      if(!await confirmation(title,'Quelle und sonstige Freigaben bleiben erhalten.',action==='link'?'Freigeben':'Entziehen')||before!==seq||busy)return;
      busy=true;
      try{
        await api(base+action,{...data,revision,confirm:true});
        if(before===seq){toast(action==='link'?'Freigegeben. Bitte im Zielmodul prüfen.':'Zugriff entzogen.');await load();}
      }catch{if(before===seq)toast('Freigabe nicht bestätigt. Bitte Profilstand und Pflichtfelder prüfen und neu laden.',true);}
      finally{busy=false;}
    }
    for(const item of links.links){
      const box=row(p);add(box,'strong',item.labelSource+' → '+item.label);
      note(box,[item.address,item.valid?'Verknüpft':'Quelle erneut prüfen'].filter(Boolean).join(' · '));
      if(item.removable)button(box,'Zugriff entziehen',()=>change('unlink',{id:item.id},'Zugriff für '+item.label+' entziehen?'));
      else note(box,'Vor dem Entziehen im Zielmodul abwählen oder deaktivieren.');
    }
    if(!links.sources.length){note(p,'Keine freien, kompatiblen Ziele. Im jeweiligen Modul zuerst einen Dienstzugang einrichten.');return;}
    const box=row(p);add(box,'h3','Zugriff für eine Aufgabe einrichten');
    const source=select(box,'Quellprofil',links.sources.map(s=>[s.id,s.label+' · '+s.address]));
    const targets=add(box,'div');
    source.onchange=()=>{
      targets.replaceChildren();
      const s=links.sources.find(i=>i.id===source.value);
      const dest=select(targets,'Aufgabe',s.targets.map(t=>[t.id,t.label])),form=add(targets,'div');
      dest.onchange=()=>{
        form.replaceChildren();
        const t=s.targets.find(i=>i.id===dest.value);
        const inputs=t.fields.map(f=>{
          const el=add(add(form,'label',f.label+(f.required?' *':'')),'input');
          el.autocomplete='off';el.required=f.required;return [f.key,el];
        });
        button(bar(form),'Freigabe prüfen',()=>{
          const fields={};for(const [k,n] of inputs){
            if(!n.reportValidity())return;
            if(n.value.trim())fields[k]=n.value.trim();
          }
          return change('link',{source:s.id,target:t.id,fields},s.label+' ('+s.address+') für '+t.label+' freigeben?');
        },'primary');
      };dest.onchange();
    };source.onchange();
  }
  function draw(){
    const root=byId('hub74');if(!root||current!=='connections')return;
    root.replaceChildren();
    const head=bar(root);add(head,'h2','Verbindungsverwaltung');
    button(head,'Neu laden',()=>load(),'quiet');
    const menu=bar(root);
    for(const [k,t] of Object.entries(tabs)){
      const b=button(menu,t,()=>switchTo(k),'quiet');b.setAttribute('aria-pressed',String(tab===k));
    }
    if(errors.length)note(root,'Derzeit nicht verfügbar · '+errors.join(', '));
    const box=add(root,'div');({map,catalog,inventory:discovery,links:access,checks})[tab](box);
  }
  function switchTo(k){tab=k;draw();}
  async function load(live=false){
    const root=byId('hub74');if(!root||current!=='connections')return;
    const run=++seq;root.replaceChildren();note(root,'Verbindungen werden geladen …');
    const data=await Promise.allSettled(['state',live?'refresh':'inventory','profiles'].map(k=>api(base+k,{})));
    if(run!==seq||current!=='connections')return;
    errors=[];[view,inventory,links]=data.map((r,i)=>{
      if(r.status==='fulfilled')return r.value;
      errors.push(['Dienstprofile','Inventar','Zugriffsfreigaben'][i]);return null;
    });
    draw();
  }
  function open(page){
    current=page;
    if(pending?.page!==page){if(pending?.method==='tools')delete window.BAopenMediaTools23;pending=null;}
    if(page==='connections')return load();
    ++seq;view=inventory=links=null;byId('hub74')?.replaceChildren();
  }
  function reset(){
    open('');pending=null;tab='map';filter=area='';chosen=0;errors=[];
  }
  window.BAhub74={open,reset,take,wants,reload:()=>load()};
})();
