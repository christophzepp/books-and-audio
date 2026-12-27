const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const src=fs.readFileSync(path.join(__dirname,'admin_static/care23.js'),'utf8');

class Element{
  constructor(tagName){this.tagName=tagName;this.textContent='';this.children=[];}
  append(child){child.parentNode=this;this.children.push(child);}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this[k]=v;}
  all(){return [this,...this.children.flatMap(e=>e.all())];}
  byText(text){const node=this.all().find(n=>n.textContent===text);assert.ok(node,'Missing element '+text);return node;}
  output(){return this.all().map(n=>n.textContent).join('|');}
}
async function mount(handler,accept=true){
  const window={crypto:require('node:crypto').webcrypto},root=new Element('div'), calls=[];
  vm.runInNewContext(src,{window,URL,document:{createElement:t=>new Element(t)},confirm:()=>accept});
  const settings={inbox:'/ssd_downloads',enabled:true,torrents:['q','rTorrent','aMule'],peers:['q','rTorrent','aMule'],
    rules:{speed:0,upper:100,lower:0,private:false,metadata:false,community:false,tags:[],hashes:[],trackers:[]}};
  await window.BAcare23(root,async(action,p)=>{
    assert.match(action,/^cleanup_care_/);
    const op=action.slice('cleanup_care_'.length);
    calls.push(op);
    if(op==='status')return settings;
    return handler(op,p);
  });
  return {root,calls};
}

test('no helper links, keys or media fetches while rendering',async()=>{
  const {root,calls}=await mount(()=>assert.fail('unexpected request'));
  assert.deepEqual(calls,['status']);
  assert.ok(!root.all().some(n=>n.tagName==='a'||n.type==='password'));
  assert.ok(root.byText('Albumprüfung und Arbeitsbibliothek mit Beets'));
});

test('nested inboxes bind actions to visible, editable rows',async()=>{
  const {root,calls}=await mount(op=>{
    assert.equal(op,'plus_inbox_list');
    return {folders:{'Uploads/Klassik':{rows:[{id:'one',file:'A.flac',artist:'Test',editable:true,tagged:true},
                                      {id:'two',file:'B.flac',editable:false,tagged:false}],
      options:{mode:'off',delay:60,hide:[],separator:'; ',ignore:true},count:2,size:4000,tagged:1,imported:0}}};
  });
  await root.byText('Eingänge laden').onclick();
  assert.ok(root.byText('Klassik'));
  root.byText('Ordner für Sammelaktion wählen').children[0].checked=true;
  root.byText('Beschriftung').children[0].value='Gute Alben';
  root.byText('Aktion').children[0].value='compare';
  root.byText('Standardauswahl').children[0].value='tagged';
  await root.byText('Schaltfläche anlegen').onclick();
  await root.byText('Gute Alben').onclick();
  assert.ok(root.byText('1 von 20 Titeln ausgewählt'));
  assert.deepEqual(calls,['status','plus_inbox_list']);
});

test('manual stage requires confirmation, binds token to original path',async()=>{
  for(const accept of [true,false]){
    const {root,calls}=await mount((op,p)=>{
      if(op==='beets_stage_offer')return {title:'Example',size:5000,files:['demo.flac'],token:'one'};
      assert.equal(op,'beets_stage');assert.equal(p.path,'/ssd_downloads/Foo');assert.equal(p.token,'one');
      return {added:1,pending:1};
    },accept);
    root.byText('Albumordner').children[0].value='/ssd_downloads/Foo';
    await root.byText('Ordner prüfen').onclick();
    assert.match(root.output(),/demo.flac/);
    await root.byText('Lokale Prüfung vormerken').onclick();
    assert.deepEqual(calls,accept?['status','beets_stage_offer','beets_stage']:['status','beets_stage_offer']);
  }
});

test('approved transfer pauses only the selected torrent',async()=>{
  const {root,calls}=await mount((op,p)=>{
    assert.equal(p.name,'q');
    if(op==='seed_rules')return {revision:1,category:'music',rules:[{name:'eins',priority:1}]};
    if(op==='seeding')return {token:'secret',rows:[{name:'<test>',stamp:'exact',reason:'Ready'}],total:1};
    assert.equal(p.token,'secret');assert.equal(p.stamp,'exact');assert.equal(p.confirm,true);
    return {accepted:true};
  });
  root.byText('Torrent-Profil').children[0].value='q';
  await root.byText('Regeln laden').onclick();
  await root.byText('Aktuelle Übertragungen bewerten').onclick();
  assert.ok(!root.all().some(n=>n.innerHTML));
  await root.byText('Seeding pausieren').onclick();
  assert.deepEqual(calls,['status','seed_rules','seeding','seed_pause']);
});

