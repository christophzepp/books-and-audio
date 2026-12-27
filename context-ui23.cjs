'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {JSDOM}=require('jsdom');
const html=fs.readFileSync('admin_static/index.html','utf-8');
const dom=new JSDOM(html,{url:'http://localhost:8790/#overview',runScripts:'outside-only'});
const {window:w}=dom;
const doc=w.document;
w.scrollTo=()=>{};
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
w.setTimeout=f=>setTimeout(f,0);
w.setInterval=()=>{};
const jobs={},seen=[];
const sampleData={
  '/api/session':{initialized:true,authenticated:true},
  '/api/status':{published_at:1690000000,summary:{mapped:1,healthy:false,blocked:1,waiting:0},admin:{},paused:false,
      books:[{title:'Test',type:'ebook',status:'blocked',id:'book:10',initial_review:true,reason:'Fehler'},{title:'Test (Hörbuch)',type:'audiobook',id:'book:20',status:'ok'}],
      podcasts:{enabled:true,episodes:[{id:'_podcast:123',title:'Folge',status:'blocked',pine_status:'blocked',pine_mode:'status_only',pine_reason_code:'duration_mismatch'}]},
      schedule:{revision:1,values:{interval_seconds:60,podcast_start_hour:22,podcast_end_hour:2}}},
  '/api/connections':{profiles:[],mapping_provider:'bookorbit',podcasts:{enabled:true}},
  '/api/modules':{events:[],notices:[],errors:[],timeline:{}},
  '/api/events':{events:[{kind:'blocked',detail:{reason:'mount'}}]},
  '/api/folders':{access_roots:[],rows:[],kinds:[]},
  '/api/media-activity/1':{totals:{checks:5,api:29},first_cycle:600,last_cycle:660,watcher:[],kernel_watcher:[],details:[]},
  '/api/podcast-delivery/open?offset=0':{state:'ok',rows:[{episode_id:'other-id',title:'Folge',code:'target_unconfirmed',poll_count:2}],total:1},
  '/api/podcast-delivery?episode_id=_podcast%3A123':{state:'ok',source:{completed:true},event:{stage:'acknowledged'},target:{state:'verified',completed:true}}
};
w.fetch=async (url,options)=>{
  let data=sampleData[url];
  if(url==='/api/modules'&&options.body){
    const {action,payload,id}=JSON.parse(options.body);
    if(action==='list')jobs[id]={requests:[]};
    else if(action==='case.preview'){
      seen.push(payload);
      jobs[id]={routes:[{provider:'Test',role:'primary',model:'test',local:true}],enabled:true,system:'System',preview_id:'sig',data:payload.data};
    }else if(action==='case.advice'){
      assert.equal(payload.preview_id,'sig');
      jobs[id]={reason:'Ergebnis zum Fall',ok:true,model:'test',provider:'Test'};
    }else throw Error('unexpected command '+action);
    data={id};
  }else if(url.startsWith('/api/modules/'))data={state:'done',result:jobs[url.split('/').pop()]};
  if(!data)throw Error('unexpected API '+url);
  return {ok:true,status:200,json:async()=>data};
};
for(const script of doc.querySelectorAll('script[src]')){
 const f='admin_static'+script.getAttribute('src');
 new vm.Script(fs.readFileSync(f,'utf8'),{filename:f}).runInContext(dom.getInternalVMContext());
}
const id=name=>doc.getElementById(name),wait=()=>new Promise(r=>setTimeout(r,15));
const btn=(value,where=doc)=>[...where.querySelectorAll('button')].find(b=>b.textContent===value);
async function request(){
  const box=doc.querySelector('dialog.case-dialog');
  assert.ok(box);
  const target=btn('Datenvorschau',box);
  assert.ok(target,box.textContent);
  target.click();
  await wait();
  assert.ok(btn('Analyse anfordern',box),box.textContent);
  btn('Analyse anfordern',box).click();
  await wait();
  assert.ok(box.textContent.includes('Ergebnis zum Fall'),box.textContent);
  btn('×',box).click();
  await wait();
}
(async()=>{
  await wait();
  for(const name of ['overview','books','audiobooks','podcasts','deliveries','reviews','connections','folders','schedule','activity','events']){
    doc.querySelector('[data-page="'+name+'"]').click();
    await wait();
    assert.equal(id('case-button').hidden,false,name);
    assert.ok(id('global-message').hidden,id('global-message').textContent);
    id('case-button').click();
    await request();
    console.log(name,seen.at(-1).task);
  }
  assert.equal(new Set(seen.map(r=>r.task)).size,11);
  doc.querySelector('[data-page="podcasts"]').click();
  const episode=id('podcast-rows');
  btn('KI-Analyse',episode).click();await request();
  btn('Floppy-Zustellung',episode).click();await wait();
  btn('Zustellung mit KI erklären',id('delivery-dialog')).click();await request();
  assert.equal(seen.at(-1).data.evidence[1].completed,true);
  const sample=JSON.stringify(seen);
  assert.doesNotMatch(sample,/other-id|_podcast:123|book:10|book:20/);
  assert.equal(seen.length,13);
  console.log('Full UI simulation passed. Previews and results',seen.length);
})().finally(()=>w.close()).catch(e=>{console.error(e);process.exitCode=1;});
