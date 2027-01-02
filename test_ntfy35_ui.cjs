const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try {({JSDOM}=require('jsdom'));}
catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
const source=fs.readFileSync(path.join(__dirname,'admin_static/ntfy35.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value));
function state(mode='observe'){
  return {
    revision:'rev1',
    config:{mode,url:'https://ntfy.invalid',auth:'none',username:'',password:'',token:'',github_token:'',
      quiet_start:'',quiet_end:'',zone:'Europe/Berlin',
      categories:[{id:'infra',name:'Server',topic:'server-health',enabled:true,priority:0,tags:'bell'}],
      watches:[{id:'docker',kind:'docker',category:'infra',enabled:true,minutes:5,target:'',tag:'',prerelease:false,include:[],exclude:[],minimum:10}]},
    secret_saved:{password:false,token:false,github_token:false},
    allowed_hosts:['ntfy.invalid','two.invalid'],
    kinds:{docker:'Docker',systemd:'systemd',disk:'Systemspeicher',storage:'Speicher',debian:'Debian',nextcloud:'Apps',
      github:'GitHub',tags:'GitHub-Tags',image:'Image',books:'Books & Audio',https:'HTTPS',kopia:'Kopia',sabnzbd:'SABnzbd'},
    status:{docker:{summary:'Status vom Host',available:['one','two'],last:1711100000,next:1711100300,error:'',pending:false}},
    queue:[],history:[],message:''
  };
}
async function mount(t,initial=state(),handler){
  const dom=new JSDOM('<section><main></main></section>',{url:'https://library.invalid',runScripts:'outside-only'});
  const w=dom.window;
  const root=w.document.querySelector('main');
  t.after(()=>{root._disposeNtfy35?.();w.close();});
  const calls=[],asked=[];
  w.fetch=()=>assert.fail('kein Fremdzugriff');
  w.eval(source);
  const agree=(answer=true)=>{w.confirm=(...args)=>{asked.push(args);return answer;};};
  agree();
  const api=async(op,p)=>{
    calls.push({op,p:clone(p)});
    if(calls.length===1)return initial;
    if(handler)return handler(op,clone(p));
    const s=clone(initial);
    if(p.config){
      s.config=clone(p.config);
      for(const field of ['password','token','github_token']){
        s.secret_saved[field]=!!s.config[field];
        s.config[field]='';
      }
    }
    s.revision='rev'+calls.length;
    return s;
  };
  await w.BAntfy35(root,api);
  const button=(label,parent=root)=>[...parent.querySelectorAll('button')].find(e=>e.textContent===label);
  const press=(label,parent=root)=>{
    const node=button(label,parent);
    assert.ok(node,'Schaltfläche '+label+' fehlt');
    return node.onclick();
  };
  const input=(key,parent=root)=>parent.querySelector('[name="'+key+'"]');
  const change=(key,v,parent=root)=>{
    const f=input(key,parent);
    assert.ok(f,'Feld '+key+' fehlt');
    if(f.type==='checkbox')f.checked=v;else f.value=v;
    f.dispatchEvent(new w.Event('input',{bubbles:true}));
    f.dispatchEvent(new w.Event('change',{bubbles:true}));
    return f;
  };
  const row=key=>root.querySelector('[data-record="'+key+'"]');
  return {w,root,press,button,change,input,row,calls,asked,agree,api};
}
browser('Ein Probelauf in Aus und Beobachtung versendet nichts. Noch laufende Ergebnisse können erneut geprüft werden.',async t=>{
  for(const mode of ['off','observe']){
    const s=state(mode);
    s.config.watches[0].enabled=false;
    const {calls,press,button,root,asked}=await mount(t,s,()=>{
      const next=clone(s);next.revision='rev2';next.status.docker.pending=true;return next;
    });
    assert.deepEqual(calls,[{op:'ntfy35_state',p:{}}]);
    assert.ok(button('Testnachricht senden').disabled);
    await press('Testnachricht senden');
    await press('Prüfungen');
    await press('Probelauf ohne Versand');
    assert.match(root.textContent,/Hostprüfung läuft/);
    await press('Probelauf erneut prüfen');
    assert.equal(asked.length,0);
    assert.deepEqual(calls.slice(1),['rev1','rev2'].map(revision=>({op:'ntfy35_check',p:{revision,id:'docker',confirm:true}})));
  }
});
browser('Testversand erfordert eine aktivierte Kategorie, Live-Betrieb und bewusste Bestätigung mit Ziel und Thema',async t=>{
  const s=state('live');
  s.config.categories.push({...s.config.categories[0],id:'pause',enabled:false});
  const {w,calls,press,button,row}=await mount(t,s);
  const args=[];
  w.confirmation=async(...values)=>{args.push(values);return args.length>1;};
  await press('Kategorien');
  assert.ok(button('Testnachricht senden',row('pause')).disabled);
  await press('Testnachricht senden',row('infra'));
  assert.equal(calls.length,1);
  assert.match(args[0][1],/ntfy\.invalid.*server-health/);
  assert.match(args[0][1],/Ruhezeit/);
  await press('Testnachricht senden',row('infra'));
  assert.deepEqual(calls[1],{op:'ntfy35_test',p:{revision:'rev1',id:'infra',confirm:true}});
});
browser('Nur Schreiben schließt Kontrollabrufe und Testmeldungen aus',async t=>{
  const s=state('live');
  s.config.verify_cache=true;s.config.categories[0].write_only=true;
  const {input,button,row,press,calls}=await mount(t,s);
  await press('Kategorien');
  const panel=row('infra');
  assert.ok(input('write_only',panel).checked);
  assert.ok(input('verify_test',panel).disabled);
  assert.ok(!input('verify_test',panel).checked);
  assert.ok(button('Testnachricht senden',panel).disabled);
  await press('Testnachricht senden',panel);
  assert.equal(calls.length,1);
});
browser('Kopia trennt festgelegte und zusätzlich erkannte Quellen',async t=>{
  const s=state();
  s.config.watches[0].kind='kopia';
  s.status.docker.backups=[{name:'Central',expected:true,last:1770000000,overdue:false},
                           {name:'Notiz <script>',expected:false,last:0,overdue:true}];
  const {press,row}=await mount(t,s);
  await press('Prüfungen');
  const area=row('docker');
  assert.match(area.textContent,/Central · Festgelegt/);
  assert.match(area.textContent,/Notiz <script> · Zusätzlich erkannt · Kein erfolgreicher Stand · Überfällig/);
  assert.equal(area.querySelector('script'),null);
});
browser('Einzelfreigabe behält Beobachtung, zählt nur aktive Freigaben und setzt geänderte Ziele zurück',async t=>{
  const s=state();
  s.config.watches.push({...s.config.watches[0],id:'pause',enabled:false,send:true});
  const {calls,press,change,input,row,asked,root}=await mount(t,s);
  assert.ok(input('send',row('docker')).parentElement.hidden);
  change('mode','selective');
  assert.equal(input('send',row('docker')).parentElement.hidden,false);
  assert.equal(input('send',row('docker')).checked,false);
  assert.match(row('docker').firstChild.textContent,/Nur beobachten/);
  change('send',true,row('docker'));
  await press('Prüfung hinzufügen');
  await press('Änderungen speichern');
  assert.match(asked[0][0],/Versandfreigabe · 1/);
  const list=calls[1].p.config.watches;
  assert.equal(list[0].send,true);
  assert.equal(list[2].send,undefined);
  assert.match(root.textContent,/Für Versand freigegeben/);
  change('kind','github',row('docker'));
  assert.equal(input('send',row('docker')).checked,false);
  change('send',true,row('docker'));
  change('target','firma/projekt',row('docker'));
  assert.equal(input('send',row('docker')).checked,false);
  change('mode','live');
  assert.ok(input('send',row('docker')).parentElement.hidden);
});
browser('Versand je Prüfung benötigt eine Adresse und bestätigt Testnachrichten sowie erneute Versuche',async t=>{
  const s=state('selective');
  s.queue=[{id:'q',category:'infra',state:'failed',title:'Test',attempts:1}];
  const {calls,press,button,change,root,agree,asked}=await mount(t,s);
  assert.equal(button('Testnachricht senden').disabled,false);
  assert.equal(button('Erneut versuchen').disabled,false);
  agree(false);
  await press('Testnachricht senden');
  await press('Erneut versuchen');
  assert.equal(asked.length,2);
  change('url','');
  await press('Änderungen speichern');
  assert.match(root.textContent,/HTTPS-Adresse/);
  assert.equal(calls.length,1);
});
browser('Entwürfe bleiben bei Tabwechsel erhalten. Navigation, Neu laden und ungespeicherte Testläufe sind geschützt.',async t=>{
  const {w,root,press,change,calls,input,agree,button}=await mount(t);
  await press('Verbindung');
  change('quiet_start','22:00');change('quiet_end','07:00');
  agree(false);
  assert.equal(w.BAntfy35.mayLeave(),false);
  const unload=new w.Event('beforeunload',{cancelable:true});
  w.dispatchEvent(unload);assert.ok(unload.defaultPrevented);
  await press('Neu laden');await press('Verwerfen');
  await press('Prüfungen');
  assert.equal(input('quiet_start').value,'22:00');
  assert.equal(button('Probelauf ohne Versand').disabled,true);
  await press('Probelauf ohne Versand');
  assert.equal(calls.length,1);
  await press('Änderungen speichern');
  assert.equal(calls[1].op,'ntfy35_save');
  assert.equal(calls[1].p.config.quiet_end,'07:00');
  assert.ok(calls[1].p.confirm);
  assert.equal(calls[1].p.revision,'rev1');
  assert.equal(w.BAntfy35.mayLeave(),true);
  assert.equal(root.querySelector('[data-ntfy=watches]').hidden,false);
});
browser('Geänderte Ziel-URL erfordert neue Zugangsdaten. Nur freigegebene HTTPS-Ursprünge sind zulässig.',async t=>{
  const s=state();s.config.auth='basic';s.config.username='reader';s.secret_saved.password=true;
  const {root,press,change,calls,input}=await mount(t,s);
  assert.equal(input('password').value,'');
  assert.match(input('password').placeholder,/Gespeichert/);
  change('quiet_start','21:00');await press('Änderungen speichern');
  assert.match(root.textContent,/zwei verschiedene Uhrzeiten/);
  change('quiet_end','06:00');await press('Änderungen speichern');
  assert.equal(calls[1].p.config.password,'');
  for(const value of ['https://unlisted.invalid','http://ntfy.invalid','https://ntfy.invalid/app','https://user@ntfy.invalid']){
    change('url',value);
    await press('Änderungen speichern');
    assert.equal(calls.length,2);
  }
  change('password','old-secret');change('url','https://two.invalid:8443');
  assert.equal(input('password').value,'');
  await press('Änderungen speichern');
  assert.equal(calls.length,2);
  change('password','fresh-secret');
  await press('Änderungen speichern');
  assert.equal(calls[2].p.config.password,'fresh-secret');
  assert.equal(input('password').value,'');
  assert.doesNotMatch(root.innerHTML,/fresh-secret/);
});
browser('Fehler und Seitenwechsel schützen Tokens. Keine alten Antworten nach einem erneuten Mount.',async t=>{
  let done;
  const delayed=new Promise(resolve=>{done=resolve;});
  let n=0;
  const {root,w,press,input,change,calls}=await mount(t,state(),(op,p)=>{
    if(!n++)throw Error('Fehler '+p.config.token);
    return delayed;
  });
  change('auth','token');
  const token=change('token','sensitive');
  await press('Änderungen speichern');
  assert.doesNotMatch(root.innerHTML,/sensitive/);
  assert.equal(token.value,'sensitive');
  const old=press('Änderungen speichern');
  await press('Änderungen speichern');
  assert.equal(calls.length,3);
  await w.BAntfy35(root,async()=>({...state(),message:'Neuer Stand'}));
  done({...state(),message:'Veralteter Stand'});
  await old;
  assert.equal(token.value,'');
  assert.equal(input('token').value,'');
  assert.match(root.textContent,/Neuer Stand/);
  assert.doesNotMatch(root.textContent,/Veralteter Stand/);
  const secret=change('github_token','hidden');
  root.parentElement.hidden=true;
  await Promise.resolve();
  assert.equal(secret.value,'');
});
browser('Kategorie und zugehörige Prüfung erhalten unveränderliche IDs und referenzielle Zuordnung',async t=>{
  const s=state();
  s.config.categories=[];s.config.watches=[];s.status={};
  const {root,button,press,change,calls}=await mount(t,s);
  assert.ok(button('Prüfung hinzufügen').disabled);
  await press('Kategorien');await press('Kategorie hinzufügen');
  change('name','Neue Meldungen');change('topic','settings');change('priority','5');
  await press('Änderungen speichern');
  assert.equal(calls.length,1);
  change('topic','alarme');change('tags','warning, bell');
  await press('Prüfungen');await press('Prüfung hinzufügen');
  await press('Kategorien');await press('Kategorie entfernen');
  assert.match(root.textContent,/noch zugeordnet/);
  change('name','System');await press('Änderungen speichern');
  const c=calls[1].p.config;
  assert.equal(c.categories[0].priority,5);
  assert.equal(c.categories[0].name,'System');
  assert.match(c.categories[0].id,/^[a-z][a-z0-9_-]{7}$/);
  assert.notEqual(c.categories[0].id,c.watches[0].id);
  assert.equal(c.categories[0].id,c.watches[0].category);
  assert.equal(root.querySelector('[name=id]'),null);
  await press('Prüfung entfernen');await press('Kategorie entfernen');
  await press('Änderungen speichern');
  assert.deepEqual(calls[2].p.config.watches,[]);
  assert.deepEqual(calls[2].p.config.categories,[]);
});
browser('Namensfilter kombinieren Auswahl und Eingabe ohne Verlust individueller Hostnamen',async t=>{
  const {w,press,change,calls,row}=await mount(t);
  change('include','manual, one, one');
  change('exclude','other, two');
  const options=row('docker').querySelectorAll('select[multiple]')[0];
  assert.ok(options.options[0].selected);
  options.options[0].selected=false;options.options[1].selected=true;
  options.dispatchEvent(new w.Event('change'));
  change('exclude','other');
  await press('Änderungen speichern');
  assert.deepEqual(calls[1].p.config.watches[0].include,['manual','two']);
  assert.deepEqual(calls[1].p.config.watches[0].exclude,['other']);
});
browser('Alle Prüfquellen zeigen passende Felder und erzwingen Intervall- und Schwellwertgrenzen',async t=>{
  const {press,input,change,calls}=await mount(t);
  for(const [kind,min,max] of [['systemd',1],['debian',15],['nextcloud',15],['books',1],['storage',1],['sabnzbd',1],
      ['disk',1,95],['kopia',1,720],['https',5,90],['github',15],['tags',15],['image',15]]){
    change('kind',kind);
    assert.equal(Number(input('minutes').min),min);
    assert.equal(!!input('include'),!['https','tags','github','image'].includes(kind));
    assert.equal(!!input('prerelease'),kind==='github');
    if(kind==='https')change('target','https://cloud.invalid:8443/status');
    if(kind==='kopia')assert.equal(input('minimum').value,'48');
    if(max){
      assert.equal(Number(input('minimum').max),max);
      change('minimum',max+1);await press('Änderungen speichern');
      assert.equal(calls.length,1);
    }
  }
  change('target','docker.io/library/python');change('tag','*');await press('Änderungen speichern');
  assert.equal(calls.length,1);
  change('tag','3.13');change('minutes',14);await press('Änderungen speichern');
  assert.equal(calls.length,1);
  change('minutes',15);await press('Änderungen speichern');
  assert.equal(calls[1].p.config.watches[0].tag,'3.13');
  assert.deepEqual(calls[1].p.config.watches[0].include,[]);
});
browser('Docker-Inventar mit 179 Images gruppieren, filtern und als prüfbaren Entwurf übernehmen',async t=>{
  const s=state();
  const images=Array.from({length:179},(_,i)=>({name:'host-'+i,image:'ghcr.io/example/container-'+i+':v2.0'}));
  s.status.docker.images=[...images,{...images[0],name:'zweite-instanz'},
    {name:'privat',image:'local/private:2'},{name:'digest',image:'docker.io/library/python@sha256:'+'1'.repeat(64)}];
  const {w,root,press,calls,row}=await mount(t,s);
  const area=row('docker').querySelector('details');
  const search=area.querySelector('[type=search]');
  assert.equal(area.querySelectorAll('input[type=checkbox]').length,179);
  assert.match(area.textContent,/zweite-instanz/);
  assert.doesNotMatch(area.textContent,/sha256|local\/private/);
  search.value='host-178';search.oninput();
  await press('Alle sichtbaren auswählen');
  assert.match(area.textContent,/1 von 179 ausgewählt/);
  await press('Auswahl aufheben');
  search.value='';search.oninput();
  await press('Alle sichtbaren auswählen');
  await press('Auswahl als Prüfungen übernehmen');
  assert.equal(calls.length,1);
  assert.ok(root.querySelectorAll('[name=kind]').length<10);
  await press('Änderungen speichern');
  assert.equal(calls.length,2);
  const watchers=calls[1].p.config.watches;
  assert.equal(watchers.length,180);
  assert.equal(new Set(watchers.map(w=>w.id)).size,180);
  assert.equal(watchers[1].target,'ghcr.io/example/container-0');
  assert.equal(watchers[1].tag,'v2.0');
  assert.equal(watchers[1].minutes,360);
  assert.equal(watchers[1].start,'00:25');
  assert.equal(watchers[1].category,'infra');
  assert.equal(watchers[1].kind,'image');
  const query=root.querySelector('[data-ntfy=watches] input[type=search]');
  query.value='container-178';query.oninput();
  const only=row(watchers[179].id);
  assert.ok(!only.hidden);
  assert.ok(row(watchers[1].id).hidden);
  assert.equal(only.querySelector('[name=target]'),null);
  only.open=true;
  only.dispatchEvent(new w.Event('toggle'));
  assert.equal(only.querySelector('[name=target]').value,watchers[179].target);
});
browser('Überschreitung der 256 Prüfungen bleibt ohne Teilübernahme',async t=>{
  const s=state();
  s.status.docker.images=Array.from({length:256},(_,i)=>({name:'service-'+i,image:'docker.io/library/image-'+i+':latest'}));
  const {root,press,calls,button}=await mount(t,s);
  await press('Alle sichtbaren auswählen');
  await press('Auswahl als Prüfungen übernehmen');
  assert.equal(calls.length,1);
  assert.match(root.querySelector('[role=alert]').textContent,/256/);
  assert.equal(button('Änderungen speichern').disabled,true);
});
browser('Nutzlast mit Umlauten wird vor dem Versand in UTF-8-Bytes begrenzt, auch ohne TextEncoder und Blob',async t=>{
  for(const fallback of [false,true]){
    const {w,root,press,change,calls}=await mount(t);
    if(fallback){w.TextEncoder=undefined;w.Blob=undefined;}
    const names=Array.from({length:170},(_,i)=>'ü'.repeat(200)+i);
    change('include',names.join(', '));
    await press('Änderungen speichern');
    assert.equal(calls.length,1);
    assert.match(root.querySelector('[role=alert]').textContent,/64.000 Byte/);
  }
});
browser('Wiederholung, Verwerfen und Verlauf unterscheiden unklare, fehlgeschlagene und laufende Zustellungen',async t=>{
  const s=state('live');
  s.queue=['unknown','sending','waiting','failed'].map((state,i)=>({state,id:'event'+i,attempts:2,category:'infra',title:'Meldung '+i,next:0}));
  s.history=Array.from({length:25},(_,i)=>({title:'Eintrag '+i,at:1700000000+i,category:'infra',state:'sent'}));
  s.history[24].title='<img src=x onerror=alert()>';
  const {root,press,agree,calls,asked}=await mount(t,s);
  await press('Versand und Verlauf');
  const entries=()=>root.querySelectorAll('article');
  assert.equal(entries()[1].querySelectorAll('button').length,0);
  assert.equal(entries()[2].querySelectorAll('button').length,1);
  assert.equal(entries()[3].querySelectorAll('button').length,2);
  assert.equal(root.querySelector('img'),null);
  assert.match(root.textContent,/img src=x/);
  assert.doesNotMatch(root.textContent,/Eintrag 0/);
  await press('Weitere Einträge anzeigen');
  assert.match(root.textContent,/Eintrag 0/);
  agree(false);
  await press('Erneut versuchen',entries()[0]);
  assert.match(asked[0][0],/bereits zugestellt/);
  await press('Nachricht verwerfen',entries()[0]);
  assert.equal(calls.length,1);
  agree();
  await press('Erneut versuchen',entries()[0]);
  await press('Nachricht verwerfen',entries()[2]);
  assert.deepEqual(calls.slice(1),[
    {op:'ntfy35_retry',p:{revision:'rev1',id:'event0',confirm:true}},
    {op:'ntfy35_dismiss',p:{revision:'rev2',id:'event2',confirm:true}}
  ]);
});
browser('GitHub-Token nur nach Bestätigung entfernen. Keine Eingaben für ungespeicherte Testläufe.',async t=>{
  const s=state();s.secret_saved.github_token=true;
  const {calls,press,change,input,agree}=await mount(t,s);
  change('github_token','never-send');
  change('clear_github',true);
  assert.equal(input('github_token').value,'');
  assert.equal(input('github_token').disabled,true);
  agree(false);
  await press('Änderungen speichern');
  assert.equal(calls.length,1);
  agree();
  await press('Änderungen speichern');
  assert.equal(calls[1].p.config.github_token,'');
  assert.ok(calls[1].p.config.clear_github);
});
browser('HTTPS-Ziele folgen der eigenen Freigabe und dürfen einen Pfad und Port nutzen',async t=>{
  const s=state();s.https_hosts=['cloud.invalid'];
  const {root,change,press,calls}=await mount(t,s);
  change('kind','https');
  change('target','https://ntfy.invalid/health');
  await press('Änderungen speichern');
  assert.equal(calls.length,1);
  assert.match(root.querySelector('[role=alert]').textContent,/BA35_HTTPS_HOSTS/);
  change('target','https://cloud.invalid:8443/status');
  await press('Änderungen speichern');
  assert.equal(calls[1].p.config.watches[0].target,'https://cloud.invalid:8443/status');
});
browser('Bei Umschaltung auf Beobachtung auf Verlust noch wartender Meldungen hinweisen',async t=>{
  const s=state('live');
  s.queue=[{state:'waiting',id:'event',category:'infra',title:'Meldung',next:0,attempts:1}];
  const {calls,asked,agree,change,press}=await mount(t,s);
  change('mode','observe');
  agree(false);
  await press('Änderungen speichern');
  assert.match(asked[0][0],/Nachrichten werden verworfen/);
  assert.equal(calls.length,1);
});
browser('Fehlgeschlagene Prüfungen und unklare Zustellung werden nicht als Erfolg dargestellt',async t=>{
  const s=state('live');
  const {root,press}=await mount(t,s,op=>{
    const next=clone(s);
    if(op==='ntfy35_check'){
      next.message='Probelauf ohne Versand durchgeführt.';
      next.status.docker.error='Hostprüfung nicht verfügbar';
    }else{
      next.message='Keine Bestätigung.';
      next.history=[{state:'unknown',category:'infra',title:'Test',at:10}];
    }
    return next;
  });
  await press('Probelauf ohne Versand');
  assert.match(root.querySelector('[role=alert]').textContent,/Hostprüfung nicht verfügbar/);
  await press('Testnachricht senden');
  assert.match(root.querySelector('[role=alert]').textContent,/Keine Bestätigung/);
});
browser('Stabile Versionen nur für geeignete Tags vorschlagen und ausdrücklich deaktivierte Hinweise behalten',async t=>{
  const {change,press,input,calls}=await mount(t);
  change('kind','image');
  change('target','docker.io/library/python');
  assert.equal(input('stable').disabled,true);
  for(const tag of ['v2.1.0','3.13-alpine','1.2.3.4-bookworm-slim','1.0']){
    change('tag',tag);
    assert.ok(input('stable').checked,tag);
    assert.equal(input('stable').disabled,false,tag);
  }
  for(const tag of ['latest','3','v2.1-beta.3','1.2.3-RC1','1.2-dev','v3.4-nightly','3.14-alpha','1.2-123','1.2.3.4.5','V3.4']){
    change('tag',tag);
    assert.equal(input('stable').checked,false,tag);
    assert.equal(input('stable').disabled,true,tag);
  }
  change('tag','3.13-alpine');
  change('stable',false);
  await press('Änderungen speichern');
  assert.equal(calls[1].p.config.watches[0].stable,false);
  assert.equal(input('stable').disabled,false);
  assert.equal(input('stable').checked,false);
  change('stable',true);await press('Änderungen speichern');
  assert.equal(calls[2].p.config.watches[0].stable,true);
  change('kind','github');
  assert.equal(input('stable'),null);
});
browser('Startzeiten nur für passende Intervalle im Tagesraster. Ohne Sekunden und mit sofortigem Start als Vorgabe.',async t=>{
  const {change,press,input,calls,root}=await mount(t);
  assert.equal(input('start').step,'60');
  assert.equal(input('start').value,'');
  for(const min of [1,5,15,30,45,90,360,1440]){
    change('minutes',min);
    assert.equal(input('start').disabled,false);
    change('start','22:45');
    assert.match(root.textContent,/ab 22:45 Uhr/);
    change('minutes',min+1440);
    assert.equal(input('start').disabled,true);
    assert.equal(input('start').value,'');
  }
  change('minutes',37);
  await press('Änderungen speichern');
  assert.equal(calls[1].p.config.watches[0].start,'');
  change('minutes',60);
  change('start','08:02:46');
  await press('Änderungen speichern');
  assert.equal(calls.length,2);
  assert.match(root.textContent,/ohne Sekunden/);
  change('start','08:02');
  change('kind','kopia');
  assert.equal(input('start').value,'08:02');
  await press('Änderungen speichern');
  assert.equal(calls[2].p.config.watches[0].start,'08:02');
  assert.equal(input('start').value,'08:02');
  change('start','');
  await press('Änderungen speichern');
  assert.equal(calls[3].p.config.watches[0].start,'');
});
browser('Speicherbudget für 179 Image-Prüfungen mit Versionserkennung, Startzeit, sieben Kategorien und neun weiteren Prüfungen',async t=>{
  const s=state();
  const topics=['server-critical','server-health','server-updates','snapraid','security','requests','media'];
  s.config.categories=topics.map(id=>({...s.config.categories[0],id,name:'Meldungen für '+id,topic:id}));
  const kinds=['docker','disk','books','systemd','storage','debian','nextcloud','kopia','sabnzbd'];
  s.config.watches=kinds.map(id=>({...s.config.watches[0],id,kind:id,minutes:360,start:'22:00',stable:false,category:'server-updates'}));
  s.status.docker.images=Array.from({length:179},(_,i)=>({name:'host-'+i,
    image:'ghcr.io/organisation/ausfuehrlicher-containername-'+i+':'+['3.13-alpine','v2.1.0','latest','2.1-nightly'][i%4]}));
  const {root,press,calls,change}=await mount(t,s);
  change('image_start','22:00');
  await press('Alle sichtbaren auswählen');
  await press('Auswahl als Prüfungen übernehmen');
  await press('Änderungen speichern');
  assert.equal(calls.length,2,root.querySelector('[role=alert]')?.textContent);
  const payload=calls[1].p;
  assert.equal(payload.config.watches.length,188);
  for(const [i,w] of payload.config.watches.slice(9).entries()){
    assert.equal(w.stable,i%4<2);
    assert.equal(w.start,'22:00');
  }
  const bytes=Buffer.byteLength(JSON.stringify(payload));
  t.diagnostic('Beispiel mit Startzeiten und 179 Images · '+bytes+' Byte einschließlich Revision und Bestätigung');
  assert.ok(bytes<63000);
});
browser('Ausgelieferte Seite lädt #ntfy35 nach der Anmeldung und navigiert über die Wartung zurück',async t=>{
  const vm=require('node:vm');
  const folder=path.join(__dirname,'admin_static');
  const html=fs.readFileSync(path.join(folder,'index.html'),'utf8');
  // Execute the local scripts in their actual document order and shared browser scope.
  // No ResourceLoader. The fetch implementation below only returns in-memory fixtures.
  const dom=new JSDOM(html,{url:'https://library.invalid/#ntfy35',runScripts:'outside-only'});
  const w=dom.window,d=w.document;
  t.after(()=>w.close());
  const by=id=>d.getElementById(id);
  const errors=[],posts=[],jobs=new Map(),requests=[],prompts=[];
  let discard=false;
  w.addEventListener('error',e=>{errors.push(e.message);e.preventDefault();});
  w.scrollTo=()=>{};
  w.confirm=text=>{prompts.push(text);return discard;};
  d.cookie='sync_admin_csrf=offline-ui-fixture; path=/';
  const base={
    '/api/session':{authenticated:true,initialized:true},
    '/api/status':{},'/api/connections':{revision:1,profiles:[],schemas:{}},
    '/api/folders':{revision:1,rows:[],access_roots:[]},'/api/events':[]
  };
  const config=state('off');
  const replies={
    ntfy35_state:config,
    status:{config:{mode:'compare',tasks:[],zone:'Europe/Berlin'},host:{containers:[]},templates:[],decisions:{}}
  };
  const ok=value=>({status:200,ok:true,json:async()=>clone(value)});
  w.fetch=async(url,options)=>{
    requests.push(url);
    if(Object.hasOwn(base,url)&&!options.method)return ok(base[url]);
    if(url==='/api/modules'&&options.method==='POST'){
      const command=JSON.parse(options.body);
      posts.push(command);
      if(command.module==='maintenance22'&&options.headers['X-CSRF-Token']==='offline-ui-fixture'&&
         Object.hasOwn(replies,command.action)&&!jobs.has(command.id)){
        jobs.set(command.id,replies[command.action]);return ok({id:command.id});
      }
    }
    const job=String(url).match(/^\/api\/modules\/([a-f0-9]{32})$/);
    if(job&&jobs.has(job[1]))return ok({state:'done',result:jobs.get(job[1])});
    errors.push('Unerwartete API-Anfrage '+url);
    return {status:400,ok:false,json:async()=>({error:'Ungültige Testanfrage'})};
  };
  const later=w.setTimeout.bind(w);
  w.setTimeout=(fn,ms,...a)=>later(fn,ms===250?0:ms,...a);
  for(const node of d.querySelectorAll('script[src]')){
    const name=node.getAttribute('src');
    assert.match(name,/^\/[a-zA-Z0-9_]+\.js$/);
    assert.ok(node.defer);
    vm.runInContext(fs.readFileSync(path.join(folder,name.slice(1)),'utf8'),dom.getInternalVMContext(),{filename:name});
  }
  async function ready(predicate){
    for(let i=0;i<100&&!predicate()&&!errors.length;i++)await new Promise(r=>setTimeout(r,5));
    assert.deepEqual(errors,[]);
    assert.ok(predicate(),by('page-title').textContent+' · '+by('auth-error').textContent+' · '+by('global-message').textContent);
  }
  const nav=page=>d.querySelector('[data-page="'+page+'"]');
  const field=key=>by('page-ntfy35').querySelector('[name="'+key+'"]');
  await ready(()=>!!field('github_token'));
  assert.equal(requests[0],'/api/session');
  assert.equal(by('auth-screen').hidden,true);
  assert.equal(by('app-screen').hidden,false);
  assert.equal(by('page-ntfy35').hidden,false);
  assert.equal(by('global-message').textContent,'');
  assert.equal(by('page-title').textContent,'ntfy');
  assert.ok(nav('ntfy35').classList.contains('active'));
  assert.deepEqual(posts.map(p=>p.action),['ntfy35_state']);
  const secret=field('github_token');
  secret.value='temporary-draft';
  secret.dispatchEvent(new w.Event('input',{bubbles:true}));
  nav('maintenance22').click();
  by('refresh-button').click();
  assert.equal(w.location.hash,'#ntfy35');
  assert.equal(field('github_token'),secret);
  assert.equal(secret.value,'temporary-draft');
  assert.equal(prompts.length,2);
  assert.equal(posts.length,1);
  discard=true;
  nav('maintenance22').click();
  await ready(()=>by('page-maintenance22').textContent.includes('Aufgabe hinzufügen'));
  assert.equal(w.location.hash,'#maintenance22');
  assert.equal(by('page-ntfy35').childNodes.length,0);
  assert.equal(secret.value,'');
  assert.equal(w.BAntfy35.mayLeave,undefined);
  assert.equal(by('page-maintenance22').hidden,false);
  nav('ntfy35').click();
  await ready(()=>!!field('github_token'));
  assert.equal(w.location.hash,'#ntfy35');
  assert.equal(by('page-maintenance22').hidden,true);
  assert.equal(by('page-ntfy35').hidden,false);
  assert.notEqual(field('github_token'),secret);
  assert.equal(field('github_token').value,'');
  assert.deepEqual(posts.map(({module,action})=>[module,action]),[
    ['maintenance22','ntfy35_state'],['maintenance22','status'],['maintenance22','ntfy35_state']
  ]);
  assert.equal(JSON.stringify(posts).includes('temporary-draft'),false);
});
browser('232 Images über die bisherige Grenze hinweg mit Nachtstart übernehmen und einen Einzelzeitpunkt ändern',async t=>{
  const s=state();
  s.status.docker.images=Array.from({length:232},(_,i)=>({name:'host-'+i,image:'docker.io/library/image-'+i+':latest'}));
  const {root,press,calls,change}=await mount(t,s);
  await press('Alle sichtbaren auswählen');
  await press('Auswahl als Prüfungen übernehmen');
  const first=root.querySelector('[data-ntfy=watches] details[data-record]:not([data-record=docker])');
  change('start','03:25',first);
  await press('Änderungen speichern');
  assert.equal(calls.length,2,root.querySelector('[role=alert]')?.textContent);
  const items=calls[1].p.config.watches;
  assert.equal(items.length,233);
  assert.equal(items[1].start,'03:25');
  assert.ok(items.slice(2).every(w=>w.start==='00:25'));
  t.diagnostic('Beispiel mit 232 kurzen Image-Namen · '+Buffer.byteLength(JSON.stringify(calls[1].p))+' Byte');
});

browser('Bestand filtert alle Einträge über Seiten hinweg, kennzeichnet Inaktive und gibt nur Text aus',async t=>{
  const s=state();
  s.kinds.inventory='Docker-Image-Bestand';
  s.config.watches.push({...s.config.watches[0],id:'fleet',kind:'inventory',minutes:360});
  const inventory=Array.from({length:41},(_,i)=>({image:'test/app:'+i,containers:['svc-'+i],inactive:[],
    state:'Aktuell',platform:'linux/arm64',last:1700000000,detail:''}));
  Object.assign(inventory[39],{state:'Ohne Registry',inactive:['svc-39'],detail:'<img src=x>'});
  Object.assign(inventory[0],{state:'Prüffehler',retries:[
    {check:'Version',failures:2,at:1700001200},{check:'Manifest',failures:1,at:1700002400}]});
  s.status.fleet={inventory,more:true,retry_at:1700001200,next:1700014400};
  const {root,press,row,input}=await mount(t,s);
  const el=row('fleet');
  assert.equal(input('include',el),null);
  assert.equal(el.querySelectorAll('tbody tr').length,25);
  assert.match(el.textContent,/Nächste Wiederholung ab .* · Regulär /);
  assert.match(el.textContent,/Version · 2 Fehlversuche · Wiederholung ab /);
  assert.match(el.textContent,/Manifest · 1 Fehlversuch · Wiederholung ab /);
  await press('Weitere Images anzeigen',el);
  assert.equal(el.querySelectorAll('tbody tr').length,41);
  const filter=el.querySelector('input[type=search]');
  filter.value='SVC-39';filter.oninput();
  assert.equal(el.querySelectorAll('tbody tr').length,1);
  assert.match(el.textContent,/svc-39 \(inaktiv\)/);
  assert.equal(root.querySelector('img'),null);
  filter.value='';filter.oninput();
  const status=el.querySelector('details').querySelector('select');
  status.value='Ohne Registry';status.onchange();
  assert.equal(el.querySelectorAll('tbody tr').length,1);
});

browser('Hibiscus-Referenz ist optional, gilt nur für den Bestand und bleibt ohne Eingabe aus der Konfiguration',async t=>{
  const s=state('selective');
  s.kinds.inventory='Docker-Image-Bestand';
  s.config.watches.push({...s.config.watches[0],id:'fleet',kind:'inventory',minutes:360,send:true});
  const {row,button,press,change,calls,input}=await mount(t,s);
  const key='hibiscus_reference',fleet=()=>row('fleet'),ref='2.12.4@sha256:'+'1a'.repeat(32);
  assert.equal(input(key,row('docker')),null);
  assert.equal(input(key,fleet()).value,'');
  assert.ok(button('Änderungen speichern').disabled);
  assert.match(fleet().textContent,/Nur für ghcr\.io\/volschin\/hibiscus-server/);
  assert.match(fleet().textContent,/Digest lokal.*Anwendungsversion beim Hersteller.*Registry-Abruf entfällt/);
  change('minutes',720,fleet());
  await press('Änderungen speichern');
  assert.ok(calls[1].p.config.watches[1].send);
  assert.ok(!JSON.stringify(calls[1].p).includes(key));
  change(key,ref,fleet());
  assert.equal(input('send',fleet()).checked,false);
  await press('Änderungen speichern');
  assert.equal(calls[2].p.config.watches[1][key],ref);
  assert.equal(input(key,fleet()).value,ref);
  change(key,'',fleet());
  await press('Änderungen speichern');
  assert.ok(!JSON.stringify(calls[3].p).includes(key));
  change(key,ref,fleet());
  change('kind','github',fleet());
  assert.equal(input(key,fleet()),null);
  change('target','example/repo',fleet());
  await press('Änderungen speichern');
  assert.ok(!JSON.stringify(calls[4].p).includes(key));
  change('kind','inventory',fleet());
  assert.equal(input(key,fleet()).value,'');
});

browser('Hibiscus-Referenz verlangt drei gültige Versionszahlen und genau 64 kleine Hexziffern',async t=>{
  const s=state();
  s.kinds.inventory='Docker-Image-Bestand';
  s.config.watches.push({...s.config.watches[0],id:'fleet',kind:'inventory',minutes:360});
  const {row,root,press,change,calls}=await mount(t,s);
  const key='hibiscus_reference',digest='a'.repeat(64),suffix='@sha256:'+digest,ref='2.12.4'+suffix;
  for(const bad of ['2.12.4','2.12.4@sha1:'+digest,ref.slice(1),ref.slice(0,-1),ref+'a',ref+' ',
    ref.replace(digest,digest.toUpperCase()),ref.replace(digest,'g'.repeat(64)),
    ...['02.12.4','2.012.4','2.12.04','2.12','v2.12.4','2.12.4-beta','1000000.1.1','1.1000000.1','0.0.1000000'].map(tag=>tag+suffix)]){
    const field=change(key,bad,row('fleet'));
    await press('Änderungen speichern');
    assert.equal(calls.length,1,bad);
    assert.equal(root.ownerDocument.activeElement,field);
    assert.match(root.querySelector('[role=alert]').textContent,/Hibiscus-Referenz.*64/);
  }
  for(const tag of ['0.0.0','999999.999999.999999','2.12.4']){
    const field=change(key,tag+suffix,row('fleet'));
    assert.ok(field.checkValidity());
    await press('Änderungen speichern');
    assert.equal(calls.at(-1).p.config.watches[1][key],tag+suffix);
  }
});

browser('Einmaltest im Beobachtungsmodus verlangt Anmeldung und Kontrollabruf und wechselt zum Verlauf',async t=>{
  const s=state();s.config.auth='token';s.secret_saved.token=true;
  const {change,button,press,calls,root}=await mount(t,s);
  assert.ok(button('Testnachricht senden').disabled);
  change('verify_test',true);
  assert.equal(button('Testnachricht senden').disabled,false);
  await press('Testnachricht senden');
  assert.deepEqual(calls[1],{op:'ntfy35_test',p:{revision:'rev1',confirm:true,id:'infra',one_shot:true,verify_cache:true}});
  assert.equal(root.querySelector('[data-ntfy="queue"]').hidden,false);
});

browser('Testnachweis unterscheidet Server, Speicher und manuelle Empfangsbestätigung',async t=>{
  const s=state();
  const receipt={id:'abcdefghij',topic:'server-health',time:1700000000,cache:'confirmed',device_until:Date.now()/1000+120,device_tries_left:5};
  s.history=[{state:'test',title:'Test',at:1700000000,receipt,category:'infra'}];
  const {root,input,press,calls}=await mount(t,s,()=>{
    receipt.device_at=1700000010;return clone(s);
  });
  assert.match(root.textContent,/Im ntfy-Speicher bestätigt/);
  assert.doesNotMatch(root.textContent,/Empfang per Prüfcode bestätigt/);
  input('receipt_code').value='ABC';
  await press('Empfang bestätigen');
  assert.equal(calls.length,1);
  input('receipt_code').value='abcdef123456';
  await press('Empfang bestätigen');
  assert.deepEqual(calls[1],{op:'ntfy35_confirm_receipt',p:{revision:'rev1',confirm:true,id:receipt.id,code:'abcdef123456'}});
  assert.equal(input('receipt_code'),null);
  assert.match(root.textContent,/Empfang per Prüfcode bestätigt/);
  assert.doesNotMatch(root.textContent,/abcdef123456/);
});
browser('Kopia und SABnzbd trennen Abruffehler von Auftragsdaten und prüfen die Versandfreigabe neu',async t=>{
  for (const kind of ['kopia','sabnzbd']){
    const s=state('selective');
    s.config.categories.push({...s.config.categories[0],id:'main',topic:'media',name:'Medien'});
    s.config.watches[0]={...s.config.watches[0],kind,send:true,category:'main'};
    const {change,press,input,row,calls}=await mount(t,s);
    await press('Prüfungen');
    assert.equal(input('health_category',row('docker')).value,'');
    change('health_category','infra',row('docker'));
    assert.equal(input('send',row('docker')).checked,false);
    await press('Änderungen speichern');
    assert.equal(calls[1].p.config.watches[0].health_category,'infra');
    assert.equal(calls[1].p.config.watches[0].category,'main');
    change('kind','docker',row('docker'));
    assert.equal(input('health_category',row('docker')),null);
    await press('Änderungen speichern');
    assert.equal(calls[2].p.config.watches[0].health_category,undefined);
  }
});
browser('Automatische Bereinigung je Prüfung, Beleganzeige und Speicherung ohne Freigabeänderung',async t=>{
  const s=state('live');
  s.status.docker.retired61=[{name:'<img src=x>',reason:'Entfernte Testinstanz',at:1711100000}];
  const {root,press,row,input,change,calls}=await mount(t,s);
  await press('Prüfungen');
  assert.equal(input('auto_cleanup',row('docker')).checked,true);
  assert.match(root.textContent,/Entfernte Testinstanz/);
  assert.equal(root.querySelector('img[src=x]'),null);
  change('auto_cleanup',false,row('docker'));
  await press('Änderungen speichern');
  assert.equal(calls.at(-1).p.config.watches[0].auto_cleanup,false);
  assert.equal(calls.at(-1).p.config.mode,'live');
  change('kind','disk',row('docker'));
  assert.equal(input('auto_cleanup',row('docker')),null);
});
