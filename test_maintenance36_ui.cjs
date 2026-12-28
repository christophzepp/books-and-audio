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
const clone=value=>JSON.parse(JSON.stringify(value));
const task=(id,params={})=>({id,params,kind:'program',target:'tdarr',action:'run',start:'22:10',latest:'23:20',
  duration:25,priority:0,retries:0,delay:5,resources:['gpu'],deps:[],days:[0,5],enabled:true,after_backup:false});
function status(){
  const times={start:'22:00',media_end:'00:00',heavy_end:'02:30',latest:'03:15',end:'03:30',tdarr_queue:'23:15',
    tdarr_encode:'23:50',tdarr_end:'00:00',min_free:200};
  const config={...times,zone:'Europe/Berlin',interval:30,mode:'compare',paused:true,
    tasks:[task('custom',{flag:false,limit:0,code:'001',zero:'false'}),task('encode'),task('scan')],
    reports:{daily:'08:00',weekly:'',channels:[{id:'preserve',kind:'ntfy'}]}};
  const protection={backup_time:'01:30',snapraid_time:'04:00',retry_start:'04:15',retry_end:'07:00',
    retry_interval:15,retry_limit:8,conflict_delay:30,conflict_limit:2,weekly_scrub_day:6,
    full_scrub_date:'',full_scrub_time:'04:00'};
  const night36={preset:{...times,start:'21:30',tasks:[task('encode'),task('scan'),{...task('new'),enabled:false}]},
    descriptions:{new:'Testaufgabe <img src=x>'},protection,fields:{backup_time:'Sicherung',weekly_scrub_day:'Wöchentliche Prüfung'},
    help:{backup_time:'Nur ein Planungstermin.'},calendar:[{id:'backup',label:'Sicherung',time:'01:30'}],
    actual:[{id:'snapraid',label:'Parität',expected:'04:00',actual:'04:10',state:'different'},
      {id:'backup',label:'Stack-Sicherung',expected:'01:30',actual:'01:30',state:'match'}],
    media:[{id:'media',label:'Mediendienst',expected:'22:00',actual:null,state:'unavailable'}],
    gaps:['Der Hostbericht ist unvollständig.'],policies:{Sperren:'Der Host prüft die Sicherung.'}};
  return {night36,config,revision:'initial',host:{},templates:['tdarr'],decisions:{},fingerprints:{},
    comparison:[],runs:[],preview:[],previous:true};
}

async function mount(t,data=status()){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  const w=dom.window,root=w.document.querySelector('main');
  t.after(()=>w.close());
  const calls=[],asked=[];
  w.fetch=()=>assert.fail('kein Netzwerk');
  w.confirmation=async(...args)=>{asked.push(args);return false;};
  w.eval(source);
  await w.BAmaintenance22(root,async(action,payload)=>{
    if(action==='status')return clone(data);
    calls.push({action,payload:clone(payload)});
    return {ok:true};
  });
  const agree=()=>{w.confirmation=async(...args)=>{asked.push(args);return true;};};
  const button=(text,el=root)=>[...el.querySelectorAll('button')].find(b=>b.textContent===text);
  const click=async(text,el=root)=>{
    const b=button(text,el);
    assert.ok(b,text);
    assert.ok(!b.disabled,text);
    await b.onclick();
  };
  const input=name=>root.querySelector('[name="'+name+'"]');
  return {calls,asked,root,agree,button,click,input};
}

browser('Hosttermine und Medien zeigen Abweichungen und Lücken. Die Vorschau verändert keinen Plan.',async t=>{
  const {root,click,calls,asked}=await mount(t);
  await click('Nachtlauf & Vorlage');
  for(const text of ['Der Hostbericht ist unvollständig.','Parität','04:10','Abweichung','Stimmt überein',
                     'Mediendienst','Nicht prüfbar','21:30','Nicht eingeplant','Testaufgabe <img src=x>','Der Host prüft die Sicherung.']){
    assert.ok(root.textContent.includes(text),text);
  }
  assert.equal(root.querySelector('img'),null);
  await click('Vorlage in Entwurf übernehmen');
  assert.equal(asked.length,1);
  assert.deepEqual(calls,[]);
});

