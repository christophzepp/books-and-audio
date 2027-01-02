'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try {({JSDOM}=require('jsdom'));}catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
browser('Datenbankabdeckung und getrennte Zeitpläne ohne Wiederherstellungszugriff',async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'https://invalid.local/'});
  t.after(()=>dom.window.close());
  const w=dom.window, main=w.document.querySelector('main');
  w.fetch=()=>assert.fail('kein Netz');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/account25.js'),'utf8'));
  const calls=[];
  w.api=async(url,p)=>{
    assert.equal(url,'/api/backup');
    calls.push(p.action);
    if(p.action==='preview')return {
      diff:[{name:'sync/maintenance-schedule.json',state:'geändert'},{name:'system/schedule',state:'unverändert'}],
      approvals:[{name:'control/admin.sqlite/podcast27.routes',state:'geändert'}]};
    return {config:{},stale:{},files:{database:[],settings:[{name:'archiv',size:1024,modified:800}]},
      database71:{archive:'db.zip',verified:true,external:['Tracking','Private Aufgaben','Schlüssel'],
        databases:[{name:'control/admin.sqlite',current:true,included:true},
          {name:'music.sqlite',current:true,included:false}]}};
  };
  const add=(parent,tag,text='')=>{
    const v=w.document.createElement(tag);v.textContent=text;parent.append(v);return v;
  };
  w.BABackup25({section:()=>main,add,input:p=>add(p,'input'),credentials:()=>assert.fail('kein Schreibzugriff'),
    button:(p,label,callback)=>{add(p,'button',label).onclick=callback;}});
  const click=name=>[...main.querySelectorAll('button')].find(x=>x.textContent===name).onclick();
  await click('Archive und Zeitplan laden');
  assert.match(main.textContent,/isoliert wiederhergestellt/);
  assert.match(main.textContent,/control\/admin.sqlite · enthalten/);
  assert.match(main.textContent,/music.sqlite · fehlt im Archiv/);
  assert.match(main.textContent,/Tracking.*Private Aufgaben.*Schlüssel/);
  await click('Import simulieren');
  assert.match(main.textContent,/Fortschrittsabgleich und Hörspielzeitplan · geändert/);
  assert.match(main.textContent,/Serverwartung und Berichte · unverändert/);
  assert.match(main.textContent,/Podcastzuordnungen · geändert/);
  assert.deepEqual(calls,['state','preview']);
});
