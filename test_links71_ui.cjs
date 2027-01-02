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

browser('12 · DAV-Konflikt öffnet das betroffene Paar',async t=>{
  const {w,root}=start(t,'attention49','dav26');
  const id='a'.repeat(20);
  await w.BAattention49(root,async()=>({total:1,at:400,counts:{critical:1},items:[{
    title:'Kalender',group:'critical',page:'cardcal26',reason:'Konflikt',at:400,dav71:id,
    notices71:[{level:'critical',at:360}]}], check:{}}));
  assert.match(root.textContent,/Letzte Meldung/);
  root.querySelector('a[href="#cardcal26"]').click();
  assert.equal(w.BAdavFocus71,id);
  root.id='dav26';
  w.api=async()=>({available:true,running:true,accounts:[],history:[],pairs:[
    {id,name:'Prüfpaar',labels:['A','B'],collections:[['a','b','c','both','manual']],schedule:'off',service:'contacts'}]});
  await w.BAdav26.open();
  assert.equal(w.document.activeElement.dataset.focus71,'1',root.textContent);
  assert.match(w.document.activeElement.textContent,/Prüfpaar/);
  assert.equal(w.BAdavFocus71,undefined);
});

browser('14 · KI-Übersicht liest die Zähler der Startseite ohne Rohdaten',async t=>{
  const {w}=start(t,'modules22','admin_context22');
  const state={authenticated:true,status:{summary:{healthy:true}}};
  const overview70={host:true,current:true,counts:{problems_open:6,maintenance_open:5,forecasts:1},
    decisions:{PRIVAT:'nicht übertragen'},waiting:2};
  Object.assign(w,{$:id=>w.document.getElementById(id),state,formatDate:String,
    blockedBooks:()=>[],podcastIssues:()=>[],api:async(url,body)=>{
      if(body)return {id:body.id};
      if(url!=='/api/modules')return {state:'done',result:{requests:[]}};
      return {overview70};
    }});
  const data=()=>JSON.stringify(w.BAadminCases('overview',state));
  assert.match(data(),/Wartungsstand unbekannt/);
  await w.BAopen('overview');
  assert.match(data(),/Serverzeitplan.*Befunde 6.*Wartungsaufgaben 5.*Prognosehinweise 1/);
  assert.doesNotMatch(data(),/PRIVAT|Gesamtprüfung bestanden/);
  w.BAreset();
  assert.match(data(),/Wartungsstand unbekannt/);
});
