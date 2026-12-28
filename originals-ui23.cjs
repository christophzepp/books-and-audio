// Manual integration test. Run with Node 24, jsdom 26, and PYTHON pointing to the project venv.
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
const assert=require('node:assert/strict');
const {JSDOM}=require('jsdom');
const html=fs.readFileSync('admin_static/index.html','utf-8');
const env=fs.mkdtempSync(path.join(os.tmpdir(),'ba-originals-'));
const dom=new JSDOM(html,{url:'http://localhost:8790/',runScripts:'outside-only'});
const w=dom.window,doc=w.document;
const container=doc.createElement('main');doc.body.append(container);
const calls=[];
const invoke=(module)=>async(action,body={})=>{
  calls.push(action);
  const out=execFileSync(process.env.PYTHON||'python3',['-B','-c',[
    'import sys,json,unittest.mock,socket',
    'from cryptography.fernet import Fernet',
    'from operations22 import Operations',
    'from runtime22 import context',
    'import music22,ai22',
    'ctx=context(Operations(sys.argv[1],b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="))',
    'ctx["media_allowed"]=lambda:False',
    'if sys.argv[3]=="lost_response":',
    ' import arr23',
    ' ctx["ops"].put(arr23.UNRESOLVED,[dict(at=12345678,tool="trigger_scan",target="Testziel",service="lidarr",id="sample")])',
    ' print("{}")',
    ' sys.exit()',
    'if sys.argv[3]=="seed":',
    ' with music22.database(ctx) as db:',
    '  db.config["enabled"]=True',
    '  db.put("config",db.config)',
    '  for i in ("1","2"):',
    '   row=music22.queue_record(dict(id=int(i),status="completed",title="Album "+i,downloadId="download-"+i,artistId=int(i),albumId=3,outputPath="/local/input/"+i))',
    '   db.save(dict(id=i,row=row,config=music22.digest(db.config),input_files=[i+".flac"],plan={"triage":"mapping"}),"review","close mismatch")',
    ' print("{}")',
    ' sys.exit()',
    'with unittest.mock.patch.object(socket,"getaddrinfo",side_effect=AssertionError("network on render")):',
    ' result={"music":music22,"ai":ai22}[sys.argv[2]].handle(sys.argv[3],json.load(sys.stdin),ctx)',
    ' print(json.dumps(result))'
  ].join('\n'),env,module,action],{input:JSON.stringify(body),encoding:'utf8'});
  return JSON.parse(out);
};
for(const tag of doc.querySelectorAll('script[src]')){
  const name=tag.getAttribute('src');
  if(name!=='/app.js' && name!=='/modules22.js')w.eval(fs.readFileSync('admin_static'+name,'utf-8'));
}
const button=(txt,root=container)=>[...root.querySelectorAll('button')].find(x=>x.textContent.startsWith(txt));
const expand=async text=>{
  const summary=[...container.querySelectorAll('summary')].find(x=>x.textContent.startsWith(text));
  assert.ok(summary,text);
  const d=summary.parentElement;
  d.open=true;
  await d.ontoggle();
  assert.ok(d.textContent.length>text.length+45,d.textContent);
  assert.ok(d.querySelector('input,button,select'),d.textContent);
  return d;
};
(async()=>{
  await w.BAmusic22(container,invoke('music'));
  assert.equal(container.querySelectorAll('.music-overview23 button').length,4);
  const pack=await expand('Importregeln, Zuordnung');
  const origins=await expand('Herkunft und Prüfung');
  assert.equal(origins.querySelectorAll('article .good').length,9);
  assert.equal(origins.querySelectorAll('a').length,0);
  assert.equal(origins.querySelectorAll('article').length,9);
  for(const entry of origins.querySelectorAll('article')){
    assert.ok(entry.querySelector('button'));
    assert.match(entry.textContent,/Quellstand [a-f0-9]{12}/);
  }
  await button('Regeln laden',pack).onclick();
  await expand('Bibliothek, Suche');
  const prep=await expand('Eingänge, Metadaten');
  const consolePane=[...prep.querySelectorAll('summary')].find(x=>x.textContent.startsWith('Beets-Konsole')).parentElement;
  await button('Arbeitskopien laden',consolePane).onclick();
  assert.ok(button('Titelliste',consolePane));
  await expand('Warteschlange und Bereinigung');
  await button('Protokollregeln anzeigen').onclick();
  assert.ok(calls.includes('cleanup_care_plus_logging'));
  assert.ok(button('Protokollregeln anwenden'));
  await expand('Empfehlungen und weitere Quellen');
  const arr31=await expand('Importfreigaben und Bereinigung');
  assert.ok(calls.includes('discovery_arr31_state'));
  assert.ok(!arr31.querySelector('[role=alert]')?.textContent);
  const credentials=await expand('Katalogzugänge und eigene Aufnahmen');
  assert.ok(calls.includes('discovery_provider31_state'));
  assert.match(credentials.textContent,/SQLite/);
  assert.ok(button('Neu laden',credentials));
  const lc=await expand('Fehlimporte und');
  assert.equal(lc.querySelectorAll('[type=url],[type=password],a,iframe').length,0);
  lc.querySelector('[type=number]').value=7;
  await button('Fristen speichern',lc).onclick();
  assert.equal(lc.querySelector('[type=number]').valueAsNumber,7);
  assert.ok(!lc.querySelector('[role=alert]')?.textContent);
  await button('Medienwerkzeuge öffnen',origins).onclick();
  assert.equal(w.location.hash,'#ai22');
  await invoke('ai')('lost_response');
  await w.BAai22(container,invoke('ai'));
  assert.ok([...container.querySelectorAll('summary')].find(x=>x.textContent.startsWith('Medienserver und Downloadclients')).parentElement.open);
  const panel=await expand('Medienserver und Downloadclients');
  assert.equal(panel.querySelector('select').options.length,23);
  assert.match(panel.textContent,/44 Werkzeuge/);
  const action=button('Ausgeführt',panel);
  assert.ok(action);
  const entry=action.closest('article');
  assert.match(entry.textContent,/Testziel/);
  entry.querySelector('[type=checkbox]').checked=true;
  w.confirm=()=>true;
  await action.onclick();
  assert.ok(calls.includes('arr.reconcile'));
  assert.doesNotMatch(panel.textContent,/Offene Übertragungen/);
  assert.match(panel.textContent,/Manuell als ausgeführt bestätigt/);
  const filter=panel.querySelector('[type=search]');
  filter.value='radarr';
  filter.oninput();
  assert.match(panel.textContent,/Keine passenden Aufrufe/);
  const audit=[...panel.querySelectorAll('summary')].find(x=>x.textContent.startsWith('Änderungsarchiv')).parentElement;
  await button('Durchsuchen',audit).onclick();
  assert.ok(calls.includes('arr.audit'));
  audit.querySelector('select').value='logs';
  await button('Durchsuchen',audit).onclick();
  assert.ok(calls.includes('arr.logs'));
  await button('Aufgaben').onclick();
  const musicTask=[...container.querySelectorAll('tr')].find(r=>r.textContent.includes('Doppelte Arbeitskopien aussondern'));
  assert.ok(musicTask);
  await button('Einstellen',musicTask).onclick();
  const policy=[...container.querySelectorAll('h3,h4,summary')].find(n=>n.textContent.includes('Löschberechtigung für doppelte Arbeitskopien')).parentElement;
  assert.equal(policy.querySelector('select').value,'off');
  assert.ok(!calls.includes('discard'));
  assert.ok(!calls.includes('arr.apply'));
  assert.ok(!container.querySelector('[role=alert]')?.textContent);
  await invoke('music')('seed');
  await w.BAmusic22(container,invoke('music'));
  const second=[...container.querySelectorAll('summary')].find(x=>x.textContent.endsWith('· Album 2'));
  assert.ok(second,'second music job');
  await button('Zuordnung und Wiederholung',second.parentElement).onclick();
  const held=[...container.querySelectorAll('summary')].find(x=>x.textContent.startsWith('Fehlimporte und')).parentElement;
  assert.ok(held.open);
  assert.equal(held.querySelector('select').value,'2');
  await button('Einzeltitel mit Diskografie',held).onclick();
  const compare=[...container.querySelectorAll('summary')].find(x=>x.textContent.startsWith('Diskografie vergleichen')).parentElement;
  assert.ok(compare.open);
  assert.match(compare.textContent,/2\.flac/);
  assert.doesNotMatch(compare.textContent,/1\.flac/);
  assert.ok(!container.querySelector('[role=alert]')?.textContent);
  for(const name of ['imports.settings','discovery_plus_state','cleanup_care_status','helpers.state','helpers.configure','arr.state'])
    assert.ok(calls.includes(name),name);
  console.log('Integration passed',calls.join(', '));
})().finally(()=>{dom.window.close();fs.rmSync(env,{recursive:true,force:true})}).catch(e=>{console.error(e);process.exitCode=1;});