test('grouped comparison binds proposal to track choices and token',async()=>{
  const {root,calls}=await mount((op,p)=>{
    if(op==='beets_library')return {rows:[{id:'one',name:'test.flac',editable:true}],stats:{},total:1};
    assert.equal(p.artist,4);assert.equal(p.album,5);
    assert.deepEqual(Array.from(p.ids),['one']);
    if(op==='beets_compare')return {reference:'r',album:'Music',artist:'Band',release:'MBID',missing:[],tracks:1,
      entries:[{id:'one',name:'test.flac',title:'old',choices:[{track:2,title:'Title',reasons:[]}],suggested:2}]};
    assert.equal(p.mapping.one,2);assert.equal(p.reference,'r');
    if(op==='beets_plan')return {token:'t',changes:[{name:'test.flac',before:{title:'old'},after:{title:'Title'}}]};
    assert.equal(op,'beets_apply');assert.equal(p.token,'t');return {added:1};
  });
  root.byText('Auswahl').children[0].value='all';
  await root.byText('Arbeitsbibliothek laden').onclick();
  const select=root.byText('Zum Vergleich auswählen').children[0];select.checked=true;select.onchange();
  root.byText('Lidarr-Künstler-ID').children[0].value='4';
  root.byText('Lidarr-Album-ID').children[0].value='5';
  await root.byText('Auswahl vergleichen').onclick();
  await root.byText('Tag-Änderungen anzeigen').onclick();
  assert.match(root.output(),/old → Title/);
  await root.byText('Korrekturen vormerken').onclick();
  assert.deepEqual(calls,['status','beets_library','beets_compare','beets_plan','beets_apply']);
});

test('cross-seed reports selected profiles with explicit opt-in for disk metadata',async()=>{
  let physical=false;
  const {root,calls}=await mount((op,p)=>{
    assert.equal(op,'cross');
    assert.deepEqual(Array.from(p.profiles),['rTorrent','aMule']);
    assert.equal(p.physical,physical);
    return {hits:1,scanned:0,total:2,partial:true,rows:[{count:2,reason:'Gleicher Zielpfad',entries:[
      {profile:'rTorrent',name:'Single.mp3'}, {profile:'aMule',name:'Single.mp3'}]}]};
  });
  const pick=root.all().find(n=>n.textContent==='q'&&n.tagName==='label');
  pick.children[0].checked=false;
  await root.byText('Belegung vergleichen').onclick();
  assert.match(root.output(),/Gleicher Zielpfad/);
  assert.match(root.output(),/Prüfung unvollständig/);
  assert.match(root.output(),/aMule · Single.mp3/);
  root.byText('Auch Hardlinks im Eingang prüfen (bis zu 2.048 Dateisystemeinträge)').children[0].checked=true;
  physical=true;
  await root.byText('Belegung vergleichen').onclick();
  assert.deepEqual(calls,['status','cross','cross']);
  assert.ok(!root.all().some(n=>n.getAttribute?.('role')==='alert'||n.role==='alert'));
});

test('aMule reports partial category coverage and opens the selected file',async()=>{
  const {root,calls}=await mount((op,p)=>{
    assert.equal(op,'manifest');assert.equal(p.name,'aMule');
    if(!p.ticket)return {total:1,unresolved:3,rows:[{name:'single.mp3',ticket:'file'}]};
    assert.equal(p.ticket,'file');return {hits:0,count:1,rows:[]};
  });
  root.byText('Torrent-Profil').children[0].value='aMule';
  await root.byText('Dateien des Clients prüfen').onclick();
  assert.match(root.output(),/3 Einträge ohne gesicherte/);
  await root.byText('Dateimuster vergleichen').onclick();
  assert.match(root.output(),/0 Treffer bei 1/);
  assert.deepEqual(calls,['status','manifest','manifest']);
});

