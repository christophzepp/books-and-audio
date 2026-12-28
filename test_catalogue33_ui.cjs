const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); }
catch(err){ if(err.code!=='MODULE_NOT_FOUND')throw err; }
const browser=JSDOM?test:test.skip;
const source=(p)=>fs.readFileSync(path.join(__dirname,'admin_static',p+'.js'),'utf8');
const origin='https://library.invalid';
function setup(t,pathname='/'){
  const dom=new JSDOM('<main></main>',{url:origin+pathname,runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  const root=w.document.querySelector('main');
  const press=async label=>{await [...root.querySelectorAll('button')].find(e=>e.textContent===label).onclick();};
  const field=key=>[...root.querySelectorAll('label')].find(n=>n.textContent.startsWith(key)).querySelector('input');
  w.fetch=()=>assert.fail('kein Fremdzugriff');
  w.eval(source('providers31'));
  return {w,root,press,field};
}
browser('Deezer, TIDAL und YouTube übertragen den einmaligen Rücksprung an das richtige Fenster',async t=>{
  for(const [provider,endpoint,button,op] of [
      ['deezer','/deezer33/callback','Deezer-Verbindung bestätigen','deezer_finish'],
      ['youtube','/youtube32/callback','Kanal bestätigen','google_finish'],
      ['tidal','/tidal31/callback','Anmeldung abschließen','finish']]){
    const state='a'.repeat(43);
    const uri=origin+endpoint;
    const url=uri+'?state='+state+'&code=test';
    const {w,root,press}=setup(t);
    const second=setup(t,url.slice(origin.length));
    const peers=new Set();
    class Bus{
      constructor(name){this.name=name;peers.add(this);}
      postMessage(data){
        for(const p of [...peers])if(p!==this&&p.name===this.name)p.onmessage({data});
      }
      close(){peers.delete(this);}
    }
    w.BroadcastChannel=second.w.BroadcastChannel=Bus;
    const authorize='https://login.invalid?redirect_uri='+encodeURIComponent(uri)+'&state='+state;
    const base={revision:'abc',configured:true,linked:[]};
    const s=provider==='tidal'?{...base,authorize,pending_until:Date.now()/1000+120}:{...base,[provider]:{enabled:true,authorize}};
    const sent=[];
    await w.BAproviders31(root,async (action,p)=>{
      if(action.endsWith('_state'))return s;
      sent.push({action,p});return base;
    });
    const input=()=>[...root.querySelectorAll('input')].find(i=>i.value===url);
    [...peers][0].onmessage({data:{kind:'reply',url:url.replace('library.invalid','other.invalid')}});
    assert.equal(input(),undefined);
    second.w.eval(source('catalogue33'));
    assert.equal(sent.length,0);
    assert.ok(input());
    assert.equal(second.w.location.search,'');
    assert.equal(peers.size,0);
    await press(button);
    assert.equal(sent.length,1);
    assert.equal(sent[0].action,'discovery_provider31_'+op);
    assert.equal(sent[0].p.callback,url);
  }
});
browser('Testregeln übernehmen ohne reale Verbindung',async t=>{
  const {w,root,press,field}=setup(t);
  const base={revision:'fixture'};
  const calls=[];
  await w.BAproviders31(root,async(action,p)=>{
    if(action.endsWith('_state'))return base;
    calls.push(action);
    assert.equal(p.attempts,7);
    assert.equal(p.confirm,true);
    assert.equal(p.endpoint,undefined);
    return {...base,trial:[{name:'Zeitlimit',passed:true,details:'OK'}]};
  });
  field('Versuche insgesamt').value=7;
  await press('Prüfungen starten');
  assert.deepEqual(calls,['discovery_provider31_trial']);
  assert.match(root.textContent,/1 von 1 Prüfungen bestanden/);
  assert.equal(field('Versuche insgesamt').value,'7');
});
browser('Fehler und mehrdeutige Rücksprünge landen nicht im Anmeldefenster',t=>{
  for(const q of ['?error=denied','?state='+('a'.repeat(43))+'&code=bad&code=dup']){
    const {w}=setup(t,'/deezer33/callback'+q);
    w.BroadcastChannel=class{constructor(){assert.fail('kein Rücksprung')}};
    w.eval(source('catalogue33'));
    assert.equal(w.location.search,'');
    assert.match(w.document.body.textContent,/abgebrochen/);
  }
});
browser('Ein überholter Dateizugriff darf die neue Auswahl im eigenen Katalog nicht ersetzen',async t=>{
  const {w,field,press}=setup(t);
  const state={endpoint:origin,revision:'one',preferences:{timeout_ms:5000,attempts:1,cache_minutes:10,verify:false}};
  const sent=[];
  await w.BAproviders31(w.document.querySelector('main'),async(op,p)=>{
    if(!op.endsWith('_state'))sent.push(p.cookie);
    return state;
  });
  const session=field('Sitzungsdatei');
  let file,finish;
  Object.defineProperty(session,'files',{get:()=>[file]});
  file={size:3,text:()=>new Promise(resolve=>{finish=resolve;})};
  const old=session.onchange();
  await press('Sitzungsregeln speichern');
  assert.equal(sent.length,0);
  file={size:3,text:async()=>'neu'};
  await session.onchange();
  finish('alt');
  await old;
  await press('Sitzungsregeln speichern');
  assert.deepEqual(sent,['neu']);
});
browser('Gerätepaarung erholt sich von einer ausgelasteten API und bricht nur den aktuellen Vorgang ab',async t=>{
  const {w,root,press}=setup(t);
  const calls=[];
  const cancel=[];
  w.setTimeout=(fn,ms)=>{assert.equal(ms,6000);calls.push(fn);return calls.length;};
  const base={configured:true,linked:[],pending_until:Date.now()/1000+120,flow:'pair1',pairing:true};
  let attempt=0;
  await w.BAproviders31(root,async(op,p)=>{
    if(op.endsWith('_cancel')){cancel.push(p.revision);return {configured:false};}
    if(++attempt===1)return {...base,revision:'a',device_code:'TEST1-CASE2'};
    if(attempt===2)throw Error('busy');
    if(attempt===3)return {...base,revision:'b'};
    return {...base,revision:'c',pairing:false};
  });
  await calls.shift()();
  assert.match(root.textContent,/nicht abrufbar/);
  await calls.shift()();
  assert.match(root.textContent,/Warte auf die Bestätigung/);
  assert.doesNotMatch(root.textContent,/nicht abrufbar/);
  await calls.shift()();
  assert.equal(root.querySelector('[data-code33]').hidden,true);
  await press('Abbrechen');
  assert.deepEqual(cancel,['c']);
  await calls.shift()();
  assert.equal(attempt,4);
  assert.equal(calls.length,0);
});
