/* One-use provider reply. No persistence and no automatic submission. */
(() => {
  'use strict';
  let target=location.href;
  const path=location.pathname;
  const params=new URLSearchParams(location.search);
  const state=params.get('state');
  // Never rely on the other tab being open to remove the code from history.
  history.replaceState(null,'',path);
  const scoped=['/deezer33/callback','/youtube32/callback','/tidal31/callback'].includes(path)&&
    /^[a-zA-Z0-9_-]{32,100}$/.test(state||'')&&params.getAll('state').length===1&&
    !target.includes('#')&&target.length<=(path==='/deezer33/callback'?4096:8192);
  const denied=params.has('error')||params.has('error_reason');
  const body=document.body;
  let channel,timer,entry;
  function connect(){
    if(window.BroadcastChannel){
      try{channel=new BroadcastChannel('books-audio.return.'+state);}catch{}
    }
  }
  function finish(message){
    target='';
    if(entry)entry.value='';
    clearTimeout(timer);
    channel?.close();channel=null;
    window.removeEventListener('pagehide',leave);
    body.textContent=message;
  }
  function leave(){
    finish('Rücksprung entfernt. Bei Bedarf die Anmeldung erneut starten.');
  }
  if(!scoped||denied||params.getAll('code').length!==1||!params.get('code')){
    if(scoped&&denied&&!params.has('code')){
      connect();
      channel?.postMessage({kind:'cancelled',path});
    }
    finish('Anmeldung abgebrochen oder Rücksprung ungültig. Bitte zur Musikeinrichtung zurückkehren.');
    return;
  }
  params.delete('code');
  window.addEventListener('pagehide',leave);
  body.replaceChildren();
  const status=document.createElement('p');
  status.setAttribute('role','status');
  status.textContent='Falls der Rücksprung nicht automatisch ankommt, kopiere ihn und füge ihn unter Musik und Katalogzugänge in Books & Audio ein. Die Adresse enthält einen Einmalcode. Gib sie nicht weiter.';
  const copy=document.createElement('button');
  copy.textContent='Rücksprungadresse kopieren';
  const remove=document.createElement('button');
  remove.textContent='Rücksprung entfernen';
  remove.onclick=leave;
  body.append(status,copy,remove);
  copy.onclick=async()=>{
    if(!target||copy.disabled)return;
    copy.disabled=true;
    try{
      await navigator.clipboard.writeText(target);
      if(!target)return;
      finish('Adresse kopiert. In Books & Audio einfügen, dort bestätigen und anschließend die Zwischenablage leeren.');
    }catch{
      if(!target)return;
      status.textContent='Der Browser erlaubt keinen Zugriff auf die Zwischenablage. Kopiere die markierte Adresse selbst und entferne sie danach hier.';
      entry=document.createElement('input');
      entry.readOnly=true;
      entry.autocomplete='off';
      entry.spellcheck=false;
      entry.setAttribute('aria-label','Rücksprungadresse');
      entry.value=target;
      copy.replaceWith(entry);
      entry.focus();entry.select();
    }
  };
  timer=setTimeout(leave,600000);
  connect();
  if(!channel)return;
  channel.onmessage=({data})=>{
    if(!target||data?.kind!=='received')return;
    finish('Rücksprung übermittelt. Bitte die Verbindung im ursprünglichen Books & Audio-Fenster bestätigen. Dieses Fenster kannst du schließen.');
  };
  channel.postMessage({kind:'reply',url:target});
})();
