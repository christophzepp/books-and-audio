/* Per-browser appearance. Account secrets only live in the active dialog. */
(()=>{
  'use strict';
  const by=id=>document.getElementById(id);
  const theme=by('theme24'), accent=by('accent24');
  const media=window.matchMedia?.('(prefers-color-scheme: dark)');
  if(!theme||!accent)return;
  function paint(){
    const dark=theme.value==='dark'||(theme.value==='auto'&&media?.matches);
    const root=document.documentElement;
    root.classList.toggle('dark24',!!dark);
    const hex=accent.value;
    if(/^#[\da-f]{6}$/i.test(hex)){
      // Preserve readable contrast for user colours across both background palettes.
      const values=hex.slice(1).match(/../g).map(s=>parseInt(s,16));
      const luminance=()=>values.map(c=>c/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
        .reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);
      for(let i=0;i<32&&(dark?luminance()<.43:luminance()>.16);i++)
        values.forEach((v,j)=>values[j]=Math.round(dark?v*.9+25.5:v*.9));
      root.style.setProperty('--accent','rgb('+values.join(',')+')');
    }
  }
  try{
    const prefs=JSON.parse(window.localStorage.getItem('ba.appearance')||'{}');
    if(['auto','light','dark'].includes(prefs.theme))theme.value=prefs.theme;
    if(/^#[\da-f]{6}$/i.test(prefs.color))accent.value=prefs.color;
  }catch{}
  theme.onchange=accent.oninput=()=>{
    paint();
    try{window.localStorage.setItem('ba.appearance',JSON.stringify({theme:theme.value,color:accent.value}));}catch{}
  };
  by('theme-reset24').onclick=()=>{theme.value='light';accent.value='#3658c8';theme.onchange();};
  media?.addEventListener?.('change',paint);
  paint();

  const dialog=by('account-dialog24');
  const add=(parent,tag,text='',cls='')=>{
    const el=document.createElement(tag);el.textContent=text;el.className=cls;parent.append(el);return el;
  };
  const input=(parent,label,type='password',value='')=>{
    const el=add(add(parent,'label',label),'input');el.type=type;el.value=value;el.autocomplete='off';return el;
  };
  dialog.onclose=()=>dialog.replaceChildren();
  by('account24').onclick=async()=>{
    dialog.replaceChildren();
    dialog.showModal();
    add(dialog,'button','Schließen','secondary').onclick=()=>dialog.close();
    add(dialog,'h2','Mein Konto');
    const info=add(dialog,'p','Kontoeinstellungen werden geladen …');
    let base;
    try{base=await api('/api/account',{action:'state'});}catch(e){info.textContent=e.message;return;}
    if(!dialog.open)return;
    const message=add(dialog,'p','','notice');
    message.hidden=true;message.setAttribute('role','status');
    const password=input(dialog,'Aktuelles Passwort');
    const code=input(dialog,'Authenticator- oder Wiederherstellungscode','text');
    code.parentElement.hidden=!base.enabled;
    const edit=add(dialog,'details');
    add(edit,'summary','Benutzername und Passwort');
    const user=input(edit,'Benutzername','text',base.username);
    const next=input(edit,'Neues Passwort (leer lassen, um es zu behalten)');
    const confirm=input(edit,'Passwort wiederholen');
    const otp=add(dialog,'div');
    let busy=false;
    const action=(parent,text,key,extra=()=>({}))=>{
      const btn=add(parent,'button',text,'secondary');
      btn.onclick=async()=>{
        if(busy)return;
        if(['disable','rotate'].includes(key)&&!window.confirm(text+'? Bisherige Wiederherstellungscodes verlieren ihre Gültigkeit.'))return;
        busy=btn.disabled=true;message.hidden=true;
        try{
          const answer=await api('/api/account',{action:key,password:password.value,code:code.value.trim(),...extra()});
          if(!dialog.open)return;
          if(answer.secret){
            otp.replaceChildren();
            add(otp,'p','In der Authenticator-App als zeitbasierten Schlüssel hinzufügen. Innerhalb von fünf Minuten mit dem sechsstelligen Code bestätigen.');
            add(otp,'pre',answer.secret);
            code.parentElement.hidden=false;
            code.focus();
            action(otp,'Zweiten Faktor bestätigen','confirm');
            return;
          }
          password.value=next.value=confirm.value=code.value='';
          if(key==='access'){
            dialog.replaceChildren();
            add(dialog,'h2',answer.key?'Schlüssel einmalig sichern':'Zugang widerrufen');
            if(answer.key)add(dialog,'pre',answer.key);
            add(dialog,'button','Schließen','primary').onclick=()=>dialog.close();
          }else if(answer.codes){
            dialog.replaceChildren();
            add(dialog,'h2','Wiederherstellungscodes sichern');
            add(dialog,'p','Jeder Code ist einmal verwendbar. Bewahre die Codes getrennt vom Passwort auf. Sie werden nur jetzt angezeigt.');
            add(dialog,'pre',answer.codes.join('\n'));
            add(dialog,'button','Gesichert und schließen','primary').onclick=()=>dialog.close();
          }else{
            dialog.close();
            toast('Kontoeinstellungen gespeichert.');
          }
        }catch(e){message.textContent=e.message;message.hidden=false;}finally{busy=btn.disabled=false;}
      };
    };
    action(edit,'Zugang ändern','credentials',()=>({username:user.value,new:next.value,confirmation:confirm.value}));
    info.textContent=base.username+' · '+(base.enabled?'Zweiter Faktor aktiv · '+base.remaining+' Wiederherstellungscodes verfügbar':'Zweiter Faktor ausgeschaltet');
    if(base.enabled){
      action(otp,'Neue Wiederherstellungscodes erstellen','rotate');
      action(otp,'Zweiten Faktor deaktivieren','disable',()=>({confirm:true}));
    }else action(otp,'Zweiten Faktor einrichten','enrol');
    if(base.services){
      window.BAAccount25?.({base,action,password,code,dialog,message,add,input});
      const keys=add(dialog,'details');
      add(keys,'summary','API-Zugänge');
      add(keys,'p','Verwende X-Api-Key über HTTPS. Jeder neue Schlüssel ersetzt den bisherigen dieses Bereichs. Der Verwaltungszugang kann Profile und MCP-Lesezugänge ändern. Nur vertrauenswürdigen Systemen geben.');
      for(const [role,title] of [['stats','Statistik /api/v2/stats'],['read','Medien und Statistik lesen'],['manage','Medienverwaltung /api/v1']]){
        add(keys,'h4',title);
        const enabled=base.services.includes(role);
        const allow=add(keys,'label','Zugriff für diesen Bereich bestätigen');
        const proof=add(allow,'input');proof.type='checkbox';
        action(keys,enabled?'Schlüssel ersetzen':'Schlüssel erstellen','access',()=>({change:'rotate',role,confirm:proof.checked}));
        if(enabled)action(keys,'Schlüssel widerrufen','access',()=>({change:'remove',role,confirm:proof.checked}));
      }
    }
  };
})();
