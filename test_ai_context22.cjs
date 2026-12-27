'use strict';
const fs=require('node:fs');
const assert=require('node:assert/strict');
const test=require('node:test');
const vm=require('node:vm');

function fixture(){
  const nodes=new Map();
  function element(tag,cls='',text=''){
    return {tag,cls,textContent:text,children:[],value:'',open:false,
      append(child){this.children.push(child);child.parent=this;},
      setAttribute(k,v){this[k]=v;},replaceChildren(){this.children=[];},
      showModal(){this.open=true;},close(){this.open=false;this.onclose?.();},
      remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);},
      all(){return [this,...this.children.flatMap(n=>n.all())];}};
  }
  const $=id=>{if(!nodes.has(id))nodes.set(id,element('div'));return nodes.get(id);};
  const calls=[],body=element('body');
  const state={authenticated:true,status:{summary:{healthy:true},podcasts:{episodes:[
    {title:'Episode A',id:'secret-a',status:'waiting',pine_reason_code:'duration_mismatch'},
    {title:'Episode B',id:'secret-b',status:'ok',position:42}
  ]}}};
  const ctx=vm.createContext({window:{},document:{body},element,$,state,openDeliveryState:null,
    navigate(page){state.page=page;}});
  for(const name of ['media_context','admin_context','context']){
    vm.runInContext(fs.readFileSync(__dirname+'/admin_static/'+name+'22.js','utf8'),ctx);
  }
  const assist=ctx.window.BAassist;
  const response={enabled:true,routes:[{role:'primary',provider:'Profil',local:false,model:'Modell'}],
    data:{status:'bereit'},preview_id:'sig',system:'Anweisung'};
  const ask=async (action,payload)=>{
    calls.push({action,payload});
    if(action==='case.preview')return response;
    assert.equal(action,'case.advice');
    return {ok:true,reason:'<img onerror=alert()>',provider:'Profil',model:'Modell',second:{reason:'Zweite Meinung'}};
  };
  assist.page('podcasts',ask);
  const find=text=>body.all().find(n=>n.textContent===text);
  return {state,body,calls,assist,response,$,ask,find};
}

test('selected episode, explicit preview, external routing, double submit and safe text',async()=>{
  const h=fixture();
  h.assist.open('podcasts','secret-a');
  assert.equal(h.calls.length,0);
  await h.find('Datenvorschau').onclick();
  assert.equal(h.calls.length,1);
  assert.ok(h.find('Modell · Profil · Modell · extern'));
  assert.equal(h.calls[0].payload.data.code,'duration_mismatch');
  assert.doesNotMatch(JSON.stringify(h.calls),/secret-|Episode B/);
  const send=h.find('Analyse anfordern');
  await Promise.all([send.onclick(),send.onclick()]);
  assert.equal(h.calls.length,2);
  assert.equal(h.calls[1].payload.preview_id,'sig');
  assert.equal(h.calls[1].payload.task,'podcasts.match');
  assert.ok(h.find('<img onerror=alert()>'));
  assert.equal(h.body.all().filter(n=>n.tag==='img').length,0);
  assert.ok(h.find('Zweitmeinung · Zweite Meinung'));
});

test('selection, input or changed status invalidate a previously visible send action',async()=>{
  const h=fixture();
  h.$('case-button').onclick();
  const select=h.body.all().find(n=>n.tag==='select');
  await h.find('Datenvorschau').onclick();
  const old=h.find('Analyse anfordern');
  select.value='1';select.onchange();
  await old.onclick();
  await h.find('Datenvorschau').onclick();
  const input=h.body.all().find(n=>n.tag==='textarea'), send=h.find('Analyse anfordern');
  input.value='Wieso?';input.oninput();
  await send.onclick();
  await h.find('Datenvorschau').onclick();
  assert.equal(h.calls[2].payload.data.question,'Wieso?');
  assert.equal(h.calls[2].payload.data.seconds,42);
  h.state.status.podcasts.episodes[1].position++;
  await h.find('Analyse anfordern').onclick();
  assert.ok(h.body.all().some(n=>/Auswahl hat sich geändert/.test(n.textContent)));
  assert.deepEqual(h.calls.map(x=>x.action),Array(3).fill('case.preview'));
});

test('an unconfigured task links to its settings and never offers to transmit',async()=>{
  const h=fixture();
  h.response.routes=[];
  h.assist.open('overview');
  await h.find('Datenvorschau').onclick();
  assert.ok(!h.find('Analyse anfordern'));
  h.find('Aufgabe und Anbieter öffnen').onclick();
  assert.equal(h.state.page,'ai22');
  assert.equal(h.assist.page('ai22',h.ask),'admin.overview');
  assert.equal(h.$('case-button').hidden,true);
  assert.equal(h.body.children.length,0);
});

test('logout while loading preview clears case data and drops late replies',async()=>{
  const h=fixture();
  let resolve;
  h.assist.page('podcasts',()=>new Promise(r=>{resolve=r;}));
  h.assist.open('podcasts','secret-a');
  const pending=h.find('Datenvorschau').onclick();
  h.state.authenticated=false;
  h.assist.reset();
  resolve(h.response);
  await pending;
  assert.equal(h.body.children.length,0);
});

test('an absent entry never silently selects the first available episode',()=>{
  const h=fixture();
  h.assist.open('podcasts','removed');
  assert.ok(!h.find('Datenvorschau'));
  assert.ok(h.body.all().some(n=>/nicht mehr vor/.test(n.textContent)));
});
