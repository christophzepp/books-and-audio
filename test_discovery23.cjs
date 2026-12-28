'use strict';
const fs=require('node:fs'), vm=require('node:vm');
const assert=require('node:assert/strict');
const test=require('node:test');
class El {
  constructor(tag){this.tagName=tag;this.children=[];this.text='';this.value='';}
  append(child){child.remove();child.parentElement=this;this.children.push(child);}
  get firstElementChild(){return this.children[0];}
  set textContent(s){this.text=s;}
  get textContent(){return this.text+this.children.map(c=>c.textContent).join('');}
  addEventListener(){}
  remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(x=>x!==this);}
  setAttribute(){}
  replaceChildren(...children){this.children=[];for(const c of children)this.append(c);}
  all(){return [this,...this.children.flatMap(c=>c.all())];}
}
function setup(){
  let window={confirm:()=>true},root,find;
  try{
    const {JSDOM}=require('jsdom');
    const doc=new JSDOM('<main/>').window.document;
    root=doc.querySelector('main');
    window.document=doc;
    find=tag=>Array.from(doc.querySelectorAll(tag));
  }catch(e){
    if(e.code!=='MODULE_NOT_FOUND')throw e;
    root=new El('main');
    window.document={createElement:t=>new El(t)};
    find=tag=>root.all().filter(n=>n.tagName===tag);
  }
  vm.runInNewContext(fs.readFileSync('admin_static/discovery23.js','utf8'),{window,document:window.document,URL});
  const calls=[];
  const settings={plan:{enabled:false,minutes:120,count:1},last:null,revision:'r',ready:true};
  const copy={profiles:{radarr:{active:true,root:'/downloads',revision:'x'}},history:[]};
  const pow={services:['plex'],enabled:true,copy,weights:{watch_history_weight:4},
    mix:{},rank:{weight_similarity:1},filters:{fields:{score:'num'},rules:[],operators:{num:['gte']}}};
  const replies={state:settings,pow_state:pow,peer_state:{},save:settings,
    pow_imports:{rows:[{candidate:'Film',score:.8,title:'Movie',entry:'abc',notes:[]}],total:1},
    pow_manual_preview:{key:'p',files:[{targets:['Film'],size:123,ids:[1],file:'x.mp4'}],parent:'Film',covered:0},
    pow_manual_copy:copy,tubi_rules:{note:'Passende Regel',rule:{output:'flac',sample:44100}},
    preview:{note:'Simuliert',rows:[]},tubi_state:{revision:'c',history:[],pending:[],config:{rules:[{key:'flac:24:>48000',value:'flac:16:44100'}],artists:[],lyrics:false,gain:false,cover:false}},
    tubi_find:{rows:[{id:10,title:'Album',artist:'Artist'}]},
    tubi_preview:{complete:true,key:'k',artist:'Artist',title:'Album',tracks:[{id:'one',size:2000,format:'flac',title:'First'}]},
    pow_index_list:{schedule:{enabled:false,hours:24,status:'Aus'},page:1,rows:[],count:0}};
  const defaults={name:'',catalogue:'plex',genres:[],seed:'',aliases:{},blocked:[],excluded:[],
    min_artists:3,per_artist:3,limit:24,sonic:false,hours:24,scheduled:false};
  replies.pow_mix_list={rows:[],revision:'mix',defaults};
  replies.pow_mix_save={rows:[{id:'one',valid:true,count:0,config:{...defaults,name:'Workout',genres:['Rock']}}],revision:'rev2',defaults};
  replies.pow_mix_generate={rows:[{...replies.pow_mix_save.rows[0],count:1}],revision:'rev3',defaults};
  replies.pow_mix_remove=replies.pow_mix_list;
  replies.pow_mix_bulk=replies.pow_mix_save;
  replies.pow_accuracy_list={overall:{total:1,parse_ok_rate:1,agree_rate:1,outcome_agreement_rate:null,
    outcome_sample_size:0,undecided:0},models:[],services:[],versions:[],page:1,
    rows:[{id:'sample1',revision:'rev',at:10,title:'Album',candidate:'Title',service:'lidarr',
      model:'M',provider:'P',parse_ok:true,agrees:true,confidence:.85,score:.9}]};
  replies.pow_accuracy_label=replies.pow_accuracy_list;
  replies.tubi_apply=replies.tubi_state;
  replies.studio_state={revision:'profile',config:{},archive:[],additions:[]};
  replies.studio_full_sync={phase:'ready',token:'plan',changes:1,written:0,claimed:0,seen:2,
    opts:{},page:1,skipped:1,unchanged:0,rows:[{name:'Artist',fields:['is_monitored_lidarr']}]};
  replies.studio_report={plays:3,reports:4,duplicates:1,added:0,sources:{lastfm:4},
    errors:[],examples:[{artist:'A',title:'Musik',sources:['plex','lastfm'],primary:'plex'}],artists:[]};
  replies.pow_sections_profile={config:{explain_model:''},revision:'cine',explain_models:{test:'KI im Haus'}};
  replies.pow_sections_save=replies.pow_sections_profile;
  replies.pow_remove_state={enabled:false,rows:[],days:7,history:[],bytes:0,revision:'off'};
  replies.pow_remove_grant={...replies.pow_remove_state,revision:'on',enabled:true};
  replies.pow_audit_state={revision:'audit',jobs:{},log:[],changed:[]};
  replies.pow_audit_save=replies.pow_audit_state;
  replies.pow_queue_list={rows:[{id:'one',seen:123,score:.8,title:'Album',status:'orphan_pending'}],summary:{total:1},revision:'a'};
  replies.pow_queue_mark={rows:[],summary:{total:0},revision:'b'};
  replies.pow_packs_state={rows:[],config:{days:30,hours:24,minimum:90,anime:true,anime_minimum:80},revision:'a',checked:0,skipped:0};
  replies.pow_packs_run={...replies.pow_packs_state,revision:'b',checked:1,rows:[{title:'Show',scope:'S01',id:'case',missing:['S01E02'],present:1,total:2}]};
  replies.pow_packs_ignore={...replies.pow_packs_state,revision:'c',rows:[{...replies.pow_packs_run.rows[0],ignored:true}]};
  replies.pow_packs_pull={page:1,total:1,new:1,rows:[{status:'grabbed',date:100,title:'Archived song'}]};
  const call=async(action,args)=>{
    assert.match(action,/^discovery_plus_/);
    const key=action.slice('discovery_plus_'.length);
    assert.ok(Object.hasOwn(replies,key),key);
    calls.push({key,args});
    return typeof replies[key]==='function'?replies[key](args):replies[key];
  };
  return {root,find,calls,window,pow,replies,mount:()=>window.BAdiscovery23(root,call),click:async title=>{
    const button=find('button').find(b=>b.textContent===title);
    assert.ok(button,title);await button.onclick();
    assert.doesNotMatch(root.textContent,/Aktion fehlgeschlagen|ReferenceError/);
  }};
}

