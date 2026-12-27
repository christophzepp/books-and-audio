'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const path=require('node:path');
const fs=require('node:fs');
const scope={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/media_context22.js'),'utf8'),scope);
const cases=scope.window.BAmediaCases;
const plain=v=>JSON.parse(JSON.stringify(v));

test('a selected book receives only similar edition titles, with positions from its own open review',()=>{
  const book={id:'ebook:11',type:'ebook',title:'Die Reise (EPUB)',status:'blocked',initial_review:true};
  const audio={id:'abs-7',type:'audiobook',title:'Die Reise [Ungekürzt]',has_readalong:true,
    status:'ok',position:{seconds:37},progress_status:'in_progress'};
  const other={id:'ebook:2',type:'ebook',title:'Die Reise II',progress_fraction:0.25};
  const input={status:{books:[book,audio,other]},bookStart:{book,review:{digest:'PRIVATE',states:[
    {source:'bo',status:'in_progress',unit:'percent',position:61.5,selectable:true},
    {source:'jf',status:'not_started',unit:'percent',position:0,selectable:false,reason:'PRIVATE'},
    {source:'PRIVATE',status:'PRIVATE',position:116,unit:'seconds'}
  ]}}};
  const [first,second]=cases('books',input);
  assert.equal(first.key,'ebook:11');
  assert.equal(first.task,'books.match');
  assert.deepEqual(plain(first.data.editions),[{type:'Hörbuch',title:audio.title}]);
  assert.equal(first.data.evidence.length,2);
  assert.match(first.data.evidence[0].status,/61,5 %|61\.5 %/);
  assert.match(first.data.evidence[1].status,/gesperrt/);
  assert.doesNotMatch(JSON.stringify(first.data),/PRIVATE|ebook:|abs-7|37|Reise II/);
  assert.match(second.data.status,/25\.0 %/);
  assert.equal(second.data.evidence,undefined);
  const [spoken]=cases('audiobooks',input);
  assert.equal(spoken.task,'audiobooks.match');
  assert.equal(spoken.data.seconds,37);
  assert.match(spoken.data.status,/Mitleseversion/);
  assert.equal(spoken.data.evidence,undefined);
  assert.equal(cases('books',{bookStart:input.bookStart})[0].data.evidence.length,2);
  assert.equal(cases('audiobooks',{bookStart:input.bookStart}).length,0);
});

test('per-episode advice keeps a missing observation distinct from a recorded zero',()=>{
  const id='_podcast:PRIVATE:id';
  const row={id,title:'Folge 367',show:'Serie',status:'blocked',position:0,pine_mode:'status_only',
    participants:['abs','jf','pinepods','gpodder','PRIVATE'],pine_reason_code:'duration_mismatch',
    pine_status_reason_code:'variant_initial_status_conflict',delivery_lookup:'PRIVATE',reason:'PRIVATE'};
  const review={id,states:{abs:'finished',jf:'finished',pinepods:'in_progress',gpodder:'not_started'},
    duration:151,pine_duration:162,needs_identity_review:true,missing:['gpodder'],digest:'PRIVATE'};
  const input={status:{podcasts:{episodes:[row,{id:'two',title:'Eine andere Folge'}]}},episodeReview:review};
  const [item,other]=cases('podcasts',input);
  assert.equal(item.task,'podcasts.match');
  assert.equal(item.key,id);
  assert.match(item.data.status,/nur Statusabgleich/);
  assert.match(item.data.code,/duration_mismatch.*variant_initial_status_conflict/);
  assert.equal(item.data.seconds,0);
  assert.equal(item.data.duration_delta,11);
  assert.equal(item.data.evidence.find(s=>s.service==='PinePods').duration,162);
  assert.match(item.data.evidence.find(s=>s.service==='gPodder').status,/kein gespeicherter/);
  assert.doesNotMatch(JSON.stringify(item.data),/PRIVATE|andere Folge/);
  assert.equal(other.data.evidence,undefined);
  assert.equal(cases('podcasts',{episodeReview:review})[0].key,id);
});

test('review suggestions use the actual unresolved rows, with separate namespaces and sanitized reasons',()=>{
  const book={id:'same',type:'audiobook',title:'Buch',reason:'Source identity changed /media/PRIVATE'};
  const episode={id:'same',title:'https://PRIVATE/episode',show:'user@PRIVATE',pine_status:'blocked',
    pine_reason_code:'PRIVATE',participants:['PRIVATE'],status:'PRIVATE',position:NaN};
  const result=cases('reviews',{status:{stale:true,books:[book,{id:5,title:'Gesunder Titel'}]},
    bookIssues:[book,{title:'/srv/PRIVATE'}],podcastIssues:[episode]});
  assert.deepEqual(plain(result.map(r=>r.key)),['book:same','book:1','podcast:same']);
  assert.ok(result.every(r=>r.task==='admin.review' && r.data.warnings));
  assert.match(result[0].data.reason,/Identität/);
  assert.doesNotMatch(JSON.stringify(result),/PRIVATE|Gesunder Titel/);
  assert.equal(result[2].data.seconds,undefined);
});

test('delivery separates poll, relay acknowledgement and the verified Floppy result',()=>{
  const open={episode_id:'1:2:3',title:'Folge',code:'target_unconfirmed',event_id:'PRIVATE',poll_count:2};
  const input={openDeliveryState:{rows:[open],guard:'PRIVATE'}};
  let items=cases('deliveries',input);
  assert.equal(items[0].task,'podcasts.delivery');
  assert.match(items[0].data.status,/mindestens zwei/);
  assert.equal(items[0].data.code,'target_unconfirmed');
  input.deliverySelection={id:open.episode_id,episode:open,data:{state:'ok',source:{completed:true,position:23,total:23},
    event:{stage:'acknowledged',cursor:'PRIVATE'},target:{state:'unverified',position:101,completed:false}}};
  items=cases('deliveries',input);
  assert.equal(items.length,1);
  const data=items[0].data;
  assert.equal(data.title,'Folge');
  assert.match(data.status,/Abruf bestätigt/);
  assert.equal(data.evidence[0].completed,true);
  assert.match(data.evidence[1].status,/unbestätigt/);
  assert.doesNotMatch(JSON.stringify(data),/PRIVATE|101|1:2:3/);
  input.deliverySelection.data.target={state:'verified',position:23,completed:true};
  const to=cases('deliveries',input)[0].data.evidence[1];
  assert.equal(to.seconds,23);
  assert.equal(to.completed,true);
});

test('a large list projects only the selected evidence, and bounds lookalike editions',()=>{
  let lookups=0;
  const episodes=Array.from({length:1000},(_,i)=>({id:i,title:'Folge '+i,get position(){lookups++;return {seconds:i};}}));
  const rows=cases('podcasts',{status:{podcasts:{episodes}}});
  assert.equal(rows.length,1000);
  assert.equal(lookups,0);
  assert.equal(rows[751].data.seconds,751);
  assert.equal(lookups,1);
  const books=Array.from({length:50},(_,i)=>({id:i,title:'Sammelband',type:'ebook'}));
  assert.equal(cases('books',{status:{books}})[0].data.editions.length,4);
  for(const page of ['podcasts','books','audiobooks','reviews','deliveries'])assert.equal(cases(page,{}).length,0);
});

test('file review exports only the categories of changed evidence for this exact title',()=>{
  const status={books:[{id:'one',type:'audiobook',title:'Erstes Hörbuch'},{id:'two',type:'audiobook',title:'Zweites Hörbuch'}]};
  const fileReview={abs_id:'one',review_id:'PRIVATE',digest:'PRIVATE',can_approve:false,
    differences:[{field:'overlay.sha256',before:'PRIVATE',after:'PRIVATE'},{field:'source.pin.overlay_path',after:'/mnt/PRIVATE'}],
    files:[{role:'source',path:'/mnt/PRIVATE',sha256:'PRIVATE'}],
    blockers:[{code:'pending_operation',operations:[{id:'PRIVATE'}],message:'PRIVATE'}]};
  const [selected,other]=cases('audiobooks',{status,fileReview});
  assert.match(selected.data.difference,/Original 1.*Mitleseversion 1/);
  assert.match(selected.data.issue,/Übertragung offen/);
  assert.match(selected.data.status,/Dateifreigabe gesperrt/);
  assert.equal(other.data.evidence,undefined);
  assert.doesNotMatch(JSON.stringify(selected.data),/PRIVATE|overlay_path|sha256|one|two/);
});
