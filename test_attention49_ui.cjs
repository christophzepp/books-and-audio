'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const test=require('node:test');
const {JSDOM}=require('jsdom');
const fixture=async name=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'http://localhost/'});
  const w=dom.window;
  w.eval(fs.readFileSync(__dirname+'/admin_static/'+name+'.js','utf8'));
  const root=w.document.querySelector('main');
  const get=label=>Array.from(root.querySelectorAll('button')).find(b=>b.textContent.includes(label));
  return {root,w,get};
};

test('Handlungsbedarf zeigt geschützte Vorschauen. Bestätigungen sind an die Auswahl gebunden.',async t=>{
  const {root,w,get}=await fixture('attention49');
  t.after(()=>w.close());
  const calls=[];
  let confirmed=false;
  w.confirm=()=>confirmed;
  const row={title:'<img src=x>',reason:'Sicher',group:'decision',page:'music22',job:'one',tracks:2,
    approval:{id:'one',revision:'R',proof:'P'}};
  await w.BAattention49(root,async (action,p)=>{
    calls.push([action,p]);
    if(action==='attention49_approve')return {queued:p.choices.length};
    return {items:[row],counts:{decision:1},total:1,offset:0,at:1,window:false,check:{ok:true,at:1,version:'50'},
      hours:24,stalled:0};
  });
  assert.equal(root.querySelectorAll('img').length,0);
  assert.match(root.textContent,/<img src=x>/);
  assert.equal(get('Lücken freigeben').disabled,true);
  root.querySelector('input[type=checkbox]').click();
  await get('Lücken freigeben').onclick();
  assert.equal(calls.length,1);
  confirmed=true;
  await get('Lücken freigeben').onclick();
  assert.equal(calls[1][0],'attention49_approve');
  assert.equal(calls[1][1].choices[0].proof,'P');
  assert.equal(get('Lücken freigeben').disabled,true);
  await get('Kritisch').onclick();
  assert.equal(calls.at(-1)[1].group,'critical');
  assert.ok(root.querySelector('a[href="#music22"]'));
});

test('Ein Import mit offenem Indexbefund hat beide Verweise auf einer Karte',async t=>{
  const {root,w}=await fixture('attention49');
  t.after(()=>w.close());
  const item={title:'Musiktitel',state:'verified',job:'one',page:'music22',group:'decision',
    reason:'Bestätigt',diagnostics72:[{title:'Medienindex',reason:'<img> fehlt',case70:'case'}]};
  await w.BAattention49(root,async()=>({items:[item],counts:{decision:1},total:1,offset:0,window:false,
    check:{ok:true,at:1,version:'50'},hours:24,stalled:0}));
  assert.equal(root.querySelectorAll('article.case49').length,1);
  assert.equal(root.querySelectorAll('img').length,0);
  assert.match(root.textContent,/Medienindex/);
  root.querySelector('a[href="#problems68"]').onclick();
  root.querySelector('a[href="#music22"]').onclick();
  assert.equal(w.BAcase70,'case');
  assert.equal(w.BAfocusMusic70,'one');
});

test('Handlungsbedarf zeigt den Sperrgrund für die Musik separat als Text',async t=>{
  const {root,w}=await fixture('attention49');
  t.after(()=>w.close());
  const music_window_note='Letzten Lauf prüfen · Stack-Sicherung, SnapRAID <img src=x>';
  await w.BAattention49(root,async()=>({items:[],counts:{},total:0,offset:0,at:1,window:false,
    music_window_note,check:{ok:true,at:1,version:'50'},hours:24,stalled:0}));
  assert.ok(root.textContent.includes(music_window_note));
  assert.equal(root.querySelectorAll('img').length,0);
});