test('serial Arr inspection with one step per profile and category-bound results',async()=>{
  const {root,calls}=await mount((op,p)=>{
    if(op==='arr_sources') return {sources:[
      {id:'care/sonarr',title:'Sonarr',category:''},
      {id:'music/lidarr',title:'Lidarr',category:'music'}],revision:'rev',interval:600};
    if(op==='arr_start'){
      assert.equal(p.revision,'rev');
      assert.deepEqual(JSON.parse(JSON.stringify(p.selection)),[
        {id:'care/sonarr',category:'shows'},{id:'music/lidarr',category:'music'}]);
      return {done:false,token:'sweep',index:0,current:'Sonarr',total:2};
    }
    assert.equal(op,'arr_step');assert.equal(p.token,'sweep');
    if(p.index===0){
      assert.match(root.output(),/1 von 2 · Sonarr/);
      return {done:false,token:'sweep',index:1,current:'Lidarr',total:2};
    }
    assert.equal(p.index,1);assert.match(root.output(),/2 von 2 · Lidarr/);
    return {done:true,at:1,partial:true,total:2,results:[
      {title:'Sonarr',category:'shows',total:2,inspected:1,counts:{collision:1},rows:[
        {title:'Album',status:'downloading',progress:40,eta:120,speed:512,flags:['Stillstand'],strikes:2}]},
      {title:'Lidarr',category:'music',error:'Dienst nicht verfügbar'}]};
  });
  await root.byText('Arr-Profile laden').onclick();
  root.byText('Sonarr').children[0].checked=true;
  root.byText('Lidarr').children[0].checked=true;
  root.byText('Kategorie für Sonarr').children[0].value='shows';
  assert.equal(root.byText('Kategorie für Lidarr').children[0].readOnly,true);
  await root.byText('Gewählte Warteschlangen prüfen').onclick();
  assert.match(root.output(),/Mehrdeutige Einträge/);
  assert.match(root.output(),/Stillstand/);
  assert.match(root.output(),/40 %/);
  assert.match(root.output(),/512 KiB\/s/);
  assert.match(root.output(),/Teilprüfung/);
  assert.ok(!root.all().some(n=>n.role==='alert'));
  assert.deepEqual(calls,['status','arr_sources','arr_start','arr_step','arr_step']);
});

test('open diagnostics may be discarded without contacting any Arr instances',async()=>{
  let pending={index:1,total:2,token:'cancel'};
  const {root,calls}=await mount((op,p)=>{
    if(op==='arr_sources')return {sources:[{id:'care/sonarr',title:'Sonarr'}],pending,interval:600};
    assert.equal(op,'arr_cancel');assert.equal(p.token,'cancel');pending=null;return {};
  });
  await root.byText('Arr-Profile laden').onclick();
  await root.byText('Offenen Durchlauf verwerfen').onclick();
  assert.ok(root.byText('Gewählte Warteschlangen prüfen'));
  assert.deepEqual(calls,['status','arr_sources','arr_cancel','arr_sources']);
});

test('integrated Beets workbench reads profile, album details and searches without importing', async()=>{
  const {root,calls}=await mount(op=>{
    if(op==='plus_beets25_status')return {config:{profile:'Neu',database:'A.db',directory:'Musik',online:false,console:false},
      actions:{},sources:['MusicBrainz'],fields:[],yaml:'settings',reference:'2.0.0',folders:{},watch:{},receipts:[],queue:[],tagged:0};
    if(op==='plus_beets25_plugins')return {enabled:true,version:'2.15',installed:[{name:'fixture25',provider:'Example'}]};
    if(op==='plus_beets25_query')return {rows:[{id:7,artist:'The Birds',title:'Track',album:'Garden',bitrate:100000}],more:false};
    if(op==='plus_beets25_artist')return {artist:'The Birds',albums:1,tracks:1,length:123,rows:[{album:'Garden',count:1,length:123}]};
    assert.fail(op);
  });
  await root.byText('Bibliothek öffnen').onclick();
  await root.byText('Aktive Beets-Plugins prüfen').onclick();
  assert.ok(root.byText('fixture25 · Example'));
  await root.byText('Katalog durchsuchen').parentNode.byText('Suchen').onclick();
  await root.byText('Interpret öffnen').onclick();
  assert.ok(root.byText('1 Alben · 1 Titel · 2 Minuten'));
  assert.ok(!root.all().some(n=>n.role==='alert'));
  assert.deepEqual(calls,['status','plus_beets25_status','plus_beets25_plugins','plus_beets25_query','plus_beets25_artist']);
});