async function tdarrPanel(t,report,mode='compare'){
  const data=status();
  if(report!==undefined)data.night36.tdarr39=report;
  data.config.mode=mode;
  const {root,click,calls}=await mount(t,data);
  await click('Nachtlauf & Vorlage');
  const panel=root.querySelector('section[aria-labelledby="tdarr39-report"]');
  assert.equal(panel.querySelector('h3').textContent,'Tdarr-Sammelaustausch');
  assert.equal(panel.querySelector('button,input,select,a,textarea,img'),null);
  assert.deepEqual(calls,[]);
  return panel;
}

browser('Ohne Serverbeleg erklärt die Oberfläche den Sammelaustausch und lässt die Installation offen.',async t=>{
  for(const report of [null,undefined]){
    const panel=await tdarrPanel(t,report);
    assert.match(panel.textContent,/Installation auf dem Server ist noch nicht bestätigt/);
    assert.match(panel.textContent,/höchstens einmal stoppen/);
    assert.equal(panel.querySelector('time,dl,.badge'),null);
  }
});

const tdarrReport={state:'completed',at:Date.parse('2026-12-28T22:35:12Z')/1000,prepared:3,published:2,
  stops:{sonarr:1,radarr:0,whisparr:0,'whisparr-v3':1}};
browser('Tdarr zeigt den Zeitpunkt in Berlin, beide Dateizahlen und jeden Dienst getrennt an.',async t=>{
  for(const mode of ['compare','active']){
    const panel=await tdarrPanel(t,tdarrReport,mode);
    assert.equal(panel.querySelector('time').dateTime,'2026-12-28T22:35:12.000Z');
    assert.match(panel.querySelector('time').textContent,/28\.12\.2026.*23:35:12.*Berliner Zeit/);
    assert.match(panel.textContent,/3 vorbereitet · 2 ausgetauscht/);
    assert.match(panel.textContent,/Sonarr 1 · Radarr 0 · Whisparr 0 · Whisparr v3 1/);
  }
});

browser('Tdarr trennt den Status des Serverbelegs von der Freigabe zur Ausführung.',async t=>{
  for(const [state,label] of Object.entries({ready:'Bereit',collecting:'Dateien werden vorbereitet',
    publishing:'Austausch läuft',completed:'Austausch abgeschlossen',deferred:'Austausch verschoben',
    failed:'Austausch fehlgeschlagen',unknown:'Status unbekannt'})){
    const panel=await tdarrPanel(t,{...tdarrReport,state});
    assert.equal(panel.querySelector('.badge').textContent,label);
    assert.doesNotMatch(panel.textContent,/aktiviert|freigegeben/i);
  }
});

browser('Unvollständige Tdarr-Belege erzeugen weder Erfolgsmeldungen noch erfundene Nullwerte.',async t=>{
  for(const change of [{at:1e30},{at:'heute'},{state:'<img src=x>'},{state:'constructor'},
    {prepared:-1},{published:1.5},{stops:{}},{stops:{...tdarrReport.stops,radarr:2}}]){
    const panel=await tdarrPanel(t,{...tdarrReport,...change});
    assert.match(panel.textContent,/Status unbekannt/);
    assert.equal(panel.querySelector('time,dl,.badge'),null);
  }
});

browser('Der Entwurf ersetzt nur einzeln bestätigte Aufgaben und sendet weder Meldungen noch Zeitplan zurück.',async t=>{
  const {root,click,calls,asked,agree}=await mount(t);
  await click('Nachtlauf & Vorlage');
  const boxes=root.querySelectorAll('input[type=checkbox]');
  assert.equal(boxes.length,2);
  assert.ok([...boxes].every(b=>!b.checked));
  root.querySelector('[aria-label="scan ersetzen"]').checked=true;
  agree();
  await click('Vorlage in Entwurf übernehmen');
  assert.match(asked[0][1],/scan/);
  assert.deepEqual(calls,[{action:'preset36',payload:{revision:'initial',confirm:true,replace_ids:['scan']}}]);
});