test('Löschvorschläge prüfen alle Seiten und lesen vor der Einzelprüfung erneut',async()=>{
  const gui=setup();
  gui.replies.pow_library=args=>({snapshot:'a',page:args.page,total:102,more:args.page===1,
    rows:[{id:String(args.page),title:'Titelnummer '+args.page,parent:'Album',score:40*args.page,
      bytes:234,plays:3,...(args.suggestions?{}:{selection:'no-grant'})}]});
  await gui.mount();
  assert.ok(!gui.calls.some(c=>c.key==='pow_library'));
  await gui.click('Löschvorschläge ermitteln');
  assert.match(gui.root.textContent,/2 Treffer/);
  assert.ok(gui.root.textContent.indexOf('Titelnummer 2')<gui.root.textContent.indexOf('Titelnummer 1'));
  assert.equal(gui.calls.at(-1).args.suggestions,true);
  await gui.click('Vorschlag einzeln prüfen');
  assert.equal(gui.calls.at(-1).args.page,2);
  assert.ok(!gui.calls.at(-1).args.suggestions);
  assert.ok(!gui.calls.some(c=>c.key.includes('execute')));
  gui.replies.pow_library=args=>({snapshot:String(args.page),page:args.page,total:102,more:args.page===1,rows:[]});
  await gui.click('Löschvorschläge ermitteln');
  assert.match(gui.root.textContent,/Unvollständige Prüfung verworfen/);
  assert.doesNotMatch(gui.root.textContent,/Titelnummer/);
});