test('Beets folder selection, illustration links and YAML overrides require explicit actions',async()=>{
  const config={profile:'Test',database:'A.db',directory:'Musik',online:true,console:false,destinations:[],overlay:''};
  const page={config,revision:'safe',actions:{},sources:[],fields:[],yaml:'settings',reference:'2.0.0',folders:{
    Album:{rows:[{file:'Song.flac',editable:true,status:'inspected',id:'1'}],tagged:1,managed:1}},watch:{},receipts:[],queue:[],tagged:1};
  const {root,calls}=await mount((op,p)=>{
    if(op==='plus_beets25_status')return page;
    if(op==='plus_beets25_trash'){
      assert.deepEqual(Array.from(p.folders),['Album']);
      if(p.confirm)assert.equal(p.proof,'proof-25');
      return {proof:'proof-25',count:1,folders:['Album']};
    }
    if(op==='plus_beets25_measure'){assert.equal(p.confirm,true);return {size:42,tracks:1,files:1,skipped:0};}
    if(op==='plus_beets25_save'){
      assert.equal(p.revision,'safe');assert.equal(p.config.overlay,'ignore: [abc]');
      return page;
    }
    assert.fail(op);
  });
  await root.byText('Bibliothek öffnen').onclick();
  await root.byText('Dateigrößen exakt messen').onclick();
  assert.match(root.output(),/42 Bytes/);
  root.byText('Zusätzliche Beets-Einstellungen als YAML (ignore und match)').children[0].value='ignore: [abc]';
  await root.byText('Profil speichern').onclick();
  root.byText('Gesamten Eingang für Papierkorb markieren (ohne Unterordner)').children[0].checked=true;
  await root.byText('Markierte Eingangsordner entfernen').onclick();
  assert.ok(!root.all().some(n=>n.role==='alert'));
  assert.deepEqual(calls,['status','plus_beets25_status','plus_beets25_measure','plus_beets25_save','plus_beets25_trash','plus_beets25_trash','plus_beets25_status']);
});


test('scheduled dashboard and quality history are loaded only on demand',async()=>{
  const {root}=await mount((op,p)=>{
    assert.equal(op,'plus_dashboard26');
    assert.equal(p.hours,168);
    return {jobs:{byType:{QueueCleaner:{completed:2,failed:1},MalwareBlocker:{completed:4,failed:0}}},
      profiles:[],total:1,upgrades:[{title:'Episode 5',at:10,previous:4,score:20,gain:16,goal:20,dry:true}]};
  });
  await root.byText('Übersicht aktualisieren').onclick();
  const first=root.byText('Warteschlangenprüfung');
  assert.match(root.output(),/2 erfolgreich · 1 fehlgeschlagen/);
  assert.match(root.output(),/4 → 20 \(\+16\)/);
  await root.byText('Nach vorn · Dateifilter').onclick();
  assert.equal(first.parentNode.parentNode.children[0].children[0].textContent,'Dateifilter');
});


test('Beets search cancels the exact request and the fullscreen player can be left',async()=>{
  let end,token;
  const {root}=await mount((op,p)=>{
    if(op==='plus_beets25_status')return {config:{profile:'Neu',database:'A.db',directory:'Musik',online:false,console:false},
      actions:{},sources:[],fields:[],yaml:'settings',reference:'2.0.0',folders:{},watch:{},receipts:[],queue:[],tagged:0};
    if(op==='plus_beets25_query'){token=p.session;return new Promise(resolve=>{end=resolve;});}
    if(op==='plus_beets25_cancel'){assert.equal(token,p.session);end({rows:[{title:'Ignored',bitrate:24}]});return {};}
    assert.fail(op);
  });
  await root.byText('Bibliothek öffnen').onclick();
  const view=root.byText('Katalog durchsuchen').parentNode;
  const searching=view.byText('Suchen').onclick();assert.match(token,/^[a-f0-9]{32}$/);
  await view.byText('Suche abbrechen').onclick();await searching;
  assert.ok(!view.output().includes('Ignored'));
  const player=view.byText('Player vergrößern').parentNode;
  let entered=false;
  player.requestFullscreen=async()=>{entered=true;};
  await player.byText('Player vergrößern').onclick();
  assert.ok(entered);assert.equal(player.className,'beets-player');
  assert.ok(player.byText('Vollbild beenden'));
});