browser('Ohne Auswahl bleibt jede eigene Aufgabe erhalten. Auch Wiederherstellen verlangt eine Bestätigung.',async t=>{
  const {click,calls,agree,asked}=await mount(t);
  await click('Vergleich & Laufbericht');
  await click('Vorherige Konfiguration laden');
  assert.equal(asked.length,1);
  assert.equal(calls.length,0);
  await click('Nachtlauf & Vorlage');
  agree();
  await click('Vorlage in Entwurf übernehmen');
  assert.deepEqual(calls,[{action:'preset36',payload:{revision:'initial',confirm:true,replace_ids:[]}}]);
});

browser('Uhrzeiten, Reserven, Schutzfenster, Wochentag und optionales Datum behalten ihren Datentyp.',async t=>{
  const initial=status();
  Object.assign(initial.night36.protection,{expect_tdarr_enabled:false,expect_storage_enabled:true,expect_sync_enabled:true});
  const {root,click,calls,input}=await mount(t,initial);
  await click('Zeiten & Vorschau');
  const protect=k=>input('protection36.'+k);
  assert.equal(protect('backup_time').type,'time');
  assert.equal(protect('full_scrub_date').type,'date');
  assert.equal(protect('weekly_scrub_day').selectedOptions[0].textContent,'Sonntag');
  for(const key of ['expect_tdarr_enabled','expect_storage_enabled','expect_sync_enabled']){
    assert.equal(protect(key).type,'checkbox');
    assert.equal(protect(key).checked,initial.night36.protection[key]);
  }
  protect('expect_sync_enabled').checked=false;
  assert.ok(root.textContent.includes('Nur ein Planungstermin.'));
  assert.ok(root.textContent.includes('Timer auf dem Host bleiben unverändert'));
  protect('weekly_scrub_day').value='0';
  protect('full_scrub_date').value='2027-01-03';
  protect('retry_interval').value='30';
  input('min_free').value='240';
  input('tdarr_queue').value='23:05';
  await click('Zeitgrenzen speichern');
  const {tasks,paused,mode,reports,...settings}=initial.config;
  assert.deepEqual(calls,[{action:'configure',payload:{revision:'initial',settings:{...settings,min_free:240,tdarr_queue:'23:05',
    protection36:{...initial.night36.protection,expect_sync_enabled:false,weekly_scrub_day:0,full_scrub_date:'2027-01-03',retry_interval:30}}}}]);
});

function hostValues(){
  const data=status(),n=data.night36;
  const rows=[
    ['maintenance.weekly_scrub_day','Teilprüfung',6,0],['maintenance.enabled','Speicherwartung',true,true],
    ['guard.sync_enabled','SnapRAID-Abgleich',true,true],['tdarr.enabled','Tdarr-Freigabe',true,false],
    ['tdarr.max_files','Dateizahl',3,2],['tdarr.max_source_bytes','Quelle',50,50],
    ['tdarr.cache_limit_bytes','Cache',150,150],['tdarr.free_reserve_bytes','Reserve',200,200],
    ['tdarr.minimum_age_seconds','Alter',24,24],['tdarr.minimum_saving_ratio','Ersparnis',15,15]
  ].map(([id,label,expected,actual])=>({id,label,expected,actual,state:expected===actual?'match':'different'}));
  n.actual.push(...rows);
  n.protected37={rows,changes:3,source:'collector',fingerprint:'a'.repeat(64),timestamp:1798419906,last:{
    status:'blocked_inflight',started:'2026-12-27T21:00:01Z',finished:'2026-12-28T01:05:06Z',
    phase:'bookorbit_books',reason:'<img src=x>',inflight:true
  }};
  return data;
}

