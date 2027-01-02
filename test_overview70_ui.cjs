'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try {({JSDOM}=require('jsdom'));}catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
function start(t,...names){
  const dom=new JSDOM('<main id="extra-overview"></main>',{runScripts:'outside-only',url:'https://invalid.local/'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.fetch=()=>assert.fail('kein Netz');
  for(const name of names)w.eval(fs.readFileSync(path.join(__dirname,'admin_static',name+'.js'),'utf8'));
  return {w,root:w.document.querySelector('main')};
}

browser('Startseite zeigt den Serverplan, Befunde und fehlende Messwerte getrennt',async t=>{
  const {w,root}=start(t,'modules22');
  Object.assign(w,{$:id=>w.document.getElementById(id),state:{authenticated:true},formatDate:String,
    blockedBooks:()=>[],podcastIssues:()=>[],api:async(url,body)=>{
      if(body)return {id:body.id};
      if(url!=='/api/modules')return {state:'done',result:{requests:[]}};
      return {timeline:{decisions:{Lokal:'Veraltet'}},overview70:{host:true,current:false,
        counts:{problems_open:4,maintenance_open:3,unverified:2,forecasts:1,delivery_open:0},
        decisions:{SnapRAID:'Beleg fehlt'}}};
    }});
  await w.BAopen('overview');
  assert.match(root.textContent,/Wartung auf dem Server/);
  assert.match(root.textContent,/Kein aktueller Zeitplanbeleg/);
  assert.match(root.textContent,/Offene Befunde · 4/);
  assert.match(root.textContent,/SnapRAID · Beleg fehlt/);
  assert.doesNotMatch(root.textContent,/Veraltet/);
  assert.ok(root.querySelector('a[href="#problems68"]'));
});

browser('Handlungsbedarf öffnet den richtigen Berichtskanal ohne neuen Versand',async t=>{
  const {w,root}=start(t,'attention49','maintenance22');
  await w.BAattention49(root,async(action)=>{
    assert.equal(action,'attention49_list');
    return {total:1,at:400,counts:{critical:1},items:[{title:'Testkanal',group:'critical',
      page:'maintenance22',reports70:true,reason:'Fehler',at:400}],check:{}};
  });
  const a=root.querySelector('a[href="#maintenance22"]');
  assert.ok(a);
  a.click();
  root.replaceChildren();
  await w.BAmaintenance22(root,async action=>{
    assert.equal(action,'status');
    return {config:{zone:'Europe/Berlin',reports:{daily:'08:00',channels:[],schema:{}}},
      channels70:[{channel:'Testkanal',kind:'ntfy',state:'failed',seq:92,stamp:400}],
      managed40:{connected:false},night36:{},host:{}};
  });
  assert.match(root.textContent,/Testkanal · ntfy · #92.*Abgelehnt/);
  assert.match(root.textContent,/Empfang auf dem Gerät/);
  assert.equal(w.BAreports70,undefined);
});

browser('Lidarr-Zielbeleg ist bis zur richtigen Fallseite verknüpft',async t=>{
  const {w,root}=start(t,'problems68');
  w.BAcase70='target';
  await w.BAproblems68(root,async(action,payload)=>{
    assert.equal(action,'problems68_status');
    assert.equal(payload.focus70,'target');
    return {config:{media:'off',catalog:'off',night:'off',server:'observe',ai:'off',library:'observe'},
      open:45,total:45,offset:40,revision:'r',entries:[{state:'review',area:'library',
      title:'Test',id:'target',job70:'job-71',reason:'Fehlt'}],server:{connected:true,jobs:[],
      history:[{kind:'host',id:'fall-2',state:'failed',at:400,message:'Fehler'}]}};
  });
  assert.match(root.textContent,/fall-2/);
  assert.match(root.textContent,/41–41 von 45/);
  const a=[...root.querySelectorAll('button')].find(e=>e.textContent==='Lidarr-Zielprüfung öffnen');
  await a.onclick();
  assert.equal(w.BAfocusMusic70,'job-71');
  assert.equal(w.location.hash,'#music22');
});