test('Bibliotheksmodell ändert sich erst mit bestätigtem Bereichsprofil',async()=>{
  const gui=setup();
  await gui.mount();
  await gui.click('Bereichsprofil laden');
  const selector=gui.find('select').find(s=>s.textContent.includes('KI im Haus'));
  assert.ok(selector);
  selector.value='test';
  gui.window.confirm=()=>false;
  await gui.click('Bereichsprofil speichern');
  assert.equal(gui.calls.at(-1).key,'pow_sections_profile');
  gui.window.confirm=()=>true;
  await gui.click('Bereichsprofil speichern');
  const {key,args}=gui.calls.at(-1);
  assert.equal(key,'pow_sections_save');
  assert.equal(args.config.explain_model,'test');
  assert.equal(args.revision,'cine');
  assert.equal(args.confirm,true);
});

test('Powarr archive and coverage report require explicit requests and fresh revisions',async()=>{
  const gui=setup();
  gui.pow.services.push('sonarr');
  await gui.mount();
  await gui.click('Paketprüfung laden');
  assert.equal(gui.calls.at(-1).key,'pow_packs_state');
  gui.window.confirm=()=>false;
  await gui.click('Einstellungen übernehmen und jetzt prüfen');
  assert.equal(gui.calls.at(-1).key,'pow_packs_state');
  gui.window.confirm=()=>true;
  await gui.click('Einstellungen übernehmen und jetzt prüfen');
  const sent=gui.calls.at(-1);
  assert.equal(sent.args.service,'sonarr');
  assert.equal(sent.args.revision,'a');
  assert.equal(sent.args.anime_minimum,80);
  assert.match(gui.root.textContent,/S01E02/);
  await gui.click('Prüffund verwerfen');
  assert.equal(gui.calls.at(-1).args.revision,'b');
  assert.match(gui.root.textContent,/Erneut öffnen/);
  await gui.click('Archiv ergänzen');
  assert.equal(gui.calls.at(-1).args.service,'lidarr');
  assert.match(gui.root.textContent,/Archived song/);
});

test('discovery render only reads local state and preview does not save',async()=>{
  const gui=setup();
  await gui.mount();
  assert.deepEqual(gui.calls.map(c=>c.key),['state','pow_state','peer_state']);
  await gui.click('Gespeicherten Plan simulieren');
  assert.equal(gui.calls.at(-1).key,'preview');
  assert.match(gui.root.textContent,/Simuliert/);
  await gui.click('Regeln und Exporte laden');
  await gui.click('Regeln testen');
  assert.equal(gui.calls.at(-1).args.rules[0].key,'flac:24:>48000');
  assert.match(gui.root.textContent,/44100 Hz/);
});

test('manual copy requires a separate click and positive confirmation',async()=>{
  const ui=setup();
  await ui.mount();
  ui.find('select').find(s=>s.value==='lidarr').value='radarr';
  await ui.click('Zuordnungen prüfen');
  await ui.click('Kopierimport prüfen');
  ui.window.confirm=()=>false;
  await ui.click('Einmaligen Kopierimport bestätigen');
  assert.equal(ui.calls.at(-1).key,'pow_manual_preview');
  ui.window.confirm=()=>true;
  await ui.click('Einmaligen Kopierimport bestätigen');
  assert.equal(ui.calls.at(-1).key,'pow_manual_copy');
  assert.equal(ui.calls.at(-1).args.key,'p');
});