browser('Zehn Serverwerte erscheinen einmal. Die Übernahme bestätigt nur tatsächliche Änderungen und sendet keine Werte zurück.',async t=>{
  const data=hostValues();
  const {root,click,calls,asked,agree}=await mount(t,data);
  await click('Nachtlauf & Vorlage');
  const text=root.textContent;
  for(const phrase of ['Geschützte Servereinstellungen','Lokaler Prüfbericht','Letzter Nachtlauf auf dem Server',
                       'Blockiert bei ungeklärtem Auftrag','02:05:06','bookorbit_books','<img src=x>','möglicherweise noch aktiv']){
    assert.ok(text.includes(phrase),phrase);
  }
  assert.equal(root.querySelector('img'),null);
  assert.equal(text.split('Tdarr-Freigabe').length,2);
  await click('Serverwerte in Entwurf übernehmen');
  assert.equal(calls.length,0);
  assert.match(asked[0][1],/Teilprüfung Sonntag → Montag/);
  assert.match(asked[0][1],/Dateizahl 3 → 2/);
  assert.match(asked[0][1],/Tdarr-Freigabe Ja → Nein/);
  assert.doesNotMatch(asked[0][1],/Speicherwartung|Cache/);
  agree();
  await click('Serverwerte in Entwurf übernehmen');
  assert.deepEqual(calls,[{action:'protected37',payload:{revision:'initial',confirm:true,fingerprint:'a'.repeat(64)}}]);
  assert.match(root.querySelector('[role=status]').textContent,/im Entwurf gespeichert/);
});

browser('Ein beendeter Readarr-Auftrag ändert den Fehler des letzten Nachtlaufs nicht.',async t=>{
  for(const inflight of [true,false]){
    const data=hostValues();
    Object.assign(data.night36.protected37.last,{status:inflight?'blocked_inflight':'blocked',
      inflight,phase:'readarr_files',reason:'deadline_no_safe_cancel'});
    const {root,click}=await mount(t,data);
    await click('Nachtlauf & Vorlage');
    assert.match(root.textContent,/Readarr hat das Zeitlimit überschritten/);
    assert.equal(root.textContent.includes('als fehlgeschlagen vermerkt'),!inflight);
    assert.equal(root.textContent.includes('möglicherweise noch aktiv'),inflight);
  }
});

browser('Unvollständige, veraltete, identische und aktive Stände lassen sich nicht übernehmen.',async t=>{
  const invalid=[
    p=>{p.rows.pop();},p=>{p.rows[2]=p.rows[1];},p=>{p.rows[2].state='unavailable';},
    p=>{p.fingerprint=null;},p=>{p.fingerprint='ungueltig';},p=>{p.changes=1;},
    p=>{p.changes=0;for(const row of p.rows)row.state='match';},(p,c)=>{c.mode='active';}
  ];
  for(const change of invalid){
    const data=hostValues(),p=data.night36.protected37;
    p.source='direct';p.last=null;p.reason='Schutzbericht prüfen.';
    change(p,data.config);
    const {root,click,button,calls}=await mount(t,data);
    await click('Nachtlauf & Vorlage');
    assert.ok(root.textContent.includes('Direkt vom Server'));
    assert.ok(root.textContent.includes('Schutzbericht prüfen.'));
    assert.equal(button('Serverwerte in Entwurf übernehmen'),undefined);
    assert.equal(calls.length,0);
  }
});

browser('Leere oder ungültige Zahlen werden nicht als Null gespeichert.',async t=>{
  const {click,input,calls,root}=await mount(t);
  await click('Zeiten & Vorschau');
  for(const raw of ['','0','16']){
    input('protection36.retry_interval').value=raw;
    await click('Zeitgrenzen speichern');
    assert.ok(root.querySelector('[role=alert]'));
    assert.equal(calls.length,0);
  }
});

browser('Die aktive Planung lässt nur lesenden Zugriff auf Änderungen des Entwurfs zu.',async t=>{
  const data=status();data.config.mode='active';
  const {root,button,click,calls}=await mount(t,data);
  assert.equal(button('Bearbeiten'),undefined);
  await click('Nachtlauf & Vorlage');
  assert.ok(root.textContent.includes('Parität'));
  assert.equal(button('Vorlage in Entwurf übernehmen'),undefined);
  await click('Zeiten & Vorschau');
  assert.ok([...root.querySelectorAll('input,select')].every(el=>el.disabled));
  assert.equal(button('Zeitgrenzen speichern'),undefined);
  assert.deepEqual(calls,[]);
});

