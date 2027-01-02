'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try {({JSDOM}=require('jsdom'));}catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
function start(t,name){
  const dom=new JSDOM('<main id="extra-overview"></main>',{runScripts:'outside-only',url:'https://invalid.local/'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.fetch=()=>assert.fail('kein Netz');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static',name+'.js'),'utf8'));
  return {w,root:w.document.querySelector('main')};
}

browser('Wartezahlen bleiben von Fehlern und laufenden Aufträgen getrennt',async t=>{
  const {w,root}=start(t,'modules22');
  const overview70={host:true,current:true,counts:{maintenance_open:0,unverified:0,forecasts:0},
    host_jobs:{pending:1,running:2,planned:1,confirmed:0},waiting:1};
  Object.assign(w,{$:id=>w.document.getElementById(id),state:{authenticated:true},formatDate:String,
    blockedBooks:()=>[],podcastIssues:()=>[],api:async(url,body)=>{
      if(body)return {id:body.id};
      if(url!=='/api/modules')return {state:'done',result:{requests:[]}};
      return {overview70};
    }});
  await w.BAopen('overview');
  assert.match(root.textContent,/Wartende Schritte · 1/);
  assert.match(root.textContent,/1 vorgemerkt · 2 laufend · 1 eingeplant · 0 bestätigt/);
  overview70.current=false;
  await w.BAopen('overview');
  assert.match(root.textContent,/Wartende Schritte · unbekannt/);
  assert.doesNotMatch(root.textContent,/2 laufend/);
});

browser('Ein gespeicherter Abschluss zeigt sein Messalter und die Rückstellung',async t=>{
  const {w,root}=start(t,'maintenance22');
  const jobs=Object.fromEntries(['media-nightly','stacks-backup','snapraid-guard','storage-maintenance-retry']
      .map(k=>[k,{enabled:true,status:'done'}]));
  await w.BAmaintenance22(root,async action=>{
    assert.equal(action,'status');
    return {config:{zone:'Europe/Berlin',reports:{daily:'08:00'}},night36:{},host:{},
      managed40:{connected:true,ready:true,jobs,updated:1181,completion71:{historical:true,checked:1000,
        snapraid:{status:'unchanged',equal:4,restarted:1,finished:900},
        lidarr:{status:'deferred',cause:'storage',finished:980}}},
      night69:{enabled:false,facts:{snapraid:'archived',storage:'archived',lidarr_tail:'expired'}}};
  });
  assert.match(root.textContent,/keine aktuelle Messung.*181 s alt/);
  assert.match(root.textContent,/Speicherwartung früherer Abschluss belegt/);
  assert.match(root.textContent,/Rückstellung · Speicher gesperrt/);
  assert.doesNotMatch(root.textContent,/fehlt ein bestätigter SnapRAID-Abschluss/);
});
