const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); }
catch(err){ if(err.code!=='MODULE_NOT_FOUND')throw err; }
const browser=JSDOM?test:test.skip;
async function setup(t, initial, reply){
  const dom=new JSDOM('<main></main>',{url:'https://library.example/',runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  const root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/providers31.js'),'utf8'));
  const invoke=async (action,p)=>{
    if(action==='discovery_provider31_state')return initial;
    assert.equal(p.revision,initial.revision);
    assert.equal(p.confirm,true);
    return {...initial,...reply(action,p)};
  };
  await w.BAproviders31(root,invoke);
  const input=(key)=>[...root.querySelectorAll('label')].find(l=>l.textContent.startsWith(key)).querySelector('input');
  const press=async (label)=>{await [...root.querySelectorAll('button')].find(e=>e.textContent===label).onclick();};
  return {root,input,press};
}
browser('Zweitgerät zeigt Code nur beim Erstellen, Link erst nach Bestätigung',async t=>{
  const data={configured:true,revision:'a',linked:[]};
  const {root,input,press}=await setup(t,data,(action,p)=>{
    const pending_until=Date.now()/1000+300;
    if(action==='discovery_provider31_start'){
      assert.equal(p.pair,true);
      assert.equal(p.client,'test');
      return {device_code:'AAAAA-BBBBB',pairing:true,pending_until};
    }
    assert.equal(action,'discovery_provider31_join');
    assert.equal(p.code,'AAAAA-BBBBB');
    return {authorize:'https://login.tidal.com/authorize?example',pending_until};
  });
  input('Eigene Client-ID').value='test';
  await press('Auf zweitem Gerät anmelden');
  assert.match(root.textContent,/AAAAA-BBBBB/);
  assert.equal(root.querySelector('a'),null);
  input('Einmalcode').value='AAAAA-BBBBB';
  await press('Geräte verbinden');
  assert.equal(root.querySelector('a').hostname,'login.tidal.com');
  assert.doesNotMatch(root.textContent,/AAAAA-BBBBB/);
});
browser('YouTube unabhängig von Streamrip, Erneuerung nur auf ausdrücklichen Wunsch',async t=>{
  const data={revision:'b',youtube:{enabled:true}};
  const {root,input,press}=await setup(t,data,(action,p)=>{
    assert.equal(action,'discovery_provider31_google_start');
    assert.equal(p.secret,'dummy');
    assert.equal(p.renew,false);
    assert.equal(p.redirect,'https://library.example/youtube32/callback');
    return {youtube:{enabled:true,authorize:'https://accounts.google.com/o/oauth2/v2/auth'}};
  });
  const secret=input('Clientschlüssel');
  secret.value='dummy';
  await press('Anmeldung vorbereiten');
  assert.equal(secret.value,'');
  assert.equal(root.querySelector('a').hostname,'accounts.google.com');
  assert.doesNotMatch(root.innerHTML,/dummy/);
});
browser('Gesperrter Katalog bleibt bis zum bewussten Sitzungscheck pausiert',async t=>{
  let probes=0;
  const data={revision:'c',endpoint:'https://catalog.example',active:true,preferences:{},blocked:'HTTP 403',blocked_since:100};
  const {root,press}=await setup(t,data,(action,p)=>{
    assert.equal(action,'discovery_provider31_verify_session');
    assert.equal(p.endpoint,data.endpoint);
    probes++;
    return {blocked:''};
  });
  assert.equal(probes,0);
  assert.match(root.textContent,/HTTP 403/);
  await press('Sitzung prüfen und fortsetzen');
  assert.equal(probes,1);
  assert.doesNotMatch(root.textContent,/HTTP 403/);
});
