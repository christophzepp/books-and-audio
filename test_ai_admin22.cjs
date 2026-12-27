'use strict';
const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const test=require('node:test');
const context=vm.createContext({window:{}});
vm.runInContext(fs.readFileSync(__dirname+'/admin_static/admin_context22.js','utf8'),context);
const cases=context.window.BAadminCases;
const secret='PRIVATE-fixture';
function project(page,input,task=page) {
  const snapshot=JSON.stringify(input);
  const items=cases(page,input);
  assert.equal(JSON.stringify(input),snapshot);
  assert.equal(items.length,1);
  assert.equal(items[0].task,'admin.'+task);
  assert.equal(items[0].key,page);
  assert.ok(items[0].label);
  assert.ok(!JSON.stringify(items).includes(secret));
  for (const [k,v] of Object.entries(items[0].data)){
    assert.ok(['count','status','evidence','issue','reason','errors','warnings','service','operation','resource','schedule'].includes(k));
    assert.ok(Number.isSafeInteger(v) || (typeof v==='string' && v.length<=1200));
  }
  return items[0].data;
}

test('no cases for unsupported pages or missing snapshots',()=>{
  for (const page of ['__proto__','overview','activity','connections','folders','schedule','events','podcasts'])
    assert.equal(cases(page,{}).length,0);
  assert.equal(cases('events',{events:[]}).length,0);
  assert.equal(cases('connections',{connections:{profiles:[],schemas:{}}}).length,0);
  assert.equal(cases('folders',{folders:{rows:[],access_roots:[]}}).length,0);
  assert.match(project('folders',{folders:{unavailable:true}}).status,/nicht verfügbar/);
});

test('overview distinguishes pause, stale status and pending checks without copying content',()=>{
  const data=project('overview',{status:{stale:true,paused:true,admin:{reason:secret},
    summary:{healthy:false,blocked:1,podcasts_blocked:4},podcasts:{enabled:true,file_checks_pending:12,pine_waiting:3,
      fatal:secret,episodes:[{title:secret}]},restore_drill:{state:'passed',schedule:{state:'not_running'}}}});
  assert.match(data.status,/Veraltete Rückmeldung.*Pause ja.*überfällig/);
  assert.match(data.issue,/Gesperrte Folgen 4.*Offene Zuordnungen 3.*Dateiprüfungen 12/);
});

test('log summary counts failures by symptom without exposing commands, traces or raw messages',()=>{
  const events=[{kind:'review.approve',status:'success',title:secret},
    {kind:'connection.test',status:'failed',error:'DNS '+secret},
    {kind:'blocked',detail:{reason:secret+' transport failure'}},
    {kind:secret,status:'failed',error:secret,at:1,detail:{token:secret}}];
  const d=project('events',{events},'diagnose');
  assert.equal(d.count,4);
  assert.equal(d.errors,2);
  assert.equal(d.warnings,1);
  assert.match(d.evidence,/Erreichbarkeit 2.*Nicht zugeordnet 1/);
  assert.match(d.operation,/Verbindung 1/);
  assert.equal(project('events',{events:Array(120).fill(events[1])},'diagnose').count,100);
});

test('monitor and kernel are independent, missing minutes break quiet spans, duplicate active sample wins',()=>{
  const min=(at,reads=0,writes=0)=>({at,reads,writes,title:secret});
  const data=project('activity',{activity:{days:7,first_cycle:600,totals:{api:800,proofs:300,checks:1,private:secret},
    watcher:[min(600),min(660),min(780),min(840),min(840,0,1),min(900),min(960,-1)],
    kernel_watcher:[min(600,1),min(660,3)],details:[{title:secret}]}});
  assert.match(data.status,/7 Tage.*Importe 1.*API-Abfragen 800.*Nachweise 300/);
  assert.match(data.evidence,/Serverwächter 5 erfasste Minuten, davon 1 aktiv.* 2 min.*Kernel 2 erfasste Minuten, davon 2 aktiv.* 0 min/);
  const empty=project('activity',{activity:{days:1,totals:{},first_cycle:null}});
  assert.match(empty.status,/API-Abfragen unbekannt/);
  assert.match(empty.evidence,/Serverwächter keine Messdaten.*Kernel keine Messdaten/);
});

test('connection requirements depend on provider and podcast configuration, no profile names or URLs leave the browser',()=>{
  const p=(kind,active=true)=>({kind,name:secret,active,settings:{username:secret,url:secret},id:secret});
  const c={profiles:[p('audiobookshelf'),p('bookbridge'),p('pinepods',false),p(secret)],
    mapping_provider:'bookbridge',podcasts:{enabled:true,pinepods_enabled:true}};
  const data=project('connections',{connections:c,status:{services:{bookbridge:{healthy:false}}}});
  assert.match(data.evidence,/ohne aktives Profil 2.*Verbindungen 1/);
  assert.match(data.service,/BookOrbit \(optional\) fehlt.*BookBridge \(benötigt\) Prüfung nötig.*Jellyfin \(benötigt\) fehlt.*PinePods \(benötigt\) inaktiv/);
  assert.match(project('connections',{connections:{...c,podcasts:{enabled:false}}}).evidence,/ohne aktives Profil 0/);
});

test('folder failures use allowlisted reasons only and retain the distinction between absent and inactive profiles',()=>{
  const r={kind:'ebooks',name:secret,active:true,paths:{worker:secret},check:{ok:false,code:'folder_mount_unavailable'}};
  const data=project('folders',{folders:{access_roots:[{server:secret}],rows:[r,{...r,kind:'podcasts',active:false,check:{code:secret}}]}});
  assert.match(data.status,/Aktive Ordnerprofile 1.*Davon unbestätigt 1/);
  assert.match(data.resource,/Hörbücher kein Profil.*E-Books Einbindung nicht bestätigt.*Podcasts inaktiv/);
  assert.match(project('folders',{folders:{rows:[{...r,check:{code:secret}}]}}).evidence,/unbestätigt/);
});

test('schedule compares actual UTC and configured local windows across midnight and seasons',()=>{
  function check(when,extra={}) {
    return project('schedule',{status:{published_at:Date.parse(when)/1000,podcasts:{enabled:true,file_checks_pending:11},
      schedule:{values:{interval_seconds:75,settle_seconds:10,podcast_start_hour:22,podcast_end_hour:1,podcast_timezone:'Europe/Berlin',
        ebook_verify_interval_seconds:600,integrity_window_utc:{start_hour:23,end_hour:1},
        restore_enabled:true,restore_hour:6,restore_timezone:'UTC',restore_interval_days:7,private:secret,...extra}}}});
  }
  const winter=check('2026-01-05');
  assert.match(winter.schedule,/75 s.*22:00 bis 01:00 Europe – Berlin.*23:00 bis 01:00 UTC.*alle 7 Tage um 06:00 UTC.*60 min/);
  assert.doesNotMatch(winter.evidence+winter.status,/Berlin|22:00|75 s/);
  assert.match(check('2026-07-12').schedule,/ 0 min/);
  assert.doesNotMatch(check('2026-01-05',{ebook_verify_interval_seconds:0}).schedule,/Überlappung/);
  assert.match(check('2026-01-05',{podcast_timezone:secret}).schedule,/Zeitzone unbekannt/);
});