test('local audio export requires review and confirmation',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Regeln und Exporte laden');
  await ui.click('Alben suchen');
  await ui.click('Artist · Album');
  ui.find('input').find(x=>x.parentElement.textContent.startsWith('First')).checked=true;
  ui.window.confirm=()=>false;
  await ui.click('Audioexport vormerken');
  assert.equal(ui.calls.at(-1).key,'tubi_preview');
  ui.window.confirm=()=>true;
  await ui.click('Audioexport vormerken');
  assert.equal(ui.calls.at(-1).key,'tubi_apply');
  assert.equal(ui.calls.at(-1).args.ids[0],'one');
});
test('local catalog is read separately from scanner',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Lokalen Bestand anzeigen');
  assert.equal(ui.calls.at(-1).key,'pow_index_list');
  assert.match(ui.root.textContent,/Noch kein vollständiger Bestand/);
  assert.doesNotMatch(ui.root.textContent,/Powarr|Tubifarry|Search Sniper/);
});

test('album gain automatically selects all confirmed tracks and passes targets',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Regeln und Exporte laden');
  await ui.click('Alben suchen');
  await ui.click('Artist · Album');
  const gain=ui.find('input').find(x=>x.parentElement.textContent.startsWith('Album-Gain für'));
  gain.checked=true;
  gain.onchange();
  await ui.click('Audioexport vormerken');
  const {key,args}=ui.calls.at(-1);
  assert.equal(key,'tubi_apply');
  assert.equal(args.ids[0],'one');
  assert.equal(args.album_gain,true);
  assert.equal(args.loudness,-18);
  assert.equal(args.true_peak,true);
});

test('manual outcome feedback is independent of import decisions',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Trefferrate laden');
  assert.match(ui.root.textContent,/Album → Title/);
  await ui.click('Zuordnung richtig');
  const {key,args}=ui.calls.at(-1);
  assert.equal(key,'pow_accuracy_label');
  assert.equal(args.id,'sample1');
  assert.equal(args.outcome,'accepted');
  assert.equal(args.revision,'rev');
  assert.equal(ui.calls.length,5);
});

test('result tools work before the recommendations page is mounted',async()=>{
  const gui=setup();
  vm.runInNewContext(fs.readFileSync('admin_static/music_discovery.js','utf8'),{window:gui.window,document:gui.window.document,URL});
  const call=async action=>{assert.equal(action,'list');return {sources:{},enabled:true,playlist:false};};
  const tools=await gui.window.BAmusicDiscovery(null,call,true);
  tools.results(gui.root,{rows:[{title:'Title',artist:'Artist',kind:'track',id:'1'}]},'plex');
  assert.match(gui.root.textContent,/Title/);
});

test('named playlist drafts save and refresh separately from Plex writes',async()=>{
  const gui=setup();
  await gui.mount();
  await gui.click('Playlistvorlagen laden');
  const input=name=>gui.find('input').find(x=>x.parentElement.textContent.startsWith(name));
  input('Name der Vorlage').value='Workout';
  input('Genres, etwa').value='Rock, Hip-Hop';
  input('Aliasse, etwa').value='Rap=Hip Hop';
  input('Entwurf automatisch').checked=true;
  gui.window.confirm=()=>false;
  await gui.click('Playlistvorlage speichern');
  assert.equal(gui.calls.at(-1).key,'pow_mix_list');
  gui.window.confirm=()=>true;
  await gui.click('Playlistvorlage speichern');
  const event=gui.calls.at(-1);
  assert.equal(event.key,'pow_mix_save');
  assert.equal(event.args.config.aliases.Rap,'Hip Hop');
  assert.equal(event.args.config.genres[1],'Hip-Hop');
  assert.equal(event.args.config.scheduled,true);
  await gui.click('Entwurf erstellen');
  assert.equal(gui.calls.at(-1).args.revision,'rev2');
  assert.match(gui.root.textContent,/Titelauswahl prüfen/);
  await gui.click('Vorlage entfernen');
  assert.equal(gui.calls.at(-1).key,'pow_mix_remove');
  assert.equal(gui.calls.at(-1).args.revision,'rev3');
});