browser('Aufgabenparameter bewahren false, nullwertige Zahlen, numerische Texte und Wochentage.',async t=>{
  const data=status();
  const {click,calls,root}=await mount(t,data);
  await click('Bearbeiten');
  await click('Parameter hinzufügen');
  const select=[...root.querySelectorAll('select')].at(-1);
  const row=select.closest('.schedule-fields');
  row.querySelector('input').value='enabled';
  select.value='boolean';
  select.onchange();
  row.querySelector('[type=checkbox]').checked=true;
  await click('Vorlage speichern');
  const task=data.config.tasks[0];
  assert.deepEqual(calls,[{action:'upsert',payload:{revision:'initial',task:{...task,params:{...task.params,enabled:true}}}}]);
});

browser('Tdarr-Felder und JSON-Ansicht teilen denselben Entwurf und übergeben feste Datentypen.',async t=>{
  const data=status();
  const params={min_free_gib:200,encoder_end:'23:50',source_codec:'h264',playback:true,min_start_minutes:0};
  data.config.tasks=[task('tdarr_video',params)];
  const {root,click,calls,input}=await mount(t,data);
  await click('Bearbeiten');
  assert.ok(root.textContent.includes('Platz und Kodierung'));
  assert.ok(root.textContent.includes('Wiedergabe und Leerlauf'));
  assert.equal(input('params.encoder_end').type,'time');
  input('params.min_free_gib').value='333';
  input('params.encoder_end').value='23:35';
  input('params.playback').checked=false;
  await click('Als JSON bearbeiten');
  const raw=root.querySelector('textarea');
  const changed=JSON.parse(raw.value);
  assert.deepEqual(changed,{...params,min_free_gib:333,encoder_end:'23:35',playback:false});
  raw.value=JSON.stringify({...changed,source_codec:'hevc'});
  await click('Als Felder bearbeiten');
  assert.equal(input('params.source_codec').value,'hevc');
  await click('Vorlage speichern');
  assert.deepEqual(calls[0].payload.task.params,{...changed,source_codec:'hevc'});
});

browser('Beim Originalmodul bleiben feste Prüfvorgaben gesperrt. Tdarr darf Grenzen nur verschärfen.',async t=>{
  const data=status();
  const params={min_free_gib:200,cache_limit_gib:150,max_files:3,poll_seconds:5,min_saving_percent:15,playback:true,
    min_start_minutes:0,encoder_end:'23:50',latest_dispatch:'23:15',finish_by:'00:00'};
  const original={...task('tdarr_video',params),kind:'app'};
  data.night36.preset.tasks=[original];
  data.config.tasks=[original];
  const {root,click,calls,input,button}=await mount(t,data);
  await click('Bearbeiten');
  assert.ok(root.textContent.includes('feste Prüfvorgaben'));
  assert.ok(input('params.playback').disabled);
  assert.ok(root.textContent.includes('150 GiB Cache und 200 GiB freien Platz'));
  assert.ok(!input('params.min_free_gib').disabled);
  assert.ok(!input('params.cache_limit_gib').disabled);
  assert.equal(button('Als JSON bearbeiten'),undefined);
  assert.equal(button('Parameter hinzufügen'),undefined);
  for(const [key,value] of [['max_files',4],['poll_seconds',6],['min_saving_percent',14],
                            ['min_free_gib',199],['min_free_gib',100001],['cache_limit_gib',10],
                            ['cache_limit_gib',151],['cache_limit_gib',115.5],
                            ['finish_by','00:01'],['encoder_end','23:14']]){
    const control=input('params.'+key);
    control.value=value;
    await click('Vorlage speichern');
    assert.equal(calls.length,0,key);
    control.value=params[key];
  }
  input('params.playback').checked=false;
  input('params.min_free_gib').value='245';
  input('params.cache_limit_gib').value='110';
  input('params.max_files').value='2';
  input('params.finish_by').value='23:59';
  await click('Vorlage speichern');
  assert.deepEqual(calls[0].payload.task.params,{...params,max_files:2,min_free_gib:245,cache_limit_gib:110,finish_by:'23:59'});
});

