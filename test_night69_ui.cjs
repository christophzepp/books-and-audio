'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try {({JSDOM}=require('jsdom'));}
catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
async function setup(t,enabled){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.fetch=()=>assert.fail('kein Netzwerk');
  for(const name of ['maintenance22','night65']){
    w.eval(fs.readFileSync(path.join(__dirname,'admin_static',name+'.js'),'utf8'));
  }
  const calls=[];
  await w.BAmaintenance22(root,async(action,payload)=>{
    if(action==='status')return {
      config:{zone:'Europe/Berlin',reports:{daily:'08:00'}},revision:'v1',
      managed40:{connected:false},night36:{},host:{},night65:{error:'Hostmodul fehlt.'},
      night69:{enabled,auto:enabled,facts:{snapraid:'unverified',backup:'verified',unresolved:1},
        daily:{ok:true,text:'<img src=x>',at:1798891200}}
    };
    calls.push(action);
    assert.equal(payload.revision,'v1');
    return {ok:true,model:'Beispiel',text:'Antwort '+action+' <script>bad()</script>'};
  });
  const button=text=>[...root.querySelectorAll('button')].find(row=>row.textContent===text);
  return {root,calls,button};
}
browser('Beide KI-Aufgaben sind auch im aktiven Hostmodus ohne Prognose erreichbar.',async t=>{
  const {root,calls,button}=await setup(t,true);
  assert.match(root.textContent,/Kopia bestätigt/);
  assert.match(root.textContent,/SnapRAID Beleg fehlt/);
  assert.match(root.textContent,/Hostmodul fehlt/);
  assert.deepEqual(calls,[]);
  await button('Zeitplan prüfen').onclick();
  assert.match(root.textContent,/Antwort suggest/);
  await button('Letzte 24 Stunden zusammenfassen').onclick();
  assert.match(root.textContent,/Antwort summary69/);
  assert.deepEqual(calls,['suggest','summary69']);
  assert.equal(root.querySelector('script,img'),null);
});
browser('Ohne KI-Freigabe bleiben die Belege sichtbar.',async t=>{
  const {root,calls,button}=await setup(t,false);
  assert.match(root.textContent,/Probleme und Reparaturen/);
  assert.match(root.textContent,/SnapRAID Beleg fehlt/);
  assert.equal(button('Zeitplan prüfen'),undefined);
  assert.equal(button('Letzte 24 Stunden zusammenfassen'),undefined);
  assert.deepEqual(calls,[]);
});