test('bulk presets parse original name and genre format and guard external queries',async()=>{
  const gui=setup();
  await gui.mount();
  await gui.click('Playlistvorlagen laden');
  const [groups,related]=gui.find('textarea').filter(e=>e.parentElement.textContent.startsWith('Name = '));
  groups.value='Bewegung = Rock, Pop\nFokus = Jazz';
  related.value='Bekanntes = Künstler';
  await gui.click('Vorlagen gemeinsam speichern');
  assert.equal(gui.calls.at(-1).key,'pow_mix_list');
  gui.find('input').find(e=>e.parentElement.textContent.startsWith('Bei der Erstellung')).checked=true;
  await gui.click('Vorlagen gemeinsam speichern');
  const event=gui.calls.at(-1);
  assert.equal(event.key,'pow_mix_bulk');
  assert.equal(event.args.configs.length,3);
  assert.equal(event.args.configs[0].genres[1],'Pop');
  assert.equal(event.args.configs[1].name,'Fokus');
  assert.equal(event.args.configs[2].seed,'Künstler');
});

test('personal profile shows deduplicated local playback without starting sync',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Hörprofil und Zeitplan laden');
  await ui.click('Hörprofil anzeigen');
  assert.equal(ui.calls.at(-1).key,'studio_report');
  assert.equal(ui.calls.at(-1).args.revision,'profile');
  assert.match(ui.root.textContent,/3 Wiedergaben aus 4 Meldungen/);
  assert.match(ui.root.textContent,/plex \+ lastfm → plex/);
});

test('manual disposal remains off unless separately confirmed',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Berechtigung und Verlauf laden');
  ui.window.confirm=()=>false;
  await ui.click('Einzelentfernung aktivieren');
  assert.equal(ui.calls.at(-1).key,'pow_remove_state');
  ui.window.confirm=()=>true;
  await ui.click('Einzelentfernung aktivieren');
  assert.equal(ui.calls.at(-1).key,'pow_remove_grant');
  assert.equal(ui.calls.at(-1).args.days,7);
  assert.equal(ui.calls.at(-1).args.enabled,true);
  await ui.click('Entfernung deaktivieren');
  assert.equal(ui.calls.at(-1).args.enabled,false);
});

test('second AI opinion is off by default and a schedule requires confirmation',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Prüfplan laden');
  ui.window.confirm=()=>false;
  await ui.click('Prüfung mit aktuellen Eingaben planen');
  assert.equal(ui.calls.at(-1).key,'pow_audit_state');
  ui.window.confirm=()=>true;
  await ui.click('Prüfung mit aktuellen Eingaben planen');
  assert.equal(ui.calls.at(-1).key,'pow_audit_save');
  assert.equal(ui.calls.at(-1).args.second,false);
});

test('local queue triage checks confirmation and passes only selected keys',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Lokale Fälle laden');
  await ui.click('Erste 100 auswählen');
  ui.window.confirm=()=>false;
  await ui.click('Als fehlend bestätigen');
  assert.equal(ui.calls.at(-1).key,'pow_queue_list');
  ui.window.confirm=()=>true;
  await ui.click('Als fehlend bestätigen');
  const last=ui.calls.at(-1);
  assert.equal(last.key,'pow_queue_mark');
  assert.equal(last.args.ids.join(','),'one');
  assert.equal(last.args.target,'orphaned');
  assert.equal(last.args.revision,'a');
});

test('Client removal result can be checked again without sending the deletion twice',async()=>{
  const ui=setup();
  ui.replies.pow_queue_list.rows[0].status='rejected';
  ui.replies.pow_triage_verify={removed:true,files_verified:true,client_verified:true,count:2};
  await ui.mount();
  await ui.click('Lokale Fälle laden');
  await ui.click('Endzustand eines Löschauftrags erneut prüfen');
  assert.equal(ui.calls.at(-1).key,'pow_triage_verify');
  assert.equal(ui.calls.at(-1).args.case,'one');
  assert.ok(!ui.calls.some(c=>c.key==='pow_triage_confirm'));
  assert.match(ui.root.textContent,/alle 2 geprüften Dateien/);
});

