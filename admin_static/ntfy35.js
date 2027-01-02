/* One revisioned draft for the ntfy server, topics and observations. */
window.BAntfy35=async function(root,call){
  'use strict';
  const create=(parent,tag,text='',cls='')=>{
    const el=document.createElement(tag);el.className=cls;el.textContent=text;parent.append(el);return el;
  };
  const help=(p,t)=>create(p,'p',t,'help');
  const grid=p=>create(p,'div','','schedule-fields');
  const actions=p=>create(p,'div','','card-actions');
  const options=(select,items,value)=>{
    select.replaceChildren();
    for(const [id,title] of items)create(select,'option',title).value=id;
    select.value=value;
  };
  const modes={off:'Aus',observe:'Nur beobachten',selective:'Versand je Prüfung',live:'Versenden'};
  const canSend=mode=>mode==='live'||mode==='selective';
  const states={test:'Testversand',queued:'Eingereiht',waiting:'Wartet',failed:'Fehlgeschlagen',pending:'Ausstehend',
    retry:'Erneuter Versuch',sent:'Gesendet',dismissed:'Verworfen',observed:'Beobachtet',blocked:'Gesperrt',backlog:'Vorgemerkt',
    covered:'Von Drydock gemeldet',
    sending:'Wird gesendet',error:'Fehler',deferred:'Zurückgestellt',skipped:'Übersprungen',unknown:'Unklar'};
  const maxWatches=256;
  const floor=kind=>['github','tags','image','inventory','debian','nextcloud'].includes(kind)?15:kind==='https'?5:1;
  // The host's version_tag convention preserves both the optional v and the variant suffix.
  const versionTag=tag=>/^v?\d+(?:\.\d+){1,3}(?:-[a-zA-Z][a-zA-Z0-9_.-]*)?$/.test(tag)&&
    !/(alpha|beta|rc|dev|nightly)/i.test(tag);
  const hibiscusReference=/^(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}@sha256:[0-9a-f]{64}$/;
  const daily=minutes=>Number.isInteger(minutes)&&minutes>0&&1440%minutes===0;
  const modeHelp={
    off:'Automatische Prüfungen und Versand sind ausgeschaltet.',
    observe:'Die Prüfungen laufen ohne automatischen Versand. Hier kannst du die Ergebnisse kontrollieren.',
    selective:'Unter „Prüfungen“ gibst du den Versand einzeln frei. Alle übrigen aktiven Prüfungen laufen zur Beobachtung weiter.',
    live:'Aktive Prüfungen können über die zugewiesenen Kategorien Nachrichten an ntfy senden.'
  };
  const list=text=>[...new Set(text.split(/[,\n]/).map(s=>s.trim()).filter(Boolean))];
  const confirm=(title,text,accept)=>typeof window.confirmation==='function'
    ?window.confirmation(title,text,accept):window.confirm(title+'\n'+text);
  const bytes=raw=>typeof TextEncoder==='function'?new TextEncoder().encode(raw).length:
    typeof Blob==='function'?new Blob([raw]).size:encodeURIComponent(raw).replace(/%../g,'a').length;
  const omitWarning='Ungespeicherte Änderungen an ntfy verwerfen?';
  root._disposeNtfy35?.();
  root.replaceChildren();
  const view=create(root,'div','','ba22 service26');
  let saved,draft,baseline,busy=false,disposed=false,tab,notice,update=()=>{};
  const expanded=new Set();
  const active=()=>!disposed&&view.isConnected&&root.contains(view);
  const secrets=()=>[...view.querySelectorAll('input[type=password]')];
  const wipe=()=>secrets().forEach(e=>{e.value='';});
  const dirty=()=>!!draft&&(JSON.stringify(draft)!==baseline||secrets().some(e=>e.name!=='receipt_code'&&e.value));
  const guard=()=>!active()||!dirty()||window.confirm(omitWarning);
  const warn=e=>{if(active()&&dirty()){e.preventDefault();e.returnValue='';}};
  function dispose(){
    if(disposed)return;
    disposed=true;wipe();observer.disconnect();
    window.removeEventListener('beforeunload',warn);
    window.removeEventListener('pagehide',wipe);
    if(window.BAntfy35.mayLeave===guard)delete window.BAntfy35.mayLeave;
    if(root._disposeNtfy35===dispose)delete root._disposeNtfy35;
  }
  window.BAntfy35.mayLeave=guard;
  root._disposeNtfy35=dispose;
  window.addEventListener('beforeunload',warn);
  window.addEventListener('pagehide',wipe);
  const observer=new MutationObserver(()=>{
    if(!active())dispose();
    else if(root.closest('[hidden]'))wipe();
  });
  for(let p=root;p;p=p.parentElement)observer.observe(p,{childList:true,attributes:true,attributeFilter:['hidden']});
  function message(text,error=false){
    notice.hidden=!text;
    notice.className='notice '+(error?'error':'success');
    notice.setAttribute('role',error?'alert':'status');
    notice.textContent=text;
    if(error)notice.scrollIntoView?.({block:'nearest'});
  }
  function button(p,label,fn,primary=false){
    const b=create(p,'button',label,primary?'primary':'secondary');
    b.type='button';
    b.onclick=async()=>{
      if(!active()||!b.isConnected||busy||b.disabled)return;
      return fn();
    };
    return b;
  }
  function field(parent,title,model,key,type='text',choices=[],change){
    const label=create(parent,'label',title);
    const input=create(label,type==='select'||type==='textarea'?type:'input');
    input.name=key;input.autocomplete='off';input.spellcheck=false;
    if(type==='select')options(input,choices,model[key]??'');
    else if(type!=='textarea')input.type=type;
    if(type==='checkbox'){input.checked=!!model[key];label.prepend(input);}
    else if(type!=='password')input.value=model[key]??'';
    input.oninput=input.onchange=()=>{
      if(type!=='password'){
        const v=type==='checkbox'?input.checked:type==='number'?input.valueAsNumber:input.value;
        if(!Object.is(model[key],v)){model[key]=v;change?.(v);}
      }
      update();
    };
    return input;
  }
  function id(prefix){
    const ids=new Set([...draft.watches,...draft.categories].map(x=>x.id));
    let key;
    do{
      const bytes=crypto.getRandomValues(new Uint8Array(4));
      key=prefix[0]+Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('').slice(0,7);
    }while(ids.has(key));
    return key;
  }
  function date(v){
    if(!Number.isFinite(v)||!v)return '–';
    const opts={dateStyle:'short',timeStyle:'short',timeZone:saved.config.zone||'Europe/Berlin'};
    try{return new Date(v*1000).toLocaleString('de-DE',opts);}catch{return '–';}
  }
  async function send(op,body={},question){
    if(!active()||busy)return;
    if(!['save','state'].includes(op)&&dirty()){
      message('Für diese Aktion zuerst die Änderungen speichern oder verwerfen.',true);return;
    }
    busy=true;
    const locked=[...view.querySelectorAll('button:enabled,input:enabled,select:enabled,textarea:enabled')];
    locked.forEach(e=>{e.disabled=true;});
    try{
      if(question&&!await confirm(...question))return;
      if(!active()||(op!=='state'&&root.closest('[hidden]')))return;
      view.setAttribute('aria-busy','true');
      message(op==='state'?'Wird geladen …':'Auftrag wird geprüft …');
      const payload=op==='state'?{}:{revision:saved.revision,...body,confirm:true};
      const next=await call('ntfy35_'+op,payload);
      if(!active())return;
      if(op==='test'||op==='confirm_receipt')tab='queue';
      render(next,({save:'Einstellungen gespeichert.',check:'Probelauf abgeschlossen. Keine Nachricht versendet.',
        test:'Testversand abgeschlossen.',retry:'Erneuter Versuch angefordert.',dismiss:'Nachricht verworfen.'})[op]||'');
      if(op==='check'){
        const result=next.status?.[body.id];
        if(result?.pending)message('Die Hostprüfung läuft noch. In wenigen Sekunden den Probelauf erneut prüfen. Keine Nachricht versendet.');
        else if(result?.error)message('Probelauf fehlgeschlagen. '+result.error,true);
      }
      if(op==='test'&&['unknown','failed','waiting'].includes(next.history[0]?.state))
        message(next.message||'Die Testnachricht wurde nicht bestätigt. Bitte vor einem neuen Versuch den Verlauf prüfen.',true);
    }catch(error){
      if(!active())return;
      const reason=typeof error?.message==='string'?error.message:'';
      const exposed=body.code||['password','token','github_token'].some(k=>body.config?.[k]&&reason.includes(body.config[k]));
      message(exposed||!reason?'Die Anfrage ist fehlgeschlagen. Prüfe den gespeicherten Stand.':reason,true);
    }finally{
      busy=false;
      if(active()){
        view.removeAttribute('aria-busy');
        locked.forEach(e=>{e.disabled=false;});
        update();
      }
    }
  }
  function render(next,feedback=''){
    for(const node of view.querySelectorAll('details[data-record]')){
      if(node.open)expanded.add(node.dataset.record);else expanded.delete(node.dataset.record);
    }
    wipe();
    saved=next;
    draft=JSON.parse(JSON.stringify(next.config));
    for(const k of ['password','token','github_token'])draft[k]='';
    delete draft.clear_github;
    for(const item of draft.watches){
      if(item.send!==true)delete item.send;
      item.stable=item.kind==='image'&&versionTag(item.tag)&&(item.stable??true);
      item.start=daily(item.minutes)?item.start||'':'';
    }
    baseline=JSON.stringify(draft);
    view.replaceChildren();
    const settings=next.secret_saved||{},status=next.status||{},kinds=Object.entries(next.kinds);
    const categoryName=k=>draft.categories.find(c=>c.id===k)?.name||k;
    const summary=create(view,'section','','panel');
    const head=create(summary,'div','','panel-head');
    const title=create(head,'div');
    create(title,'p','ntfy','eyebrow');
    create(title,'h2',modes[next.config.mode]);
    button(head,'Neu laden',()=>send('state',{},dirty()?['Änderungen verwerfen?','Die gespeicherten Einstellungen werden erneut geladen.','Verwerfen']:null));
    const metrics=create(summary,'dl','','service26-values');
    if(next.backlog)create(summary,'p',next.backlog+' weitere Meldungen warten auf einen freien Platz. Sie rücken in der Reihenfolge ihrer Priorität automatisch nach.','notice error');
    if(next.overflow)help(summary,'Insgesamt '+next.overflow+' Meldungen trafen bei voller Warteschlange ein.');
    const enabled=next.config.watches.filter(w=>w.enabled&&next.config.categories.some(c=>c.id===w.category&&c.enabled));
    for(const [caption,value] of [
      ['Prüfungen aktiviert',enabled.length+' von '+next.config.watches.length],
      ...(next.config.mode==='selective'?[['Für Versand freigegeben',enabled.filter(w=>w.send===true).length]]:[]),
      ['Mit Fehlern',enabled.filter(w=>status[w.id]?.error).length],
      ['Aktive Kategorien',next.config.categories.filter(c=>c.enabled).length],
      ['Warteschlange',next.queue.length]
    ]){const pair=create(metrics,'div');create(pair,'dt',caption);create(pair,'dd',value);}
    const buttons=actions(summary),sections={};
    const navigate=key=>{
      tab=key;
      for(const [id,{section,button}] of Object.entries(sections)){
        section.hidden=id!==key;
        button.setAttribute('aria-pressed',String(id===key));
      }
    };
    const bar=actions(summary);
    const save=button(bar,'Änderungen speichern',()=>saveDraft(),true);
    const reset=button(bar,'Verwerfen',()=>{if(guard())render(saved);});
    const note=create(bar,'span','','muted');
    notice=create(view,'p');
    message(next.message||feedback);
    for(const [key,name] of Object.entries({server:'Verbindung',categories:'Kategorien',watches:'Prüfungen',queue:'Versand und Verlauf'})){
      const section=create(view,'section','','panel');
      section.dataset.ntfy=key;
      create(section,'h2',name);
      sections[key]={section,button:button(buttons,name,()=>navigate(key))};
    }
    navigate(tab||(draft.mode==='off'||!draft.url?'server':'watches'));
    const server=sections.server.section;
    const controls=grid(server);
    field(controls,'Betrieb',draft,'mode','select',Object.entries(modes),v=>modeText.textContent=modeHelp[v]);
    const address=field(controls,'ntfy-Server',draft,'url','url',[],()=>{password.value=token.value='';});address.placeholder='https://ntfy.example.org';
    const auth=field(controls,'Anmeldung',draft,'auth','select',[['none','Ohne Anmeldung'],['basic','Benutzername und Passwort'],['token','Zugriffstoken']],()=>showCredentials());
    const modeText=help(server,modeHelp[draft.mode]);
    field(controls,'Versand zusätzlich im ntfy-Speicher prüfen',draft,'verify_cache','checkbox');
    help(server,'Dafür ist Leserecht auf dem jeweiligen Thema erforderlich. Eine fehlende Lesebestätigung löst keinen zweiten Versand aus. Den Empfang einer Testmeldung kannst du mit dem Prüfcode vom Gerät bestätigen.');
    help(server,'Nur HTTPS. Freigabe am Server über BA22_NOTIFY_HOSTS. '+(next.allowed_hosts?.length?'Zugelassen sind '+next.allowed_hosts.join(', ')+'.':'Derzeit ist kein Ziel freigegeben.'));
    const credentials=grid(server);
    const username=field(credentials,'Benutzername',draft,'username','text',[],()=>{password.value='';});
    function secret(p,label,name){
      const f=field(p,label,draft,name,'password');
      f.placeholder=settings[name]?'Gespeichert · leer lassen zum Behalten':'Noch nicht hinterlegt';
      return f;
    }
    const password=secret(credentials,'Passwort','password');
    const token=secret(credentials,'ntfy-Zugriffstoken','token');
    const tip=help(server,'Lass gespeicherte Zugangsdaten leer, um sie zu behalten. Nach einem Wechsel des Servers oder Benutzers bitte neu eingeben.');
    function showCredentials(){
      const basic=auth.value==='basic';
      username.parentElement.hidden=password.parentElement.hidden=!basic;
      token.parentElement.hidden=auth.value!=='token';
      credentials.hidden=tip.hidden=auth.value==='none';
      if(!basic)password.value='';
      if(auth.value!=='token')token.value='';
    }
    showCredentials();
    create(server,'h3','Ruhezeit');
    const quiet=grid(server);
    field(quiet,'Beginn',draft,'quiet_start','time');
    field(quiet,'Ende',draft,'quiet_end','time');
    field(quiet,'Zeitzone',draft,'zone');
    help(server,'Die Ruhezeit gilt für Priorität 1 bis 3. Für eine durchgehende Zustellung beide Uhrzeiten leer lassen.');
    create(server,'h3','GitHub');
    const git=grid(server);
    const github=secret(git,'GitHub-Token (optional)','github_token');
    if(settings.github_token)field(git,'Gespeicherten GitHub-Token entfernen',draft,'clear_github','checkbox',[],checked=>{
      github.disabled=checked;if(checked)github.value='';
      else delete draft.clear_github;
    });
    const categories=sections.categories.section;
    help(categories,'Jede Kategorie ordnet Meldungen einem ntfy-Thema zu. Verwende private Themen mit eingeschränktem Lesezugriff.');
    const addCategory=button(categories,'Kategorie hinzufügen',()=>{
      if(draft.categories.length>=48)return;
      const item={id:id('kanal'),name:'',topic:'',enabled:true,priority:0,tags:''};
      draft.categories.push(item);drawLists(item.id);
    });
    const categoryRows=create(categories,'div');
    const watches=sections.watches.section;
    help(watches,'Ein Probelauf prüft die gespeicherte Quelle ohne Versand. Die Hostprüfungen benötigen eine Freigabe am Server.');
    const addWatch=button(watches,'Prüfung hinzufügen',()=>{
      if(draft.watches.length>=maxWatches||!draft.categories.length)return;
      const kind=kinds[0][0];
      const item={id:id('pruefung'),kind,category:draft.categories[0].id,enabled:true,
        minutes:Math.max(5,floor(kind)),start:'',...defaults(kind)};
      draft.watches.push(item);drawLists(item.id);
    });
    const filter=grid(watches);
    const search=create(create(filter,'label','Prüfungen suchen'),'input');search.type='search';
    search.placeholder='Quelle, Kategorie, Image oder Tag';
    const selection=create(create(filter,'label','Status'),'select');
    options(selection,[['all','Alle'],['enabled','Aktiviert'],['paused','Pausiert'],['error','Mit Fehlern']],'all');
    const counter=help(watches,'');
    const watchRows=create(watches,'div');
    function filterRows(clear=false){
      if(clear){selection.value='all';search.value='';}
      const q=search.value.toLowerCase().trim();
      const nodes=watchRows.querySelectorAll('details[data-record]');
      let visible=0;
      nodes.forEach((node,i)=>{
        const item=draft.watches[i];
        node.hidden=!node.firstChild.textContent.toLowerCase().includes(q)||
          (selection.value==='enabled'&&!item.enabled)||(selection.value==='paused'&&item.enabled)||
          (selection.value==='error'&&!status[item.id]?.error);
        if(!node.hidden)visible++;
      });
      counter.textContent=visible+' von '+draft.watches.length+' Prüfungen';
      filter.hidden=counter.hidden=!draft.watches.length;
    }
    search.oninput=selection.onchange=()=>filterRows();
    function defaults(kind){
      return {target:'',tag:kind==='image'?'latest':['github','tags'].includes(kind)?'*':'',
        prerelease:false,stable:false,minimum:kind==='https'?14:kind==='kopia'?48:10,include:[],exclude:[]};
    }
    function entry(parent,item){
      const d=create(parent,'details','','record');
      d.dataset.record=item.id;
      d.open=expanded.has(item.id);
      const heading=create(d,'summary');
      d.sync=()=>{const text=item.kind?
        [next.kinds[item.kind],item.target,item.tag,categoryName(item.category),item.minutes+' Min.',item.start?'ab '+item.start+' Uhr':'',item.enabled?'':'Pausiert',
          draft.mode==='selective'?(item.send===true?'Versand freigegeben':'Nur beobachten'):'',
          status[item.id]?.error?'Fehler':status[item.id]?.pending?'Prüfung läuft':''].filter(Boolean).join(' · ')
        :[item.name||'Neue Kategorie',item.topic,item.enabled?'':'Pausiert'].filter(Boolean).join(' · ');
        if(text!==heading.textContent)heading.textContent=text;
        if(d.permission)d.permission.hidden=draft.mode!=='selective';
      };
      d.sync();
      return d;
    }
    function removeButton(bar,item,type){
      const category=type==='Kategorie';
      button(bar,type+' entfernen',async()=>{
        if(category&&draft.watches.some(w=>w.category===item.id||w.health_category===item.id)){
          message('Diese Kategorie ist noch zugeordnet. Weise den zugehörigen Prüfungen zuerst eine andere Kategorie zu.',true);
          return;
        }
        if(!await confirm(type+' entfernen?',(item.name||next.kinds[item.kind])+' wird beim Speichern aus der Konfiguration entfernt.','Entfernen')||!active()||!bar.isConnected)return;
        const items=category?draft.categories:draft.watches;
        const i=items.indexOf(item);
        if(i>=0){items.splice(i,1);drawLists();}
      });
    }
    function categoryRow(item){
      const row=entry(categoryRows,item),fields=grid(row);
      field(fields,'Name',item,'name','text',[],syncCategories);
      field(fields,'ntfy-Thema',item,'topic');
      field(fields,'Priorität',item,'priority','select',['Vorgabe der Quelle','1 · Minimal','2 · Niedrig','3 · Normal','4 · Hoch','5 · Dringend'].map((v,i)=>[i,v]),v=>item.priority=Number(v));
      field(fields,'Tags (mit Komma trennen)',item,'tags').placeholder='bell, warning';
      field(fields,'Kategorie aktiviert',item,'enabled','checkbox');
      field(fields,'Nur schreiben, ohne Kontrollabruf und Testmeldungen',item,'write_only','checkbox');
      help(row,'Kennung · '+item.id);
      const bar=actions(row);
      const verify=field(fields,'Für den Test die gespeicherte Nachricht nachlesen',{verify_test:!!draft.verify_cache},'verify_test','checkbox');
      const test=button(bar,'Testnachricht senden',()=>send('test',{id:item.id,...(verify.checked?{verify_cache:true}:{}),
        ...(draft.mode==='observe'?{one_shot:true}:{})},
        ['Testnachricht senden?',draft.url+' · '+item.topic+'\nAlle Abonnenten dieses Themas erhalten eine echte Nachricht, auch während der Ruhezeit. '+
          (draft.mode==='observe'?'Der automatische Versand bleibt aus. ':'')+'Den Prüfcode anschließend unter „Versand und Verlauf“ eingeben.','Jetzt senden']));
      test.dataset.stored='test';
      removeButton(bar,item,'Kategorie');
      const info=help(row,'');
      row.updateTest=changed=>{
        const once=draft.mode==='observe'&&draft.auth!=='none'&&verify.checked;
        verify.disabled=!!item.write_only;
        if(item.write_only)verify.checked=false;
        test.disabled=!!item.write_only||changed||(!canSend(draft.mode)&&!once)||!item.enabled;
        info.textContent=item.write_only?'Nur Schreibzugriff. Kein Testversand oder Kontrollabruf.':
          changed?'Für den Testversand zuerst speichern.':!item.enabled?'Kategorie deaktiviert.':
          draft.mode==='observe'?'Einmaliger Test im Beobachtungsmodus mit gespeicherter Anmeldung und aktivierter Leseprüfung möglich.':
          test.disabled?'Testversand ist ausgeschaltet.':'Der Test wird sofort gesendet, auch in der Ruhezeit.';
      };
    }
    function syncCategories(){
      for(const select of watchRows.querySelectorAll('select[name=category]')){
        options(select,draft.categories.map(c=>[c.id,c.name||c.id]),select.value);
      }
    }
    const examples={docker:'Containername oder Projekt/Dienst',systemd:'Unit, z. B. cron.service',debian:'Paketname oder reboot-required',
      nextcloud:'App-ID',disk:'system',storage:'Speicherbezeichnung oder kernel',kopia:'Kopia-Quelle',sabnzbd:'SABnzbd-Kategorie',books:'Meldungsstufe (critical, recovered, daily, weekly, info, warning)'};
    function filters(parent,item,available){
      help(parent,'Leere Einschlussliste berücksichtigt alle Einträge. '+(examples[item.kind]||'Name')+' eingeben, mehrere mit Komma trennen.');
      if(!available.length)help(parent,'Nach einem erfolgreichen Probelauf stehen erkannte Einträge zur Auswahl.');
      const columns=grid(parent);
      for(const [key,title] of [['include','Einschließen'],['exclude','Ausschließen']]){
        const col=create(columns,'div');
        const text=field(col,title,{[key]:item[key].join(', ')},key);
        let pick;
        text.onchange=text.oninput=()=>{
          item[key]=list(text.value);
          if(pick)for(const option of pick.options)option.selected=item[key].includes(option.value);
          update();
        };
        if(!available.length)continue;
        pick=create(create(col,'label',title+' · Mehrfachauswahl'),'select');
        pick.multiple=true;pick.size=Math.max(2,Math.min(6,available.length));
        for(const value of available){
          const option=create(pick,'option',value);option.value=value;
          option.selected=item[key].includes(value);
        }
        pick.onchange=()=>{
          const selected=[...pick.selectedOptions].map(o=>o.value);
          item[key]=[...item[key].filter(s=>!available.includes(s)),...selected];
          text.value=item[key].join(', ');
          update();
        };
      }
    }
    function imageChoices(parent,item,images){
      // Only public, explicitly tagged images reported by the host. No inferred registries or digests.
      const pending=new Map();
      for(const {image,name} of images){
        if(typeof image!=='string')continue;
        const match=/^((?:docker\.io|ghcr\.io)\/[a-z0-9_.-]+(?:\/[a-z0-9_.-]+)+):([a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127})$/.exec(image);
        if(!match||draft.watches.some(w=>w.kind==='image'&&w.target===match[1]&&w.tag===match[2]))continue;
        if(!pending.has(image))pending.set(image,{target:match[1],tag:match[2],names:new Set()});
        pending.get(image).names.add(name);
      }
      const area=create(parent,'details');
      create(area,'summary','Weitere Image-Prüfungen aus Docker · '+pending.size);
      if(!pending.size){help(area,'Keine weiteren öffentlichen Images mit festem Tag verfügbar.');return;}
      help(area,'Wähle die öffentlichen Images für eigene Prüfungen aus. Sie übernehmen Kategorie und Aktivierung dieser Quelle und werden alle sechs Stunden geprüft. Bei Versionstags sind Hinweise zu neueren stabilen Versionen derselben Variante vorausgewählt.');
      const criteria=grid(area);
      const find=create(create(criteria,'label','Images oder Container filtern'),'input');find.type='search';
      const batchStart=create(create(criteria,'label','Startzeit für die Auswahl'),'input');
      batchStart.type='time';batchStart.name='image_start';batchStart.step=60;batchStart.value='00:25';
      help(area,'Leer lassen für einen sofortigen Start. Anschließend lässt sich die Uhrzeit für jedes Image einzeln anpassen.');
      const bar=actions(area);
      const picks=[];
      const count=help(area,'');
      const list=create(area,'div','','service26-review');
      const refresh=()=>{
        let total=0;
        for(const pick of picks){
          pick.input.parentElement.hidden=!pick.input.parentElement.textContent.toLowerCase().includes(find.value.toLowerCase().trim());
          if(pick.input.checked)total++;
        }
        count.textContent=total+' von '+pending.size+' ausgewählt';
      };
      find.oninput=refresh;
      button(bar,'Alle sichtbaren auswählen',()=>{for(const p of picks)if(!p.input.parentElement.hidden)p.input.checked=true;refresh();});
      button(bar,'Auswahl aufheben',()=>{for(const p of picks)p.input.checked=false;refresh();});
      for(const [image,choice] of pending){
        const label=create(list,'label',image+' · '+[...choice.names].join(', '),'checkbox-label');
        const input=create(label,'input');input.type='checkbox';label.prepend(input);
        input.onchange=refresh;
        picks.push({input,choice});
      }
      refresh();
      button(area,'Auswahl als Prüfungen übernehmen',()=>{
        if(batchStart.value&&!/^([01]\d|2[0-3]):[0-5]\d$/.test(batchStart.value))
          return message('Bitte die Startzeit in Stunden und Minuten ohne Sekunden eingeben.',true);
        const selected=picks.filter(p=>p.input.checked);
        if(!selected.length)return message('Bitte mindestens ein Image auswählen.',true);
        if(draft.watches.length+selected.length>maxWatches)return message('Es sind höchstens '+maxWatches+' Prüfungen möglich. Bitte die Auswahl verkleinern.',true);
        let first;
        for(const {choice} of selected){
          const key=id('pruefung');
          first??=key;
          draft.watches.push({...defaults('image'),id:key,kind:'image',category:item.category,enabled:item.enabled,minutes:360,
            target:choice.target,tag:choice.tag,stable:versionTag(choice.tag),start:batchStart.value});
        }
        drawLists(first);
        message((selected.length===1?'Eine Image-Prüfung':selected.length+' Image-Prüfungen')+' vorbereitet. Vor der Übernahme prüfen und speichern.');
      });
    }
    function watchRow(item){
      const row=entry(watchRows,item);
      // Large Docker inventories often include hundreds of entries. Build closed editors on demand.
      const show=()=>{
        if(!row.build)return;
        delete row.build;
        buildWatch(row,item);
        update();
      };
      if(row.open||draft.watches.length<=24)buildWatch(row,item);
      else{
        row.build=show;
        row.ontoggle=()=>{if(row.open&&row.isConnected)show();};
      }
    }
    function buildWatch(row,item){
      const original=next.config.watches.find(w=>w.id===item.id);
      const result=status[item.id];
      const info=create(row,'div'),fields=grid(row);
      function resetPermission(){
        delete item.send;
        permission.checked=false;
      }
      field(fields,'Quelle',item,'kind','select',kinds,kind=>{
        resetPermission();
        delete item.hibiscus_reference;
        delete item.health_category;
        delete item.local_sab;
        delete item.auto_cleanup;
        Object.assign(item,defaults(kind));
        item.minutes=kind==='inventory'?360:Math.max(floor(kind),item.minutes||1);
        minutes.value=item.minutes;
        configure();
      });
      field(fields,'Kategorie',item,'category','select',draft.categories.map(c=>[c.id,c.name||c.id]),resetPermission);
      const minutes=field(fields,'Intervall in Minuten',item,'minutes','number',[],()=>cycle());
      minutes.max=10080;
      const start=field(fields,'Startzeit (optional)',item,'start','time');
      start.step=60;
      field(fields,'Prüfung aktiviert',item,'enabled','checkbox');
      const permission=field(fields,'Automatischen Versand freigeben',item,'send','checkbox',[],v=>{
        if(!v)delete item.send;
      });
      row.permission=permission.parentElement;
      row.permission.hidden=draft.mode!=='selective';
      const schedule=help(row,'');
      function cycle(){
        start.disabled=!daily(item.minutes);
        if(start.disabled)start.value=item.start='';
        schedule.textContent=start.disabled?
          'Startzeit entfällt. Wähle dafür ein Intervall, das 1.440 Minuten ohne Rest teilt, etwa 60, 360 oder 1.440 Minuten.':
          'Startzeit in der eingestellten Zeitzone. Leer lassen, um sofort zu beginnen.';
      }
      const extra=create(row,'div');
      function configure(){
        const k=item.kind;
        minutes.min=floor(k);
        cycle();
        info.replaceChildren();extra.replaceChildren();
        const matches=original?.kind===k;
        if(!matches||!result)help(info,'Noch kein Ergebnis.');
        else{
          if(result.pending)help(info,'Die Hostprüfung läuft. Warte kurz und klicke dann auf „Probelauf erneut prüfen“. Es wird keine Nachricht versendet.');
          if(result.error)create(info,'p',result.error,'notice error');
          if(result.summary)create(info,'p',result.summary);
          if(k==='inventory'&&result.retry_at&&result.retry_at+900<=result.next){
            help(info,'Zuletzt '+date(result.last)+' · Nächste Wiederholung ab '+date(result.retry_at)+' · Regulär '+date(result.next));
          }else help(info,'Zuletzt '+date(result.last)+' · Nächste Prüfung '+date(result.next));
        }
        const spec=grid(extra);
        if(['docker','systemd','kopia'].includes(k)){
          const automatic={auto_cleanup:item.auto_cleanup!==false};
          field(spec,'Veraltete Überwachungseinträge automatisch bereinigen',automatic,'auto_cleanup','checkbox',[],on=>{
            if(on)delete item.auto_cleanup;
            else item.auto_cleanup=false;
          });
          help(extra,'Betrifft nur die Überwachung. Sicherungen, Dienste und Container bleiben erhalten. Bei neuer Aktivität prüft Books & Audio den Eintrag wieder.');
          const archived=matches&&(k==='kopia'?result?.retired_backups:result?.retired61);
          if(archived?.length){
            const detail=create(extra,'details');
            create(detail,'summary','Aus der aktiven Prüfung genommen ('+archived.length+')');
            for(const x of archived){
              const evidence=[x.name,x.reason,date(x.at)];
              if(x.last)evidence.push('Letzte Sicherung '+date(x.last));
              create(detail,'p',evidence.join(' · '));
            }
          }
        }
        if(k==='github'||k==='tags'){
          field(spec,'GitHub-Projekt',item,'target','text',[],resetPermission).placeholder='inhaber/repository';
          field(spec,'Tag-Muster',item,'tag','text',[],resetPermission).placeholder='v2.*';
          if(k==='github')field(spec,'Vorabversionen einschließen',item,'prerelease','checkbox');
          help(extra,'Für alle Tags * eintragen. Das Projekt ohne https://github.com/ angeben.');
        }else if(k==='image'){
          field(spec,'Container-Image',item,'target','text',[],resetPermission).placeholder='docker.io/library/python';
          field(spec,'Fester Tag',item,'tag','text',[],tag=>{
            resetPermission();
            stable.checked=item.stable=versionTag(tag);
            stable.disabled=!item.stable;
          }).placeholder='latest';
          const stable=field(spec,'Auch neuere stabile Versionen mit gleichem Tag-Zusatz melden',item,'stable','checkbox');
          stable.disabled=!versionTag(item.tag);
          help(extra,'Öffentliches Image auf Docker Hub oder ghcr.io. Name und Tag getrennt eingeben. Der Versionsvergleich ist bei Tags wie v2.1.0 oder 3.13-alpine möglich.');
        }else if(k==='inventory'){
          help(extra,'Übernimmt automatisch den Bestand aktiver Docker-Prüfungen samt deren Filtern. Der Probelauf zeigt den Bestand. Die automatische Prüfung fragt die Registrys schrittweise ab und behält nach einem Neustart ihren Fortschritt.');
          help(extra,'Bei Fehlern wiederholt Books & Audio nur die betroffene Manifest- oder Versionsprüfung. Die Wartezeit steigt von 15 Minuten auf bis zu 6 Stunden. Längere Anbieterpausen gelten weiterhin. Kurz vor dem nächsten regulären Lauf entfällt der Zusatzversuch.');
          const reference=field(spec,'Hibiscus-Referenz (optional)',item,'hibiscus_reference','text',[],value=>{
            if(!value)delete item.hibiscus_reference;
            resetPermission();
          });
          reference.placeholder='2.12.4@sha256:…';
          reference.pattern=hibiscusReference.source;
          help(extra,'Nur für ghcr.io/volschin/hibiscus-server. Trage den geprüften Tag und den Manifest-Digest des Images ein. Mit dieser Referenz vergleicht Books & Audio den Digest lokal und prüft die Anwendungsversion beim Hersteller. Der öffentliche Registry-Abruf entfällt für dieses Image.');
          help(extra,'Für stabile Immich-Versionen prüft Books & Audio die offizielle GitHub-Veröffentlichung und das zugehörige Image in der Registry.');
          if(!draft.watches.some(w=>w.kind==='docker'&&w.enabled&&draft.categories.some(c=>c.id===w.category&&c.enabled)))
            create(extra,'p','Zuerst eine Docker-Prüfung in einer aktiven Kategorie einschalten.','notice error');
          if(matches&&result?.inventory?.length)inventory(extra,result);
        }else if(k==='https'){
          field(spec,'HTTPS-Adresse',item,'target','url',[],resetPermission).placeholder='https://cloud.example.org';
          const days=field(spec,'Mindestens gültig in Tagen',item,'minimum','number');
          days.min=1;days.max=90;
          help(extra,'Der Server prüft die verbleibende Gültigkeit des TLS-Zertifikats. Den Zielhost zuerst über BA35_HTTPS_HOSTS freigeben.');
          if(Array.isArray(next.https_hosts))help(extra,next.https_hosts.length?'Freigegebene Prüfziele · '+next.https_hosts.join(', '):'Derzeit sind keine Prüfziele freigegeben.');
        }else{
          if(k==='kopia'||k==='sabnzbd'){
            field(spec,'Ersten Abruffehler und Entwarnung melden an',item,'health_category','select',
              [['','Standard · nach zwei Fehlern in der Hauptkategorie'],...draft.categories.map(c=>[c.id,c.name||c.id])],v=>{
                if(!v)delete item.health_category;
                resetPermission();
              });
            help(extra,'Die gewählte Kategorie erhält den ersten fehlgeschlagenen Abruf und eine einmalige Entwarnung. Einzelne Aufträge und Sicherungen bleiben in der Hauptkategorie.');
            if(k==='sabnzbd'){
              field(spec,'Verlauf aussetzen, wenn Docker den lokalen Container sabnzbd als gestoppt bestätigt',item,'local_sab','checkbox',[],v=>{
                if(!v)delete item.local_sab;
                resetPermission();
              });
              help(extra,'Nur für den lokalen Container mit diesem Namen aktivieren. Docker überwacht seinen Zustand weiterhin.');
            }
          }
          if(k==='kopia'){
            const maxAge=field(spec,'Maximales Sicherungsalter in Stunden',item,'minimum','number');
            maxAge.min=1;maxAge.max=720;
            if(matches&&result?.backups?.length){
              const details=create(extra,'details');
              create(details,'summary','Letzte vollständige Sicherung je Quelle');
              for(const x of result.backups){
                create(details,'p',[x.name,x.expected?'Festgelegt':'Zusätzlich erkannt',
                  x.last?date(x.last):'Kein erfolgreicher Stand',x.overdue?'Überfällig':'Aktuell'].join(' · '),
                  x.overdue?'notice error':'');
              }
            }
          }
          if(k==='disk'){
            const min=field(spec,'Freier Speicherplatz in %',item,'minimum','number');
            min.min=1;min.max=95;
            help(extra,'Bei Unterschreitung meldet der Host knappen Speicherplatz auf dem Laufwerk von /var/lib.');
          }
          if(['sabnzbd','kopia'].includes(k))help(extra,'Diese Prüfung ist optional und benötigt die Freigabe und Einrichtung auf dem Host.');
          filters(extra,item,matches?result?.available||[]:[]);
          if(k==='docker'&&matches&&result?.images?.length)imageChoices(extra,item,result.images);
        }
      }
      configure();
      help(row,'Kennung · '+item.id);
      const bar=actions(row);
      const check=button(bar,result?.pending?'Probelauf erneut prüfen':'Probelauf ohne Versand',()=>send('check',{id:item.id}));
      check.dataset.stored='check';
      removeButton(bar,item,'Prüfung');
    }
    function inventory(parent,result){
      const rows=result.inventory;
      const section=create(parent,'details','','record');
      create(section,'summary','Image-Bestand · '+rows.length+' Einträge'+(result.more?' · Prüfung läuft':''));
      const controls=grid(section);
      const search=create(create(controls,'label','Image oder Container suchen'),'input');
      search.type='search';
      const state=create(create(controls,'label','Prüfstatus'),'select');
      const counts=new Map();
      for(const row of rows)counts.set(row.state,(counts.get(row.state)||0)+1);
      options(state,[['','Alle'],...[...counts].map(([key,n])=>[key,key+' ('+n+')'])],'');
      const counter=help(section,'');
      counter.setAttribute('role','status');
      const table=create(create(section,'div','','table-scroll'),'table','','book-table');
      const head=create(create(table,'thead'),'tr');
      for(const title of ['Image und Plattform','Container','Ergebnis','Letzter Abruf'])create(head,'th',title).scope='col';
      const body=create(table,'tbody');
      const more=button(actions(section),'Weitere Images anzeigen',()=>draw(limit+25));
      let limit=25;
      function draw(max=25){
        limit=max;
        const term=search.value.trim().toLowerCase();
        const matches=rows.filter(r=>(!state.value||r.state===state.value)&&
          [r.image,r.platform,r.detail,...r.containers].join(' ').toLowerCase().includes(term));
        body.replaceChildren();
        for(const row of matches.slice(0,limit)){
          const tr=create(body,'tr');
          const ref=create(tr,'td',row.image);ref.style.overflowWrap='anywhere';
          if(row.platform)help(ref,row.platform);
          create(tr,'td',row.containers.map(n=>n+(row.inactive?.includes(n)?' (inaktiv)':'')).join(', '));
          const outcome=create(tr,'td',row.state);
          if(row.detail)help(outcome,row.detail);
          for(const retry of row.retries||[]){
            const regular=!result.more&&result.next&&retry.at+900>result.next;
            const when=regular?'Mit dem regulären Lauf':'Wiederholung ab '+date(retry.at);
            help(outcome,retry.check+' · '+retry.failures+' Fehlversuch'+(retry.failures===1?'':'e')+' · '+when);
          }
          create(tr,'td',date(row.last));
        }
        more.hidden=limit>=matches.length;
        counter.textContent=Math.min(limit,matches.length)+' von '+matches.length+' Treffern';
      }
      state.onchange=search.oninput=()=>draw();
      draw();
    }
    function drawLists(open){
      for(const node of view.querySelectorAll('details[data-record]')){
        if(node.open)expanded.add(node.dataset.record);else expanded.delete(node.dataset.record);
      }
      if(open)expanded.add(open);
      categoryRows.replaceChildren();watchRows.replaceChildren();
      addCategory.disabled=draft.categories.length>=48;
      addWatch.disabled=draft.watches.length>=maxWatches||!draft.categories.length||!kinds.length;
      if(!draft.categories.length)help(categoryRows,'Lege eine Kategorie an, bevor du Prüfungen einrichtest.');
      if(!draft.categories.length)help(watchRows,'Lege zuerst unter „Kategorien“ ein ntfy-Thema an.');
      else if(!draft.watches.length)help(watchRows,'Noch keine Prüfungen eingerichtet.');
      draft.categories.forEach(categoryRow);
      draft.watches.forEach(watchRow);
      filterRows(!!open);
      update();
      if(open){
        const row=[...view.querySelectorAll('details[data-record]')].find(el=>el.dataset.record===open);
        row?.querySelector('input,select')?.focus();
      }
    }
    const delivery=sections.queue.section;
    create(delivery,'h3','Warteschlange');
    if(next.backlog)help(delivery,'Zusätzlich dauerhaft vorgemerkt · '+next.backlog);
    if(!next.queue.length&&!next.backlog)help(delivery,'Es stehen keine Meldungen aus.');
    for(const entry of next.queue){
      const row=create(delivery,'article','','record');
      create(row,'h3',entry.title);
      create(row,'span',states[entry.state]||entry.state,'badge '+(['unknown','failed'].includes(entry.state)?'bad':'warning'));
      help(row,categoryName(entry.category)+' · Versuche '+entry.attempts+(entry.next?' · Nächster Versuch '+date(entry.next):''));
      if(entry.state==='sending')continue;
      const bar=actions(row);
      if(['failed','unknown'].includes(entry.state)){
        const uncertain=entry.state==='unknown';
        if(uncertain)help(row,'Die Zustellung konnte nicht bestätigt werden. Ein weiterer Versuch kann dieselbe Nachricht zweimal zustellen.');
        const retry=button(bar,'Erneut versuchen',()=>send('retry',{id:entry.id},['Zustellung erneut versuchen?',entry.title+
          (uncertain?'\nDiese Nachricht könnte bereits zugestellt worden sein.':'')+'\nDer erneute Versuch kann eine echte Nachricht auslösen.','Erneut versuchen']));
        retry.dataset.stored='retry';
      }
      button(bar,'Nachricht verwerfen',()=>send('dismiss',{id:entry.id},['Nachricht verwerfen?',entry.title+' wird aus der Warteschlange entfernt.','Verwerfen'])).dataset.stored='dismiss';
    }
    create(delivery,'h3','Verlauf');
    if(!next.history.length)help(delivery,'Bisher keine Einträge.');
    help(delivery,'Die ntfy-ID belegt die Annahme durch den Server. Der Leseabruf prüft den gespeicherten Eintrag. Den Empfang auf einem Gerät bestätigt bei Testnachrichten erst der eingegebene Prüfcode.');
    const history=create(delivery,'div');
    let shown=0;
    const more=button(delivery,'Weitere Einträge anzeigen',()=>showHistory());
    const sorted=[...next.history].sort((a,b)=>b.at-a.at);
    function showHistory(){
      for(const entry of sorted.slice(shown,shown+20)){
        const row=create(history,'div','','record');
        create(row,'strong',entry.title);
        help(row,date(entry.at)+' · '+categoryName(entry.category)+' · '+(states[entry.state]||entry.state));
        const receipt=entry.receipt;
        if(receipt){
          const cache={confirmed:'Im ntfy-Speicher bestätigt',unconfirmed:'Im Speicher nicht bestätigt',unchecked:'Leseprüfung aus'};
          create(row,'p','Von ntfy angenommen · '+receipt.topic+' · '+date(receipt.time));
          help(row,'ntfy-ID '+receipt.id+' · '+(cache[receipt.cache]||'Kein Leseergebnis'));
          if(entry.watch)help(row,'Prüfung '+entry.watch+' · Auftrag '+entry.delivery_id);
          if(receipt.device_at)create(row,'p','Empfang per Prüfcode bestätigt · '+date(receipt.device_at),'badge good');
          else if(receipt.device_until){
            if(receipt.device_until<=Date.now()/1000||!receipt.device_tries_left)help(row,'Die Codeprüfung ist abgelaufen.');
            else{
              const line=actions(row);
              const code=create(create(line,'label','Prüfcode aus der Testmeldung'),'input');
              code.type='password';code.name='receipt_code';code.autocomplete='off';code.maxLength=12;
              button(line,'Empfang bestätigen',()=>{
                const value=code.value.trim();
                if(!/^[a-f0-9]{12}$/i.test(value)){message('Bitte die zwölf Zeichen des Prüfcodes eingeben.',true);return;}
                code.value='';
                return send('confirm_receipt',{id:receipt.id,code:value});
              }).dataset.stored='confirm_receipt';
              help(row,'Gültig bis '+date(receipt.device_until)+' · Verbleibende Versuche '+receipt.device_tries_left);
            }
          }
        }else if(['sent','test'].includes(entry.state))help(row,'Kein ntfy-Beleg gespeichert.');
        ++shown;
      }
      more.hidden=shown>=sorted.length;
    }
    showHistory();
    function invalid(section,item,name,reason){
      navigate(section);
      if(section==='watches')filterRows(true);
      const panel=sections[section].section;
      const row=item?[...panel.querySelectorAll('details')].find(e=>e.dataset.record===item.id):panel;
      if(item){row.open=true;row.build?.();}
      message(reason,true);
      row.querySelector('[name="'+name+'"]')?.focus();
    }
    function https(value){
      try{
        if(!/^https:\/\//i.test(value)||/[?#\\\s]/.test(value))return null;
        const u=new URL(value);
        if(u.port==='0')return null;
        return u.protocol==='https:'&&u.hostname&&!u.username&&!u.password&&!u.search&&!u.hash?u:null;
      }catch{return null;}
    }
    function saveDraft(){
      const fail=(key,reason)=>invalid('server',null,key,reason);
      const c=draft,s=next.config;
      const url=https(c.url);
      if((canSend(c.mode)||c.auth!=='none'||c.url)&&!url)
        return fail('url','Bitte eine HTTPS-Adresse ohne Zugangsdaten, Abfrage oder Fragment eingeben.');
      if(url&&url.pathname!=='/')return fail('url','Bitte nur den Ursprung des ntfy-Servers ohne Pfad angeben.');
      if(url&&!next.allowed_hosts?.some(host=>url.hostname.replace(/^\[|\]$/g,'')===host.toLowerCase()))
        return fail('url','Der Zielhost muss in BA22_NOTIFY_HOSTS freigegeben sein.');
      const same=c.url===s.url&&c.auth===s.auth;
      if(c.auth==='basic'){
        if(!c.username.trim()||c.username.includes(':'))return fail('username','Bitte einen Benutzernamen eingeben.');
        if(!password.value&&!(same&&c.username===s.username&&settings.password))return fail('password','Für diesen Server und Benutzer ein Passwort eingeben.');
      }
      if(c.auth==='token'&&!token.value&&!(same&&settings.token))return fail('token','Für diesen Server einen Zugriffstoken eingeben.');
      if((!c.quiet_start)!==(!c.quiet_end)||c.quiet_start&&c.quiet_start===c.quiet_end)
        return fail('quiet_start','Für die Ruhezeit zwei verschiedene Uhrzeiten eintragen oder beide Felder leeren.');
      try{new Intl.DateTimeFormat('de-DE',{timeZone:c.zone});}catch{return fail('zone','Bitte eine gültige Zeitzone eingeben, z. B. Europe/Berlin.');}
      const topics=new Set();
      for(const item of c.categories){
        if(topics.has(item.topic))return invalid('categories',item,'topic','Dieses Thema ist bereits einer anderen Kategorie zugeordnet.');
        topics.add(item.topic);
        const tags=item.tags.split(',').map(s=>s.trim()).filter(Boolean);
        if(tags.length>12||tags.some(s=>s.length>48)||item.tags.length>256)
          return invalid('categories',item,'tags','Höchstens zwölf Tags mit je 48 Zeichen und insgesamt 256 Zeichen verwenden.');
        if(!item.name.trim())return invalid('categories',item,'name','Jede Kategorie braucht einen Namen.');
        if(['app','settings','docs','static','file','v1','config','config.js','account','pricing','signup','login'].includes(item.topic.toLowerCase()))return invalid('categories',item,'topic','Dieses Thema ist für ntfy reserviert. Bitte ein anderes wählen.');
        if(!/^[a-zA-Z0-9_-]{1,64}$/.test(item.topic))return invalid('categories',item,'topic','Ein Thema braucht 1 bis 64 Buchstaben (A–Z, a–z), Ziffern, Bindestriche oder Unterstriche.');
      }
      for(const item of c.watches){
        const issue=(name,reason)=>invalid('watches',item,name,reason);
        if(!c.categories.some(x=>x.id===item.category))return issue('category','Bitte eine Kategorie zuordnen.');
        if(item.include.some(name=>item.exclude.includes(name)))return issue('include','Denselben Namen nicht gleichzeitig ein- und ausschließen.');
        const min=floor(item.kind);
        if(!Number.isInteger(item.minutes)||item.minutes<min||item.minutes>10080)
          return issue('minutes','Hier sind Intervalle zwischen '+min+' und 10.080 ganzen Minuten möglich.');
        if(item.start&&(!daily(item.minutes)||!/^([01]\d|2[0-3]):[0-5]\d$/.test(item.start)))
          return issue('start','Bitte die Startzeit in Stunden und Minuten ohne Sekunden eingeben.');
        if(['github','tags'].includes(item.kind)&&!/^[a-zA-Z0-9-]+\/[a-zA-Z0-9_.-]+$/.test(item.target))
          return issue('target','Bitte Inhaber/Repository ohne GitHub-Adresse eingeben.');
        if(item.kind==='image'){
          if(!item.target||/[:@\s]/.test(item.target))return issue('target','Bitte den Image-Namen ohne URL, Tag oder Digest angeben.');
          if(!/^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$/.test(item.tag))return issue('tag','Einen festen Image-Tag ohne Platzhalter angeben.');
        }
        if(item.kind==='inventory'&&item.hibiscus_reference&&!hibiscusReference.test(item.hibiscus_reference))
          return issue('hibiscus_reference','Hibiscus-Referenz im Format 2.12.4@sha256:… eingeben. Jede der drei Zahlen benötigt 1 bis 6 Stellen ohne führende Nullen. Der Digest muss genau 64 Zeichen aus 0–9 und a–f enthalten.');
        if(item.kind==='https'){
          const endpoint=https(item.target);
          if(!endpoint)return issue('target','Bitte eine HTTPS-Adresse ohne Zugangsdaten, Abfrage oder Fragment eingeben.');
          if(next.https_hosts&&!next.https_hosts.includes(endpoint.hostname.replace(/^\[|\]$/g,'')))
            return issue('target','Der Zielhost muss in BA35_HTTPS_HOSTS freigegeben sein.');
        }
        if(['disk','https','kopia'].includes(item.kind)){
          const max=item.kind==='disk'?95:item.kind==='kopia'?720:90;
          if(!Number.isInteger(item.minimum)||item.minimum<1||item.minimum>max)
            return issue('minimum','Bitte einen ganzzahligen Mindestwert zwischen 1 und '+max+' eintragen.');
        }
      }
      const payload={...c,username:c.auth==='basic'?c.username:'',password:c.auth==='basic'?password.value:'',
        token:c.auth==='token'?token.value:'',github_token:github.value};
      const raw=JSON.stringify({revision:saved.revision,config:payload,confirm:true});
      const size=bytes(raw);
      if(size>64000)return message('Die Einstellungen sind mit '+size.toLocaleString('de-DE')+' Byte zu groß. Maximal 64.000 Byte sind möglich. Bitte die Namenslisten kürzen oder weniger Prüfungen auswählen.',true);
      if(bytes(JSON.stringify(payload))>63000)return message('Die Konfiguration überschreitet 63.000 Byte. Bitte die Namenslisten kürzen oder weniger Prüfungen auswählen.',true);
      const warnings=[];
      if(c.mode==='live')warnings.push(c.url+'\nAktivierte Kategorien und Prüfungen können nach dem Speichern echte Meldungen versenden.');
      if(c.mode==='selective'){
        const count=c.watches.filter(w=>w.send===true&&w.enabled&&c.categories.some(x=>x.id===w.category&&x.enabled)).length;
        warnings.push(c.url+'\nAktive Prüfungen mit Versandfreigabe · '+count+'. Alle übrigen aktiven Prüfungen laufen nur zur Beobachtung weiter.');
      }
      if(c.clear_github)warnings.push('Der gespeicherte GitHub-Token wird entfernt.');
      if(s.auth!=='none'&&c.auth!==s.auth)warnings.push('Die bisherige ntfy-Anmeldung wird entfernt.');
      const outstanding=next.queue.length+(next.backlog||0);
      if(outstanding)warnings.push(canSend(c.mode)?
        'Bei geänderten Quellen, Zustellzielen oder entzogener Versandfreigabe werden betroffene ausstehende Nachrichten verworfen.':
        'Alle '+outstanding+' ausstehenden Nachrichten werden verworfen.');
      return send('save',{config:payload},warnings.length?['Änderungen speichern?',warnings.join('\n'),canSend(c.mode)?'Speichern und aktivieren':'Speichern']:null);
    }
    update=()=>{
      const changed=dirty();
      save.disabled=reset.disabled=!changed;
      note.textContent=changed?'Ungespeicherte Änderungen. Vor Probelauf und Versand speichern.':'Gespeicherter Stand';
      for(const row of view.querySelectorAll('details[data-record]')){
        row.sync();row.updateTest?.(changed);
      }
      for(const b of view.querySelectorAll('button[data-stored]')){
        if(b.dataset.stored!=='test')b.disabled=changed||(b.dataset.stored==='retry'&&!canSend(draft.mode));
      }
    };
    for(const field of secrets())field.onchange=field.oninput=update;
    drawLists();
  }
  notice=create(view,'p');
  button(view,'Erneut laden',()=>send('state'));
  await send('state');
};
