/* NODE_PATH must include jsdom for these browser checks. All API responses are fixtures. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); }
catch(err){ if(err.code!=='MODULE_NOT_FOUND')throw err; }
const browser=JSDOM?test:test.skip;
const library='Eigene Aufnahmen in OpenSubsonic suchen';
const own='Passende Originale anzeigen';
const review='Auswahl prüfen';
const token='9'.repeat(64);
const match={token,origin:'subsonic',title:'Meine Aufnahme',artist:'Test',album:'Probe',size:1048576,track:1};
const base={source:'lucida',batch:'batch-1',ids:['track-1']};
async function fixture(t,opts={}){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const {window}=dom;
  const root=window.document.querySelector('main');
  const log=[],prompts=[];
  window.confirm=message=>{prompts.push(message);return opts.allow===true;};
  window.fetch=()=>assert.fail('kein Dateizugriff aus dem Browser');
  for(const file of ['ownmedia31','music_discovery']){
    window.eval(fs.readFileSync(path.join(__dirname,'admin_static',file+'.js'),'utf8'));
  }
  async function call(action,data){
    if(action==='list')return {enabled:true,sources:{subsonic:{configured:true,title:'OpenSubsonic'}}};
    log.push([action,JSON.parse(JSON.stringify(data))]);
    if(action==='delivery_library32')return opts.search?opts.search():{rows:opts.rows||[match],limit:1};
    if(action==='delivery_own_list')return {rows:[{...match,origin:undefined,managed:true,rate:44100,checksum:'a'.repeat(64)}],limit:1};
    if(action==='delivery_preview')return opts.preview?opts.preview():{titles:['Meine Aufnahme'],size:1048576,folder:'Prüfen',key:'preview'};
    if(action==='delivery_confirm')return {ok:true};
    throw Error('Unerwarteter Aufruf '+action);
  }
  const tools=await window.BAmusicDiscovery(root,call,true);
  tools.results(root,{batch:'batch-1',rows:[{id:'track-1',kind:opts.kind||'track',ref:'ref',title:'Titel'}]},opts.source||base.source);
  const scope=Array.from(root.querySelectorAll('details')).find(d=>d.querySelector('summary').textContent==='Eigene Aufnahmen zuordnen');
  assert.ok(scope);
  const find=name=>Array.from(scope.querySelectorAll('button')).find(b=>b.textContent===name);
  const click=name=>find(name).onclick();
  const select=()=>scope.querySelectorAll('input[type=checkbox]').forEach(x=>{x.checked=true;});
  return {scope,root,log,prompts,find,click,select};
}
browser('Katalog → OpenSubsonic nur per Klick, Vorschau und Rechtebestätigung vor der Übernahme',async t=>{
  const {scope,log,prompts,click,select}=await fixture(t,{allow:true});
  assert.deepEqual(log,[]);
  scope.open=true;
  assert.deepEqual(log,[]);
  await click(library);
  assert.deepEqual(log,[['delivery_library32',base]]);
  assert.equal(scope.querySelector('input').checked,false);
  assert.match(scope.textContent,/OpenSubsonic · Test · Probe/);
  assert.doesNotMatch(scope.textContent,/undefined|NaN|SHA-256/);
  assert.equal(scope.querySelector('audio,video,iframe,[src],a'),null);
  select();
  await click(review);
  assert.deepEqual(log.slice(1),[
    ['delivery_preview',{...base,library32:[token]}],
    ['delivery_confirm',{...base,library32:[token],key:'preview',authorized:true}]
  ]);
  assert.equal(prompts.length,1);
  assert.match(prompts[0],/eigenen Aufnahmen.*OpenSubsonic.*berechtigt/);
  assert.match(prompts[0],/Meine Aufnahme\nZiel Prüfen · 1\.00 MiB/);
  assert.match(scope.textContent,/Vorgemerkt/);
});
browser('Abbruch verwirft die Übernahme, Quellen werden getrennt ausgewählt',async t=>{
  const {scope,log,click,select}=await fixture(t,{source:'streamrip',kind:'album'});
  await click(library);select();await click(review);
  assert.equal(log.length,2);
  assert.equal(log[1][0],'delivery_preview');
  await click(own);
  assert.equal(scope.querySelector('input').checked,false);
  assert.match(scope.textContent,/Beets · Test · Probe/);
  select();await click(review);
  assert.deepEqual(log[3],['delivery_preview',{...base,source:'streamrip',own:[token]}]);
  assert.equal(log.some(([action])=>action==='delivery_confirm'),false);
});
browser('Unzulässige Quellen, fehlerhafte Ergebnisse und Mengenlimits verhindern Vorschau',async t=>{
  for(const rows of [[],[{...match,origin:'external'}],[{...match,token:'https://example.invalid/url'}],[match,{...match,token:'a'.repeat(64)}]]){
    const {scope,log,click,select,find}=await fixture(t,{rows,source:'youtube'});
    await click(library);
    if(rows.length===2){
      await click(review);
      select();await click(review);
      assert.match(scope.textContent,/Anzahl beachten/);
    }else{
      assert.equal(find(review),undefined);
    }
    assert.equal(log.length,1);
  }
});
browser('Spät eintreffendes Suchergebnis ersetzt keine neuere Auswahl',async t=>{
  let finish;
  const {scope,click,select,log}=await fixture(t,{search:()=>new Promise(resolve=>{finish=resolve;})});
  const first=click(library);
  await click(own);
  finish({rows:[match],limit:1});await first;
  assert.match(scope.textContent,/Beets · Test · Probe/);
  select();await click(review);
  assert.deepEqual(log.at(-1),['delivery_preview',{...base,own:[token]}]);
});
browser('Verlassene Katalogansicht löst keine Freigabe aus',async t=>{
  let finish;
  const {root,click,select,prompts,find,log}=await fixture(t,{allow:true,preview:()=>new Promise(resolve=>{finish=resolve;})});
  await click(library);select();
  const pending=click(review);
  assert.equal(find(own).disabled,true);
  assert.equal(find(library).disabled,true);
  root.replaceChildren();
  finish({titles:['Foo'],folder:'Foo',size:12,key:'preview'});
  await pending;
  assert.deepEqual(prompts,[]);
  assert.equal(log.length,2);
});