test('Qdrant full_sync starts with consent, metadata only, and a separate confirmation',async()=>{
  const ui=setup();
  await ui.mount();
  await ui.click('Hörprofil und Zeitplan laden');
  assert.equal(ui.calls.at(-1).key,'studio_state');
  ui.window.confirm=()=>false;
  await ui.click('Künstlerdaten vergleichen');
  assert.equal(ui.calls.at(-1).key,'studio_state');
  ui.window.confirm=()=>true;
  await ui.click('Künstlerdaten vergleichen');
  const first=ui.calls.at(-1);
  assert.equal(first.key,'studio_full_sync');
  assert.equal(first.args.mode,'preview');
  assert.equal(first.args.consent,true);
  for(const key of ['lastfm','plex','era','legacy','retire'])assert.equal(first.args[key],false);
  assert.match(ui.root.textContent,/Artist · Überwachung/);
  ui.window.confirm=()=>false;
  await ui.click('Geprüfte Änderungen an Qdrant senden');
  assert.equal(ui.calls.at(-1),first);
  ui.window.confirm=()=>true;
  await ui.click('Geprüfte Änderungen an Qdrant senden');
  assert.equal(ui.calls.at(-1).args.mode,'apply');
  assert.equal(ui.calls.at(-1).args.token,'plan');
  assert.equal(ui.calls.at(-1).args.confirm,true);
});

test('Archiv → Hörproben → Markierung für Lidarr erfordert getrennte Schritte',async()=>{
  const ui=setup();
  const rec=id=>({id,artist:'Artist '+id,bucket:'close',score:2,seeds:['start'],tags:[],sources:[],mbid:id==='X'?'one':''});
  const archive=[{batch:'demo',seeds:['start'],at:1000,rows:['X','Y','Z'].map(rec)}];
  ui.replies.studio_state={...ui.replies.studio_state,archive,sample_queues:{demo:{count:2,stamp:'one'}}};
  ui.replies.studio_samples=args=>{
    assert.equal(args.batch,'demo');
    assert.equal(args.restore,true);
    assert.equal(args.consent,undefined);
    assert.equal(args.queue_stamp,undefined);
    return {providers:['local'],queue_stamp:'one',samples:['X','Y'].map(id=>({id,artist:'Artist '+id,sources:[]}))};
  };
  await ui.mount();
  await ui.click('Hörprofil und Zeitplan laden');
  await ui.click('Gespeicherte Hörproben öffnen (2)');
  assert.equal(ui.calls.at(-1).key,'studio_samples');
  const before=ui.calls.length;
  await ui.click('Diese Künstler im Vorschlag markieren');
  assert.match(ui.root.textContent,/2 markiert\. 1 ohne MusicBrainz-ID/);
  const fields=ui.find('label').filter(l=>l.textContent.startsWith('Artist ')).map(l=>l.children[0]);
  assert.deepEqual(fields.map(f=>f.checked),[true,true,false]);
  assert.equal(ui.calls.length,before);
  await ui.click('Sammelaufnahme prüfen');
  assert.match(ui.root.textContent,/Für jede Aufnahme eine MusicBrainz-ID/);
  assert.equal(ui.calls.length,before);
  fields[1].checked=false;
  ui.replies.studio_preview_add={artists:[{artistName:'X',foreignArtistId:'one',rootFolderPath:'/music'}],key:'demo'};
  ui.window.confirm=()=>false;
  await ui.click('Sammelaufnahme prüfen');
  assert.equal(ui.calls.length,before+1);
  assert.equal(ui.calls.at(-1).key,'studio_preview_add');
  assert.deepEqual([...ui.calls.at(-1).args.ids],['X']);
  assert.ok(!ui.calls.some(c=>c.key==='studio_add'));
});