test('Verbrauch trennt Modellpreis, Anfragegrenze und Anbieterbeleg',async t=>{
  const {root,w,get}=await fixture('ai22');
  t.after(()=>w.close());
  const calls=[];
  const state={mcp:{requests:[]},tasks:{},profiles:{},areas:{},totals:[],pending:0,errors:{},
    presets:{Ollama:['ollama','http://ollama',true]},defaults:{},
    attempts:[{id:1,at:1,task:'music.match',model:'test',route:'primary',cost:0.14,tokens:120,status:'ok'}],
    budget46:{rates:[],day:1,month:12,spentDay:.14,spentMonth:.14,receipts:[{id:1,basis:'provider'}],revision:2}};
  await w.BAai22(root,async(a,p)=>{calls.push([a,p]);return state;});
  await get('Verbrauch und Fehler').onclick();
  assert.match(root.textContent,/Monatslimit/);
  assert.equal(root.querySelector('tbody:last-child')!==null,true);
  assert.ok([...root.querySelectorAll('td')].some(c=>c.textContent==='Anbieter'));
  root.querySelector('input[type=number]').value=2;
  await get('Budgets speichern').onclick();
  assert.equal(calls[1][0],'budget46');
  assert.equal(calls[1][1].day,2);
  assert.equal(calls[1][1].revision,2);
});

test('Anmeldung und Seitenwechsel verwenden die ausgelieferte Sitzung und den richtigen Worker',async t=>{
  const vm=require('node:vm');
  const folder=__dirname+'/admin_static/';
  const dom=new JSDOM(fs.readFileSync(folder+'index.html','utf8'),{url:'https://library.invalid/#attention49',runScripts:'outside-only'});
  const w=dom.window,d=w.document;
  t.after(()=>w.close());
  w.scrollTo=()=>{};
  const jobs=new Map(),posts=[],errors=[];
  d.cookie='sync_admin_csrf=fixture; path=/';
  w.addEventListener('error',e=>{errors.push(e.message);e.preventDefault();});
  const data={
    '/api/session':{authenticated:true,initialized:true},
    '/api/status':{},'/api/connections':{revision:1,profiles:[],schemas:{}},
    '/api/folders':{revision:1,rows:[],access_roots:[]},'/api/events':[]
  };
  const ok=value=>({status:200,ok:true,json:async()=>JSON.parse(JSON.stringify(value))});
  w.fetch=async(url,o={})=>{
    if(Object.hasOwn(data,url)&&!o.method)return ok(data[url]);
    if(url==='/api/modules'&&o.method==='POST'){
      const cmd=JSON.parse(o.body);
      posts.push(cmd);
      if(cmd.module==='music22'&&o.headers['X-CSRF-Token']==='fixture'&&cmd.action==='attention49_list'){
        jobs.set(cmd.id,{items:[],total:0,offset:0,at:1,counts:{},hours:24,stalled:0});
        return ok({id:cmd.id});
      }
    }
    const job=String(url).split('/').pop();
    if(jobs.has(job))return ok({state:'done',result:jobs.get(job)});
    errors.push(String(url));return {status:400,ok:false,json:async()=>({error:'Test'})};
  };
  const later=w.setTimeout.bind(w);
  w.setTimeout=(fn,ms,...a)=>later(fn,ms===250?0:ms,...a);
  for(const node of d.querySelectorAll('script[src]')){
    const name=node.getAttribute('src').slice(1);
    vm.runInContext(fs.readFileSync(folder+name,'utf8'),dom.getInternalVMContext(),{filename:name});
  }
  for(let i=0;i<60&&!d.querySelector('#page-attention49 .metric49')&&!errors.length;i++)
    await new Promise(r=>setTimeout(r,10));
  assert.deepEqual(errors,[]);
  assert.equal(d.getElementById('page-title').textContent,'Handlungsbedarf');
  assert.equal(d.getElementById('page-attention49').hidden,false);
  assert.equal(d.querySelectorAll('#page-attention49 .metric49').length,6);
  assert.deepEqual(posts.map(p=>p.action),['attention49_list']);
  w.BAreset();
  assert.equal(d.getElementById('page-attention49').textContent,'');
});