browser('NeutArr-Suche behält alle vorgegebenen Parameter. BookOrbit erlaubt positive Bibliotheks-IDs.',async t=>{
  const data=status();
  const search={...task('neutarr_evening',{phase:'evening',min_start_minutes:1,finish_by:'21:45'}),
    target:'neutarr',kind:'app',start:'19:45'};
  const book={...task('bookorbit_books',{library_id:2,same_instance:true}),target:'bookorbit',kind:'app',action:'scan'};
  data.night36.preset.tasks=[search,book];
  data.config.tasks=[search,book];
  const {root,click,calls,input}=await mount(t,data);
  await click('Bearbeiten');
  assert.ok([...root.querySelectorAll('[name^="params."]')].every(el=>el.disabled));
  await click('Abbrechen');
  await click('Bearbeiten',[...root.querySelectorAll('.record')].find(row=>row.textContent.includes('bookorbit_books')));
  const library=input('params.library_id');
  assert.equal(library.max,'2147483647');
  library.value='0';
  await click('Vorlage speichern');
  assert.equal(calls.length,0);
  library.value='12';
  await click('Vorlage speichern');
  assert.equal(calls[0].payload.task.params.library_id,12);
});

browser('Lange Medienlisten sind filterbar. Die Vorschau trennt Nächte und nennt Konflikte.',async t=>{
  const data=status();
  data.config.tasks=Array.from({length:10},(_,i)=>task('name_'+i));
  const entry={id:'name_2',night:'2027-01-03',start:1800000000,latest:1800000600,finish:1800001200,
    budget:true,margin:20,overlap:['name_4']};
  data.preview=[entry,{...entry,night:'2027-01-04',budget:false}];
  const {root,click}=await mount(t,data);
  const filter=root.querySelector('input[type=search]');
  filter.value='NaMe_2';
  filter.oninput();
  assert.equal(root.querySelectorAll('.record:not([hidden])').length,1);
  await click('Zeiten & Vorschau');
  assert.equal(root.querySelectorAll('details.record').length,2);
  assert.ok(root.textContent.includes('Budget zu kurz'));
  assert.ok(root.textContent.includes('name_4'));
});

browser('Neue Aufgaben mit vorhandener Kennung können keinen eigenen Auftrag überschreiben.',async t=>{
  const {click,calls,root}=await mount(t);
  await click('Aufgabe hinzufügen');
  root.querySelector('input').value='custom';
  await click('Vorlage speichern');
  assert.match(root.querySelector('[role=alert]').textContent,/bereits vergeben/);
  assert.deepEqual(calls,[]);
});

browser('Ältere Statusdaten bleiben ohne neue Felder bearbeitbar.',async t=>{
  const data=status();delete data.night36;
  const {click,button,calls}=await mount(t,data);
  assert.equal(button('Nachtlauf & Vorlage'),undefined);
  await click('Zeiten & Vorschau');
  await click('Zeitgrenzen speichern');
  assert.equal(calls[0].action,'configure');
  assert.ok(!Object.hasOwn(calls[0].payload.settings,'protection36'));
});

browser('Ausführungsprüfung bestätigt nur den Testauftrag, nie die Wartungsübernahme',async t=>{
  const s=status();
  s.execution38={connected:true,mode:'check',approved:0,verified:0,required:3,ready:false,
    gaps:['Keine Übergabe <img src=x>'],test:{at:1744444444,id:'job-38',verified:true,mode:'check',timer_active:true}};
  const {root,click,calls,agree}=await mount(t,s);
  await click('Nachtlauf & Vorlage');
  assert.match(root.textContent,/Prüfbetrieb/);
  assert.ok(root.textContent.includes('Auftrag job-38 · Bisheriger Timer aktiv'));
  assert.equal(root.querySelector('img'),null);
  await click('Ausführung testen');
  assert.deepEqual(calls,[]);
  agree();
  await click('Ausführung testen');
  assert.deepEqual(calls,[{action:'probe38',payload:{revision:'initial',confirm:true}}]);
  assert.match(root.textContent,/Keine gültige Testquittung/);
});
