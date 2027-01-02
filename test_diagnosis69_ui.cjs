const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }

(JSDOM?test:test.skip)('Ergebnisnachweis, Lernhinweis und Diagnose bleiben an den Fall gebunden', async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/problems68.js'),'utf8'));
  const calls=[];
  const data={config:{media:'review',server:'observe',catalog:'off',library:'observe',night:'observe',
    ai:'review',limit:4,interval:90,audio:'de',subtitles:'en',master:'arr',master_episode:'inherit',master_movie:'inherit'},
    entries:[{title:'Dateifehler',area:'media',id:'case',rev:'proof',reason:'Zeitstempelfehler',state:'resolved',
      task:'video.remux',receipt:{at:100,message:'Laufzeit stimmt',verified:true,decision:'approved',source:'adapter'},
      ai:{ok:true,text:'<img src=x>',basis:'unknown',model:'Beispiel',cost:0},canLearn:true}],
    examples:[{key:'signature',reason:'Fehler',proposal:'Spuren prüfen',at:10,rev:'version'}],
    total:1,open:0,revision:'rules'};
  w.confirm=()=>true;
  await w.BAproblems68(root,async(action,p)=>{
    calls.push({action,p});
    return action==='problems68_status'?data:{ok:true};
  });
  const button=text=>[...root.querySelectorAll('button')].find(b=>b.textContent===text);
  assert.equal(calls.length,1);
  assert.equal(root.querySelector('img'),null);
  for(const name of ['Preis unbekannt','Laufzeit stimmt','Erfolg geprüft','video.remux','Nachtlauf','Musik, Bücher und Podcasts'])
    assert.ok(root.textContent.includes(name));
  for (const [label,action,id,rev] of [
    ['Ergebnis mit KI prüfen','outcome','case','proof'],
    ['Korrektur als Hinweis merken','learn','case','proof'],
    ['Hinweis entfernen','forget','signature','version']]){
    await button(label).onclick();
    const result=calls.at(-2);
    assert.equal(result.action,'problems68_'+action);
    assert.deepEqual({...result.p},{revision:'rules',confirm:true,id,rev});
  }
  assert.equal(button('Maßnahme freigeben'),undefined);
  data.config.ai='off';
  await button('Aktualisieren').onclick();
  assert.equal(button('Ergebnis mit KI prüfen'),undefined);
});

(JSDOM?test:test.skip)('Musikvorschau zeigt Modell, Konfidenz, Korrektur und Fingerabdrücke',async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/audio66.js'),'utf8'));
  const calls=[];
  w.BAaudio66Job(root,async (action,p)=>{
    calls.push(action);
    return {tracks:[{artist:'A',title:'B',duration:100,match:{},recognition:{
      artist:'<img>',title:'Titel',corrected:true,status:'ok',confidence:91,model:'Testmodell',
      sound:'cached',external:'ok',matches:2,recordings:1,cached:true}}]};
  },{id:'one'});
  assert.equal(calls.length,0);
  await root.querySelector('button').onclick();
  for(const name of ['Testmodell','91 %','2 Treffer','AcoustID','Dateikorrektur','Cachetreffer'])
    assert.ok(root.textContent.includes(name));
  assert.equal(root.querySelector('img'),null);
  assert.deepEqual(calls,['audio66_preview']);
});

(JSDOM?test:test.skip)('Einzelner Folgenhinweis verlangt Bestätigung und übergibt nur den Beleg',async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/series22.js'),'utf8'));
  const calls=[];
  await w.BAseries22(root,async (action,p)=>{
    calls.push([action,p]);
    if(action==='numbering69')return {ok:true,model:'Test',text:'Mehrfachausgabe prüfen'};
    return {config:{sources:{},rules:[]},counts:{},summary:{},progress:{},history:[],libraries:[],numbering:1,
      total:1,entries:p.view==='numbering'?[{code:'series_gap',series:'Reihe',title:'4',proof:'digest'}]:[]};
  });
  const click=text=>[...root.querySelectorAll('button')].find(b=>b.textContent.includes(text)).onclick();
  await click('Folgen und Lücken prüfen');
  w.confirm=()=>false;
  await click('Folgenhinweis mit KI prüfen');
  assert.equal(calls.length,2);
  w.confirm=()=>true;
  await click('Folgenhinweis mit KI prüfen');
  assert.equal(calls.at(-1)[0],'numbering69');
  assert.deepEqual({...calls.at(-1)[1]},{proof:'digest',confirmed:true});
  assert.ok(root.textContent.includes('Mehrfachausgabe prüfen'));
});
