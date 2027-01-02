'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try{({JSDOM}=require('jsdom'));}
catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
const source=fs.readFileSync(path.join(__dirname,'admin_static/maintenance22.js'),'utf8');
const at=Date.parse('2027-01-02T02:30:45Z')/1000;
const panelSelector='section[aria-labelledby="media62-report"]';
const file={name:'Sonate <img src=x>.flac',reason:'probe',at:at-45,count:3,key:'a'.repeat(24)};
const status={at,limits:19,recent:4,last:at-30,total:3,pause:at+270,partial:false,stale:false,
  files:[file,{...file,name:'Teil.mp4',reason:'invalid'},{...file,name:'Film.mkv',reason:'truncated'}]};
async function mount(t,media62,night62){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  const w=dom.window, root=w.document.querySelector('main');
  t.after(()=>w.close());
  w.Date.now=()=>at*1000;
  w.fetch=()=>assert.fail('kein Netzwerk');
  w.eval(source);
  await w.BAmaintenance22(root,async(action)=>{
    assert.equal(action,'status');
    return {config:{zone:'Europe/Berlin'},managed40:{connected:false},night36:{},host:{night62},media62};
  });
  return root;
}

browser('Der Nachtlauf zeigt die Überlastungen und die tatsächliche Abfragepause in Ortszeit.',async t=>{
  const root=await mount(t,status);
  const panel=root.querySelector(panelSelector);
  assert.match(panel.textContent,/19 in 24 Stunden · 4 in den letzten 5 Minuten/);
  assert.match(panel.textContent,/pausiert MusicBrainz-Abfragen bis .*03:35:15.*Europe\/Berlin/);
  assert.match(panel.textContent,/Letzte Überlastung am .*03:30:15/);
  assert.match(panel.textContent,/Auffällige Dateien · 3 von 3/);
  assert.match(panel.textContent,/belegen keinen Defekt/);
  assert.match(panel.textContent,/verändert oder löscht keine Dateien/);
  assert.equal(panel.querySelector('button,input,textarea,img,a'),null);
  const rows=[...panel.querySelectorAll('tbody tr')].map(tr=>[...tr.cells].map(c=>c.textContent));
  assert.deepEqual(rows.map(row=>row[1]),['Keine Streams erkannt','Ungültige Daten','Unvollständige Datei']);
  assert.equal(rows[0][0],file.name);
  assert.equal(rows[0][2],'3');
  assert.match(rows[0][3],/03:30:00/);
  assert.ok(!panel.textContent.includes(file.key));
});

browser('Ein Teilbericht ist als veraltet und unvollständig erkennbar. Höchstens 100 Dateinamen erscheinen.',async t=>{
  const root=await mount(t,{...status,stale:true,partial:true,pause:at-1,total:112,
    files:Array.from({length:112},(_,i)=>({...file,name:'Test-'+i+'.flac'}))});
  const panel=root.querySelector(panelSelector);
  assert.match(panel.textContent,/veraltet/);
  assert.match(panel.textContent,/Protokoll ist unvollständig/);
  assert.match(panel.textContent,/Keine Abfragepause/);
  assert.match(panel.textContent,/100 von 112/);
  assert.equal(panel.querySelectorAll('tbody tr').length,100);
  assert.doesNotMatch(panel.textContent,/Test-100\.flac/);
});

browser('Ein fehlender Bericht, ein unbekannter Pausenstatus und gemessene Nullwerte bleiben unterscheidbar.',async t=>{
  const older=await mount(t);
  assert.equal(older.querySelector(panelSelector),null);
  const missing=(await mount(t,{stale:true,pause:null})).querySelector(panelSelector);
  assert.match(missing.textContent,/Abfragepause für MusicBrainz unbekannt/);
  assert.match(missing.textContent,/Noch kein Protokollbericht/);
  assert.doesNotMatch(missing.textContent,/0 in 24 Stunden|Invalid Date|undefined|NaN/);
  const empty=(await mount(t,{...status,files:[],limits:0,recent:0,last:0,total:0,pause:0})).querySelector(panelSelector);
  assert.match(empty.textContent,/0 in 24 Stunden · 0 in den letzten 5 Minuten/);
  assert.match(empty.textContent,/keine auffälligen Dateien/);
  assert.doesNotMatch(empty.textContent,/Letzte Überlastung|1970/);
});

browser('Nachholungen und die zeitliche Obergrenze bleiben vom Jellyfin-Bericht getrennt.',async t=>{
  const report={started:1798837206.001922,items:{tdarr_video:'caught_up',readarr_files:'native_success',
    bookshelf_files:'native_end_only',neutarr_tail:'next_slot',extra:'<img src=x>'},
    budget:{initial:1798844100,deadline:1798844400,limit:1798850000,steps:1,reason:'extended',pressure:false}};
  const root=await mount(t,status,report);
  const rows=[...root.querySelectorAll('tbody tr')].map(tr=>[...tr.cells].map(c=>c.textContent));
  assert.deepEqual(rows.slice(0,4),[
    ['Tdarr','Nachgeholt'],['Readarr','Eigener Dienstplan erfolgreich'],
    ['Bookshelf','Dienst meldet Ende, Erfolg offen'],['NeutArr Nachsuche','Im nächsten regulären Fenster erneut prüfen']
  ]);
  assert.match(root.textContent,/Zeit bei bestätigtem Fortschritt verlängert/);
  const local=t=>new Date(t*1000).toLocaleString('de-DE',{timeZone:'Europe/Berlin',dateStyle:'short',timeStyle:'short'});
  assert.ok(root.textContent.includes('Frist '+local(report.budget.deadline)+' · Grenze '+local(report.budget.limit)));
  assert.doesNotMatch(root.querySelector(panelSelector).textContent,/Nachgeholt|Verlängerung/);
  assert.equal(root.querySelector('img'),null);
});
