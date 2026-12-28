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
const state='a'.repeat(43),uri=origin+'/tidal31/callback';
const authorize='https://login.invalid?redirect_uri='+encodeURIComponent(uri)+'&state='+state;
const reply=uri+'?state='+state+'&code=testSecret';
const base={revision:'r1',configured:true,linked:[]};
const flow=()=>({...base,flow:'pair1',pairing:true,pending_until:Date.now()/1000+120,device_code:'TEST1-CASE2'});
const pending=()=>({...base,authorize,pending_until:Date.now()/1000+120});
function setup(t,url=origin){
  const dom=new JSDOM('<section><details open><main></main></details></section>',{url,runScripts:'outside-only'});
  const w=dom.window;
  const root=w.document.querySelector('main');
  t.after(()=>{w.dispatchEvent(new w.Event('pagehide'));w.close();});
  const press=label=>[...root.querySelectorAll('button')].find(e=>e.textContent===label).onclick();
  const field=key=>[...root.querySelectorAll('label')].find(n=>n.textContent.startsWith(key)).querySelector('input');
  w.fetch=()=>assert.fail('kein Fremdzugriff');
  w.eval(source('providers31'));
  return {w,root,press,field};
}
function delay(){
  let resolve;
  const promise=new Promise(r=>{resolve=r;});
  return {promise,resolve};
}
function clock(w){
  const tasks=[];
  w.setTimeout=fn=>{tasks.push(fn);return tasks.length;};
  return tasks;
}
function bus(w){
  const calls=[],instances=[];
  w.BroadcastChannel=class{
    constructor(name){this.name=name;instances.push(this);}
    postMessage(data){calls.push(data);}
    close(){this.closed=true;}
  };
  return {calls,instances};
}
browser('Eine verspätete erste Antwort ersetzt kein neu geöffnetes Formular',async t=>{
  const {w,root,field}=setup(t);
  const old=delay();
  const load=w.BAproviders31(root,()=>old.promise);
  await w.BAproviders31(root,async()=>base);
  const pass=field('Kennwort');
  pass.value='unsubmitted';
  old.resolve(pending());
  await load;
  assert.equal(field('Kennwort'),pass);
  assert.equal(pass.value,'unsubmitted');
  assert.equal(root.querySelector('a'),null);
});
browser('Seitenwechsel, Zuklappen und Abmelden verwerfen Geheimnisse, Timer und Übertragungskanäle',async t=>{
  for(const mode of ['hide','close','remove','pagehide']){
    const {w,root,field,press}=setup(t);
    const {instances}=bus(w);
    const timers=clock(w);
    let count=0;
    await w.BAproviders31(root,async()=>{count++;return count===1?pending():base;});
    const oldAction=[...root.querySelectorAll('button')].find(e=>e.textContent==='Anmeldung abschließen');
    const callback=field('Vollständige Adresse');
    const pass=field('Kennwort');
    callback.value=reply;pass.value='mustClear';
    const link=root.querySelector('a');
    if(mode==='hide')root.parentElement.parentElement.hidden=true;
    if(mode==='close')root.parentElement.open=false;
    if(mode==='remove')root.parentElement.remove();
    if(mode==='pagehide')w.dispatchEvent(new w.Event('pagehide'));
    await Promise.resolve();
    assert.equal(callback.value,'');
    assert.equal(pass.value,'');
    assert.equal(link.hasAttribute('href'),false);
    assert.equal(instances[0].closed,true);
    instances[0].onmessage({data:{kind:'reply',url:reply}});
    await timers.shift()();
    await oldAction.onclick();
    assert.equal(callback.value,'');
    assert.equal(count,1);
    if(mode!=='remove'){
      root.parentElement.open=true;root.parentElement.parentElement.hidden=false;
      await press('Katalogzugänge neu laden');
      assert.equal(count,2);
      assert.equal(field('Kennwort').value,'');
    }
  }
});
browser('Doppeltes Speichern, vergessene Eingaben und Preisgabe von Passwörtern verhindern',async t=>{
  const {w,root,field,press}=setup(t);
  let attempts=0;
  const first=delay();
  await w.BAproviders31(root,async (op,p)=>{
    if(op.endsWith('_state'))return base;
    ++attempts;
    if(attempts===1){await first.promise;throw Error('Anfrage mit '+p.password+' fehlgeschlagen');}
    return {...base,linked:['qobuz']};
  });
  const unsubmitted=field('Eigene Client-ID');
  unsubmitted.value='draft';
  const pass=field('Kennwort');
  pass.value='fake-password';
  w.confirm=()=>false;
  await press('Zugang prüfen');
  assert.equal(attempts,0);
  assert.equal(unsubmitted.value,'draft');
  assert.equal(pass.value,'fake-password');
  w.confirm=()=>true;
  const saved=press('Zugang prüfen');
  assert.equal(pass.value,'');
  assert.equal(pass.disabled,true);
  await press('Zugang prüfen');
  assert.equal(attempts,1);
  first.resolve();
  await saved;
  assert.equal(pass.disabled,false);
  assert.doesNotMatch(root.textContent,/fake-password/);
  assert.match(root.querySelector('[role=alert]').textContent,/fehlgeschlagen/);
  pass.value='new-password';
  await press('Zugang prüfen');
  assert.equal(attempts,2);
  assert.equal(field('Kennwort').value,'');
  assert.match(root.textContent,/Qobuz-Zugang gespeichert/);
  assert.equal(root.querySelector('[role=alert]'),null);
});
browser('Eine alte TIDAL-Verbindung oder ein anderer Abschluss beweist keinen Erfolg der Gerätepaarung',async t=>{
  for(const [active,completed,success] of [['pair1','pair1',true],['pair1','old',false],['pair1','',false],['','',false]]){
    const {w,root}=setup(t);
    const timers=clock(w);
    let count=0;
    await w.BAproviders31(root,async()=>++count===1?{...flow(),flow:active}:{...base,linked:['tidal'],completed_flow:completed});
    await timers.shift()();
    assert.equal(root.textContent.includes('TIDAL wurde auf dem zweiten Gerät verbunden.'),success);
    assert.doesNotMatch(root.textContent,/TEST1-CASE2/);
  }
});
browser('Abbruch gewinnt gegen eine noch laufende Geräteabfrage',async t=>{
  const {w,root,press}=setup(t);
  const timers=clock(w);
  const late=delay();
  let requests=0;
  await w.BAproviders31(root,async(op,p)=>{
    if(++requests===1)return flow();
    if(op.endsWith('_cancel'))return base;
    return late.promise;
  });
  const poll=timers.shift()();
  await press('Abbrechen');
  late.resolve({...base,linked:['tidal'],completed_flow:'pair1'});
  await poll;
  assert.equal(requests,3);
  assert.equal(timers.length,0);
  assert.match(root.textContent,/Anmeldung abgebrochen/);
  assert.doesNotMatch(root.textContent,/auf dem zweiten Gerät verbunden|TEST1-CASE2/);
});
browser('Eine Hintergrundbestätigung verwirft keine ungespeicherten Eingaben eines anderen Dienstes',async t=>{
  const {w,root,field}=setup(t);
  const timers=clock(w);
  let count=0;
  await w.BAproviders31(root,async()=>++count===1?flow():{...base,linked:['tidal'],completed_flow:'pair1'});
  field('Kennwort').value='draft';
  await timers.shift()();
  assert.equal(field('Kennwort').value,'draft');
  assert.match(root.textContent,/Andere Eingaben wurden beibehalten/);
  assert.doesNotMatch(root.textContent,/TEST1-CASE2/);
});
browser('Fremde, fehlerhafte und abgelaufene Antworten bleiben lokal und unverarbeitet',async t=>{
  const {w,root,field,press}=setup(t);
  const {instances,calls}=bus(w);
  const timers=clock(w);
  let count=0;
  await w.BAproviders31(root,async()=>{count++;return pending();});
  const callback=field('Vollständige Adresse');
  for(const bad of [reply.replace(state,'b'.repeat(43)),reply+'&error=denied',reply+'&code=dup',reply+'#extra',reply.replace('tidal31','deezer33')]){
    callback.value=bad;
    await press('Anmeldung abschließen');
    assert.equal(count,1);
  }
  callback.value='draft';
  instances[0].onmessage({data:{kind:'reply',url:reply}});
  assert.equal(callback.value,'draft');
  assert.equal(calls.length,0);
  instances[0].onmessage({data:{kind:'cancelled',path:'/tidal31/callback'}});
  assert.match(root.textContent,/beim Anbieter abgebrochen/);
  await timers.shift()();
  assert.ok(callback.disabled);
  assert.equal(callback.value,'');
  assert.ok(instances[0].closed);
  assert.equal(root.querySelector('a').hasAttribute('href'),false);
  assert.equal(count,1);
});
browser('Ohne Übertragungskanal lässt sich die Adresse nach Entfernen aus dem Verlauf einmal kopieren',async t=>{
  const {w}=setup(t,reply);
  const sent=[];
  w.navigator.clipboard={writeText:async url=>sent.push(url)};
  w.eval(source('catalogue33'));
  assert.equal(w.location.search,'');
  assert.doesNotMatch(w.document.body.innerHTML,/testSecret/);
  assert.equal(sent.length,0);
  const button=w.document.querySelector('button');
  await button.onclick();
  await button.onclick();
  assert.deepEqual(sent,[reply]);
  assert.match(w.document.body.textContent,/Adresse kopiert/);
});
browser('Bei blockierter Zwischenablage verschwindet die manuelle Adresse beim Verlassen',async t=>{
  const {w}=setup(t,reply);
  w.BroadcastChannel=class{constructor(){throw Error('nicht verfügbar');}};
  w.eval(source('catalogue33'));
  assert.equal(w.location.search,'');
  await w.document.querySelector('button').onclick();
  const input=w.document.querySelector('input');
  assert.equal(input.value,reply);
  w.dispatchEvent(new w.Event('pagehide'));
  assert.equal(input.value,'');
  assert.equal(w.document.querySelector('input'),null);
});
browser('Anbieterabbruch meldet nur den Pfad über den zugehörigen Kanal',async t=>{
  const {w}=setup(t,uri+'?state='+state+'&error=denied&reason=private');
  const {calls,instances}=bus(w);
  w.eval(source('catalogue33'));
  assert.equal(w.location.search,'');
  assert.equal(instances[0].name,'books-audio.return.'+state);
  assert.equal(instances[0].closed,true);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{kind:'cancelled',path:'/tidal31/callback'}]);
  assert.doesNotMatch(w.document.body.textContent,/private/);
});
browser('Die beiden Deezer-Anmeldewege schützen auch untereinander noch nicht übernommene Eingaben',async t=>{
  const {w,root,field,press}=setup(t);
  const calls=[];
  await w.BAproviders31(root,async(op,p)=>{calls.push({op,p});return base;});
  let warnings=0;
  w.confirm=()=>{warnings++;return false;};
  field('Deezer-App-ID').value='123';
  field('Deezer-App-Schlüssel').value='oauth-secret';
  field('Eigenes API-Zugriffstoken').value='manual-secret';
  await press('Konto prüfen');
  await press('Über Deezer anmelden');
  assert.equal(warnings,2);
  assert.equal(calls.length,1);
  assert.equal(field('Deezer-App-Schlüssel').value,'oauth-secret');
  assert.equal(field('Eigenes API-Zugriffstoken').value,'manual-secret');
  w.confirm=()=>true;
  await press('Konto prüfen');
  assert.equal(calls.length,2);
  assert.equal(calls[1].p.access,'manual-secret');
  assert.ok(!('secret' in calls[1].p));
});
