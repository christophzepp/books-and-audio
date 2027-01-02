'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }
const browser=JSDOM?test:test.skip;
const task='maintenance.kopia';
const route={profile:'abc',provider:'Cloud',local:false,model:'Modell',role:'primary',code:'ready',priced:false,limited:false};
const activity={task,at:1,profile:route.profile,model:route.model,status:'ok',route:'primary',basis:'unknown',cost:0,tokens:87,revision:1,latency:63};
const usage={cost:0,unknown:1,reserved:0,estimate:0,provider:0,legacy:0,cache:1,saved_tokens:87,avoided:0,avoided_unknown:1};
function setup(t){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/ai22.js'),'utf8'));
  const calls=[];
  const data={areas:{maintenance:'Wartung'},profiles:{abc:{id:'abc',name:'Cloud',provider:'OpenAI',local:false,url:'https://example.invalid',
    tested:{Modell:{json:true}},models:['Modell'],daily:0,revision:'r',spentDay:0}},defaults:{},mcp:{requests:[],allowed:[]},
    tasks:{[task]:{effective:route,target:route,revision:1,fields:['diagnosis'],grants:[{...route,revision:'r'}],tools:[],
      fallback:[],mode:'hint',selection:'own',instruction:'Anweisung',rounds:0}},
    health69:{[task]:{owner:task,incidentOnly:true,incident:true,live:activity,code:'ready',usable:true,routes:[route]}},
    errors:{},attempts:[activity],totals:[{...activity,...usage,attempts:2,failures:0}],pending:0,
    budget46:{day:0,month:0,spentDay:0,spentMonth:0,rates:[],usageDay:usage,usageMonth:usage}};
  async function call(action,p){
    calls.push({action,p});
    if(action==='state')return data;
    if(action==='check69.preview')return {data:{issue:'Fiktives Beispiel'},system:'Anweisung',routes:[route],preview_id:'sig'};
    if(action==='check69.run')return {...activity,ok:true,reason:'<img> Hinweis',provider:'Cloud'};
    throw new Error('unexpected command');
  }
  const button=text=>[...root.querySelectorAll('button')].find(btn=>btn.textContent===text);
  return {data,calls,root,button,draw:()=>w.BAai22(root,call,task)};
}
browser('Aufgabencheck sendet erst nach sichtbarer Vorschau und genau einmal',async t=>{
  const h=setup(t);await h.draw();
  assert.equal(h.calls.length,1);
  assert.match(h.root.textContent,/Kopia-Sicherungsnachweis/);
  assert.equal(h.button('Funktionstest jetzt ausführen'),undefined);
  await h.button('Funktionstest vorbereiten').onclick();
  assert.equal(h.calls.at(-1).action,'check69.preview');
  assert.match(h.root.textContent,/Fiktives Beispiel/);
  assert.match(h.root.textContent,/Cloud · Modell · extern/);
  const run=h.button('Funktionstest jetzt ausführen');
  run.click();run.click();
  await new Promise(f=>setImmediate(f));
  assert.equal(h.calls.length,3);
  assert.deepEqual(JSON.parse(JSON.stringify(h.calls.at(-1))),{action:'check69.run',p:{task,preview_id:'sig',confirmed:true}});
  assert.equal(h.root.querySelector('img'),null);
  assert.match(h.root.textContent,/<img> Hinweis/);
  assert.equal(h.button('Funktionstest jetzt ausführen'),undefined);
});
browser('Konfiguration, Anbieterpreis und unbekannte Cache-Ersparnis bleiben unterscheidbar',async t=>{
  const h=setup(t);await h.draw();
  await h.button('Funktionsprüfung').onclick();
  assert.match(h.root.textContent,/Kein Preis hinterlegt/);
  await h.button('Prüfen').onclick();
  assert.ok(h.button('Funktionstest vorbereiten'));
  await h.button('Verbrauch und Fehler').onclick();
  assert.match(h.root.textContent,/Kosten unbekannt/);
  assert.match(h.root.textContent,/87 Tokens · Betrag unbekannt/);
  assert.doesNotMatch(h.root.textContent,/undefined|NaN/);
  assert.equal(h.calls.length,1);
});
browser('Fehlende Freigabe bietet keinen sendenden Funktionstest an',async t=>{
  const h=setup(t);
  Object.assign(h.data.health69[task],{code:'denied',usable:false,routes:[{...route,code:'denied'}]});
  h.data.errors.denied='Freigabe fehlt';
  await h.draw();
  assert.match(h.root.textContent,/Freigabe fehlt/);
  assert.equal(h.button('Funktionstest vorbereiten'),undefined);
});
