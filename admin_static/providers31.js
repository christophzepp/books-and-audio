/* Catalog sign-in is optional. No requests to music providers during rendering. */
window.BAproviders31=async function(root, call){
  'use strict';
  function el(parent,tag,text='',cls=''){
    const e=document.createElement(tag);e.className=cls;e.textContent=text;parent.append(e);return e;
  }
  const help=(p,t)=>el(p,'p',t,'help');
  const box=(label)=>{const d=el(root,'details','','podcast-settings'); el(d,'summary',label);return d;};
  const field=(p,label,type='text',value='')=>{
    const f=el(el(p,'label',label+' '),'input');f.type=type;
    if(type==='checkbox')f.defaultChecked=!!value;else if(type!=='file'&&type!=='password')f.defaultValue=value;
    f.autocomplete='off';f.spellcheck=false;return f;
  };
  const cleanup=[];
  let serial=0, busy=false, actionID=0, disposed=false;
  root._disposeProviders?.();
  root._disposeProviders=dispose;
  const visible=()=>root.isConnected&&!root.closest('[hidden], details:not([open])');
  const current=id=>!disposed&&serial===id&&visible();
  function clear(){
    ++serial;
    cleanup.splice(0).forEach(f=>f());
    for(const input of root.querySelectorAll('input'))input.value='';
    for(const code of root.querySelectorAll('[data-code33]'))code.textContent='';
    for(const link of root.querySelectorAll('a'))link.removeAttribute('href');
    root.replaceChildren();
  }
  function dispose(){
    if(disposed)return;
    disposed=true;
    clear();
    observer.disconnect();
    window.removeEventListener('pagehide',leave);
    if(root._disposeProviders===dispose)delete root._disposeProviders;
  }
  function leave(){
    if(disposed)return;
    dispose();
    if(!root.isConnected)return;
    help(root,'Die Eingaben wurden beim Verlassen gelöscht. Bereits abgeschickte Aufträge können noch laufen.');
    const reload=el(root,'button','Katalogzugänge neu laden','secondary');reload.type='button';
    reload.onclick=()=>window.BAproviders31(root,call);
  }
  const observer=new MutationObserver(()=>{if(!visible())leave();});
  for(let parent=root;parent;parent=parent.parentElement)
    observer.observe(parent,{attributes:true,attributeFilter:['hidden','open'],childList:true});
  window.addEventListener('pagehide',leave);

  function receive(parent,link,input,until){
    const info=help(parent,'Die vollständige Rücksprungadresse wird bei gleichem Ursprung automatisch übergeben. Du kannst sie auch selbst einfügen.');
    let channel,expire;
    const id=serial;
    const close=()=>{channel?.close();channel=null;};
    cleanup.push(()=>{clearTimeout(expire);close();});
    if(until){
      expire=setTimeout(()=>{
        if(!current(id))return;
        close();
        input.value='';input.disabled=true;input.dataset.expired='1';
        parent.querySelector('a')?.removeAttribute('href');
        info.textContent='Anmeldung abgelaufen. Bitte neu laden und die Anmeldung erneut starten.';
      },Math.max(0,until*1000-Date.now()));
    }
    const query=link?new URL(link).searchParams:new URLSearchParams();
    const state=query.get('state'),uri=query.get('redirect_uri');
    const limit=uri?.endsWith('/deezer33/callback')?4096:8192;
    function valid(value){
      if(!state||!uri||typeof value!=='string'||value.length>limit||!value.startsWith(uri+'?')||
          /[\s#]/.test(value)||until&&Date.now()>=until*1000)return false;
      const params=new URL(value).searchParams;
      return params.get('state')===state&&params.getAll('state').length===1&&params.getAll('code').length===1&&
        !!params.get('code')&&!params.has('error')&&!params.has('error_reason');
    }
    if(/^[a-zA-Z0-9_-]{32,100}$/.test(state||'')&&uri&&new URL(uri).origin===location.origin&&window.BroadcastChannel){
      try{channel=new BroadcastChannel('books-audio.return.'+state);}catch{}
    }
    if(channel)channel.onmessage=({data})=>{
      if(!current(id)||!channel||!input.isConnected){close();return;}
      if(data?.kind==='cancelled'&&data.path===new URL(uri).pathname){
        info.textContent='Anmeldung beim Anbieter abgebrochen. Du kannst es erneut versuchen oder diesen Vorgang abbrechen.';
        return;
      }
      if(data?.kind!=='reply'||busy||!valid(data.url))return;
      if(input.value&&input.value!==data.url){
        info.textContent='Eine Adresse ist bereits eingetragen. Prüfe sie oder füge die neue Adresse selbst ein.';
        return;
      }
      input.value=data.url;
      info.textContent='Rücksprung empfangen. Bestätige die Verbindung.';
      channel.postMessage({kind:'received'});
      close();
    };
    return ()=>{
      const value=input.value.trim();
      if(!valid(value))throw Error('Bitte die vollständige Rücksprungadresse dieses laufenden Anmeldevorgangs einfügen.');
      return {callback:value};
    };
  }
  function message(op,r){
    if(r.pair_error)return r.pair_error;
    return ({
      state:'Zugänge aktualisiert.',start:r.pairing?'Einmalcode erstellt.':'TIDAL-Anmeldung vorbereitet.',
      join:'Geräte verbunden. Jetzt die TIDAL-Anmeldung öffnen.',finish:'TIDAL-Zugang gespeichert.',
      cancel:'TIDAL-Anmeldung abgebrochen.',forget:'Zugang getrennt.',qobuz:'Qobuz-Zugang gespeichert.',
      deezer:'Deezer-Zugang geprüft und gespeichert.',deezer_check:'Deezer-Zugang bestätigt.',
      deezer_start:'Deezer-Anmeldung vorbereitet.',deezer_finish:'Deezer-Zugang gespeichert.',
      deezer_cancel:'Deezer-Anmeldung abgebrochen.',google_start:'Google-Anmeldung vorbereitet.',
      google_finish:'YouTube-Kanal verbunden.',google_cancel:'Google-Anmeldung abgebrochen.',
      google_forget:'YouTube-Kanal getrennt.',session:'Sitzungsregeln gespeichert.',
      clear_session:'Sitzungsregeln zurückgesetzt.',verify_session:'Katalogsitzung bestätigt.'
    })[op]||'';
  }
  function dirty(except){
    return [...root.querySelectorAll('input')].some(input=>!(Array.isArray(except)?except.includes(input):except?.contains(input))&&
      (input.type==='checkbox'?input.checked!==input.defaultChecked:
       input.type==='file'?input.files?.length:input.value!==input.defaultValue));
  }
  function render(s,notice=''){
    clear();busy=false;
    const id=serial;
    if(notice)el(root,'p',notice,s.pair_error?'notice error':'notice').setAttribute('role',s.pair_error?'alert':'status');
    const status=help(root,'Datenbank der Musikverwaltung · '+(s.postgres?'PostgreSQL':'SQLite'));
    status.setAttribute('role','status');
    let cancelRevision=s.revision,deviceSection,joinCode,joinButton,joinHint;
    const action=(parent,label,op,get=()=>({}),warn='',secrets=[],scope=parent)=>{
      const b=el(parent,'button',label,'secondary');b.type='button';
      let feedback;
      b.onclick=async()=>{
        if(!current(id)||!b.isConnected||busy||b.disabled)return;
        if(warn&&!window.confirm(warn))return;
        if(dirty(scope===root?null:scope)&&!window.confirm('Es gibt weitere ungespeicherte Eingaben. Diese beim Aktualisieren verwerfen?'))return;
        busy=true;
        ++actionID;
        const controls=[...root.querySelectorAll('input:not(:disabled),button:not(:disabled)')];
        controls.forEach(c=>{c.disabled=true;});
        feedback?.remove();
        feedback=help(parent,'Wird geprüft …');feedback.setAttribute('role','status');
        let values;
        try{
          values=get();
          secrets.forEach(i=>i.value='');
          const r=await call('discovery_provider31_'+op,{...values,confirm:true,revision:op==='cancel'?cancelRevision:s.revision});
          if(!current(id))return;
          render(op==='trial'?{...r,trialSettings:values}:r,message(op,r));
        }catch(e){
          if(!current(id))return;
          feedback.setAttribute('role','alert');
          const reason=typeof e?.message==='string'?e.message:'';
          const unsafe=/[?&](?:code|state|access_token)=|Bearer\s|ba_session=/i.test(reason)||
            ['callback','password','access','secret','cookie','code','email'].some(k=>values?.[k]&&reason.includes(values[k]))||
            (values?.callback&&reason.includes(new URL(values.callback).searchParams.get('code')));
          feedback.textContent=unsafe||!reason?'Die Anfrage ist fehlgeschlagen. Bitte den Verbindungsstand neu laden.':reason;
          if(['finish','google_finish','deezer_finish'].includes(op))feedback.textContent+=' Falls der Code bereits verwendet wurde, bitte neu laden und die Anmeldung erneut starten.';
        }finally{
          if(current(id)){
            busy=false;
            controls.forEach(c=>{c.disabled=!!c.dataset.expired;});
          }
        }
      };
      return b;
    };
    action(root,'Neu laden','state');
    if(s.device_code && s.pairing){
      const prompt='Warte auf die Bestätigung am zweiten Gerät …';
      const waiting=help(root,prompt);
      const hideCode=()=>{
        for(const e of root.querySelectorAll('[data-code33]')){e.hidden=true;e.textContent='';}
        if(joinCode){joinCode.value='';joinCode.disabled=true;joinCode.parentElement.hidden=true;}
        if(joinButton)joinButton.disabled=joinButton.hidden=true;
        if(joinHint)joinHint.hidden=true;
      };
      const until=s.pending_until*1000;
      let timer,closed=false;
      cleanup.push(()=>{closed=true;clearTimeout(timer);});
      const poll=async()=>{
        if(closed||!current(id)||!waiting.isConnected)return;
        if(Date.now()>=until){hideCode();waiting.textContent='Einmalcode abgelaufen. Bitte neu laden.';return;}
        if(busy){timer=setTimeout(poll,6000);return;}
        const request=actionID;
        try{
          const update=await call('discovery_provider31_state',{});
          if(closed||!current(id)||!waiting.isConnected)return;
          if(request!==actionID){timer=setTimeout(poll,6000);return;}
          if(!update.pending_until||s.flow!==update.flow){
            hideCode();
            const result=typeof s.flow==='string'&&s.flow.length>0&&s.flow===update.completed_flow&&update.linked?.includes('tidal')
              ?'TIDAL wurde auf dem zweiten Gerät verbunden.'
              :update.pending_until?'Ein anderer Anmeldevorgang ist aktiv.':'Der Anmeldevorgang ist beendet. Prüfe die gespeicherten Zugänge.';
            if(dirty()){
              waiting.textContent=result+' Andere Eingaben wurden beibehalten. Bitte vor weiteren Änderungen neu laden.';
              deviceSection?.querySelectorAll('input,button').forEach(field=>{field.disabled=true;});
            }else render(update,result);
            return;
          }
          cancelRevision=update.revision;
          if(!update.pairing){
            waiting.textContent='Geräte verbunden. Bitte TIDAL auf dem zweiten Gerät bestätigen.';
            hideCode();
          }else waiting.textContent=prompt;
        }catch{
          if(closed||!current(id)||!waiting.isConnected)return;
          waiting.textContent='Stand derzeit nicht abrufbar. Erneuter Versuch in sechs Sekunden.';}
        timer=setTimeout(poll,6000);
      };
      timer=setTimeout(poll,6000);
    }
    if(!s.configured)help(root,'Unter „Empfehlungen und weitere Quellen“ die Streamrip-Auswahl einrichten und hier neu laden.');
    else{
      help(root,'Gespeicherte Zugänge · '+(s.linked.join(', ')||'keine')+'. Zugangsdaten nur über HTTPS oder lokal auf diesem Gerät eingeben.');
      for(const service of s.linked.filter(k=>['tidal','qobuz','deezer'].includes(k))){
        action(root,service+' trennen','forget',()=>({service}),'Zugang zu '+service+' entfernen?');
      }
      const t=deviceSection=box('TIDAL im Browser verbinden');
      if(s.pending_until*1000>Date.now()){
        t.open=true;
        if(s.authorize){
          const a=el(t,'a','TIDAL-Anmeldung öffnen');a.target='_blank';a.rel='noopener noreferrer';a.href=s.authorize;
        }
        help(t,'Anmeldung bis '+new Date(s.pending_until*1000).toLocaleTimeString('de-DE')+' abschließen. Die Rücksprungadresse enthält einen einmaligen Code und darf nicht weitergegeben werden.');
        if(s.pairing){
          if(s.device_code)el(t,'strong','Einmalcode · '+s.device_code).setAttribute('data-code33','');
          joinHint=help(t,s.device_code?'Auf dem zweiten Gerät in Books & Audio die Katalogzugänge öffnen und dort den Einmalcode eingeben.':'Den Einmalcode vom ersten Gerät hier eingeben.');
          joinCode=field(t,'Einmalcode','password');
          joinButton=action(t,'Geräte verbinden','join',()=>({code:joinCode.value.trim()}),'',[joinCode]);
        }else{
        const callback=field(t,'Vollständige Adresse nach der Anmeldung','password');
        action(t,'Anmeldung abschließen','finish',receive(t,s.authorize,callback,s.pending_until),'',[callback]);
        }
        action(t,'Abbrechen','cancel');
      }else{
        const client=field(t,'Eigene Client-ID');
        const url=field(t,'Registrierte Rücksprungadresse','url',location.origin+'/tidal31/callback');
        help(t,'Die Rücksprungadresse muss im TIDAL-Entwicklerkonto eingetragen sein. HTTPS oder localhost verwenden.');
        action(t,'Auf zweitem Gerät anmelden','start',()=>({client:client.value,redirect:url.value,pair:true}));
        action(t,'Anmeldelink erstellen','start',()=>({client:client.value,redirect:url.value}));
      }
      if(s.pair_error){t.open=true; help(t,s.pair_error);}
      const q=box('Qobuz verbinden');
      help(q,'Zuerst die eigene Qobuz-App-ID im Streamrip-Profil hinterlegen. Nach der Prüfung bleibt nur das verschlüsselte Zugriffstoken gespeichert.');
      const email=field(q,'E-Mail','email'), pass=field(q,'Kennwort','password');
      action(q,'Zugang prüfen','qobuz',()=>({email:email.value,password:pass.value}),'',[pass]);
      const d=box('Deezer verbinden');
      if(s.deezer?.authorize){
        d.open=true;
        const link=el(d,'a','Deezer-Anmeldung öffnen');link.href=s.deezer.authorize;link.rel='noopener noreferrer';link.target='_blank';
        const callback=field(d,'Vollständige Deezer-Rücksprungadresse','password');
        action(d,'Deezer-Verbindung bestätigen','deezer_finish',receive(d,s.deezer.authorize,callback,s.deezer.until),'',[callback],[callback]);
        action(d,'Deezer-Anmeldung abbrechen','deezer_cancel',undefined,'',[],[callback]);
      }else{
        const id=field(d,'Deezer-App-ID'),secret=field(d,'Deezer-App-Schlüssel','password');
        const uri=field(d,'Registrierte Deezer-Rücksprungadresse','url',location.origin+'/deezer33/callback');
        action(d,'Über Deezer anmelden','deezer_start',()=>({client:id.value,secret:secret.value,redirect:uri.value}),'',[secret],[id,secret,uri]);
      }
      const access=field(d,'Eigenes API-Zugriffstoken','password');
      const exp=field(d,'Gültig bis (optional)','datetime-local');
      if(s.deezer_until) help(d,'Gültig bis '+new Date(s.deezer_until*1000).toLocaleString('de-DE'));
      if(s.linked.includes('deezer'))action(d,'Gespeicherten Zugang prüfen','deezer_check',undefined,'',[],[]);
      action(d,'Konto prüfen','deezer',()=>({access:access.value,expires:exp.value?Math.floor(Date.parse(exp.value)/1000):0}),'',[access],[access,exp]);
    }
    if(s.youtube?.enabled){
      const y=box('YouTube · eigene Playlists'),info=s.youtube;
      help(y,'Nur Leserechte für die Metadaten deiner Playlists. Die öffentliche Suche verwendet weiterhin deinen API-Schlüssel.');
      if(info.linked){
        help(y,info.renew?'Kanal verbunden · automatische Erneuerung aktiv':'Sitzung bis '+new Date(info.until*1000).toLocaleString('de-DE'));
        action(y,'Kanal trennen','google_forget',()=>({}),'Den gespeicherten Zugriff aus Books & Audio entfernen?');
      }
      if(info.authorize){
        y.open=true;
        const link=el(y,'a','Google-Anmeldung öffnen');link.href=info.authorize;link.rel='noopener noreferrer';link.target='_blank';
        const url=field(y,'Vollständige Rücksprungadresse','password');
        action(y,'Kanal bestätigen','google_finish',receive(y,info.authorize,url,info.pending),'',[url]);
        action(y,'Anmeldung abbrechen','google_cancel');
      }else{
        const client=field(y,'Google-Client-ID'),secret=field(y,'Clientschlüssel','password');
        const uri=field(y,'Registrierte Rücksprungadresse','url',location.origin+'/youtube32/callback');
        const renew=field(y,'Zugriff automatisch erneuern und Clientschlüssel verschlüsselt aufbewahren','checkbox',false);
        action(y,'Anmeldung vorbereiten','google_start',()=>({client:client.value,secret:secret.value,redirect:uri.value,renew:renew.checked}),'',[secret]);
      }
    }
    const trial=box('Sitzung lokal testen');
    help(trial,'Nur simulierte Antworten und eine erzeugte Testsitzung. Keine echten Verbindungen, gespeicherten Schlüssel oder Änderungen an der Konfiguration.');
    const limits={};
    for(const [key,label,max,def] of [['timeout_ms','Zeitlimit in Millisekunden',300000,60000],['cache_minutes','Gültigkeit in Minuten',1440,30],['attempts','Versuche insgesamt',10,3]]){
      const input=limits[key]=field(trial,label,'number',s.preferences?.[key]??def);input.min=1;input.max=max;
    }
    action(trial,'Prüfungen starten','trial',()=>Object.fromEntries(Object.entries(limits).map(([k,i])=>[k,Number(i.value)])));
    if(s.trial){
      trial.open=true;
      for(const [k,v] of Object.entries(s.trialSettings||{}))if(limits[k])limits[k].defaultValue=v;
      const passed=s.trial.filter(r=>r.passed).length;
      el(trial,'strong',passed+' von '+s.trial.length+' Prüfungen bestanden').setAttribute('role','status');
      for(const r of s.trial){
        const d=el(trial,'details');
        el(d,'summary',(r.passed?'Bestanden · ':'Fehlgeschlagen · ')+r.name);
        help(d,r.details);
      }
    }
    const w=box('Sitzung des eigenen Musik-Webdiensts');
    if(!s.endpoint){help(w,'Zuerst deinen Musik-Webdienst als Quelle einrichten.');return;}
    help(w,s.endpoint+' · '+(s.active?'Eigene Regeln aktiv':'Standardeinstellungen'));
    if(s.blocked){
      w.open=true;
      help(w,'Pausiert seit '+new Date(s.blocked_since*1000).toLocaleString('de-DE')+' · '+s.blocked);
    }
    if(s.active||s.blocked) action(w,'Sitzung prüfen und fortsetzen','verify_session',()=>({endpoint:s.endpoint}),'',[],[]);
    const f=el(w,'div','','schedule-fields'), inputs={};
    for(const [key,label,max] of [['timeout_ms','Zeitlimit in Millisekunden',300000],['cache_minutes','Gültigkeit der Sitzungsprüfung in Minuten',1440],['attempts','Versuche insgesamt',10]]){
      const input=inputs[key]=field(f,label,'number',s.preferences[key]);input.min=1;input.max=max;
    }
    const verify=field(w,'Sitzungsstatus beim eigenen Dienst prüfen','checkbox',s.preferences.verify);
    help(w,'Optional eine Netscape-Datei mit genau einem sicheren Cookie für diesen Server wählen. Keine Browserprofile oder Fremdkonten verwenden.');
    const cookie=field(w,'Sitzungsdatei','file');cookie.accept='.txt';
    let raw='',loaded;
    cleanup.push(()=>{raw='';loaded=undefined;});
    cookie.onchange=async()=>{
      raw='';loaded=undefined;
      const file=cookie.files?.[0];
      if(!file)return;
      if(file.size>16383){cookie.value='';help(w,'Datei zu groß.');return;}
      try{
        const data=await file.text();
        if(current(id)&&cookie.files?.[0]===file){raw=data;loaded=file;}
      }catch{if(current(id)&&cookie.files?.[0]===file)help(w,'Datei konnte nicht gelesen werden.');}
    };
    const removeCookie=field(w,s.cookie?'Gespeicherte Sitzung entfernen':'Ohne Sitzung speichern','checkbox',false);
    action(w,'Sitzungsregeln speichern','session',()=>{
      if(cookie.files?.[0]!==loaded||(cookie.files?.length&&!raw))throw Error('Datei noch nicht eingelesen.');
      if(removeCookie.checked&&raw)throw Error('Sitzung entweder entfernen oder neu einlesen.');
      const v=Object.fromEntries(Object.entries(inputs).map(([k,i])=>[k,Number(i.value)]));
      return {...v,verify:verify.checked,clear:removeCookie.checked,cookie:raw,endpoint:s.endpoint};
    });
    if(s.active)action(w,'Auf Standard zurücksetzen','clear_session',()=>({}),'Sitzung und abweichende Regeln entfernen?');
  }
  if(!visible()){leave();return;}
  const id=serial;
  try{
    const initial=await call('discovery_provider31_state',{});
    if(current(id))render(initial);
  }catch{
    if(!current(id))return;
    leave();
    if(root.firstChild)root.firstChild.textContent='Katalogzugänge derzeit nicht abrufbar. Bitte erneut versuchen.';
  }
};
