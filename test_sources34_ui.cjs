const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }
const browser=JSDOM?test:test.skip;
browser('Quellen und Zugänge teilen den Musikbereich. Speichern verwendet die geladene Fassung.',async t=>{
  const dom=new JSDOM('<main/>',{runScripts:'outside-only',url:'https://library.invalid/'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  const press=async text=>{
    const button=[...root.querySelectorAll('button')].find(el=>el.textContent===text);
    assert.ok(button,text);await button.onclick();
  };
  w.confirm=()=>true;
  for(const name of ['music_discovery','providers31','music22']){
    w.eval(fs.readFileSync('admin_static/'+name+'.js','utf8'));
  }
  const ops=[];
  function sources(revision){
    return {sources:{lastfm:{title:'Last.fm'},streamrip:{title:'Kataloge',profile_revision:revision,
      fixed:true,configured:true,scope:'',url:'',modes:{},options:{linked:revision==='first'?[]:['tidal']}}}};
  }
  let loads=0, finish;
  await w.BAmusic22(root,async (op,p)=>{
    ops.push(op);
    if(op==='status')return {config:{enabled:true,formats:['mp3','flac']},page:1,history:[],total:0,jobs:[]};
    if(op==='discovery_provider31_state')return {revision:'demo',configured:true,linked:[]};
    if(op==='discovery_list')return sources(++loads===1?'first':'second');
    if(op==='discovery_care_list')return {services:{sonarr:'Sonarr'},profiles:{sonarr:{revision:'1',days:7}},
      scopes:{},actions:{sonarr:{status:'Status',packages:'Pakete'}}};
    if(op==='discovery_save'){
      assert.equal(p.profile_revision,'second');
      assert.equal(p.source,'streamrip');
      return new Promise(resolve=>{finish=resolve;});
    }
    if(op==='discovery_lists_list')return {rows:[],lists:[],sources:[]};
    throw Error('Unerwartete Aktion '+op);
  });
  const accounts=[...root.querySelectorAll('summary')].find(el=>el.textContent==='Katalogzugänge und eigene Aufnahmen').parentElement;
  accounts.open=true;await accounts.ontoggle();
  await press('Quellen einrichten und Kataloge durchsuchen');
  const select=root.querySelector('[data-catalogue-source]');
  assert.equal(w.document.activeElement,select);
  assert.equal(select.closest('details').open,true);
  assert.ok(select,root.querySelector('[role=alert]')?.textContent);
  select.value='streamrip';select.onchange();
  await press('Katalogzugänge öffnen');
  assert.equal(ops.filter(op=>op==='discovery_provider31_state').length,1);
  await press('Gespeicherten Stand neu laden');
  assert.match(root.textContent,/Aktive Zugänge · tidal/);
  const saving=press('Quelle speichern');
  assert.equal(select.disabled,true);
  finish(sources('saved'));await saving;
  assert.equal(select.disabled,false);
  assert.match(root.textContent,/Quelle gespeichert/);
  assert.equal(ops.filter(op=>op==='discovery_save').length,1);
  assert.ok(!root.querySelector('[role=alert]'),root.querySelector('[role=alert]')?.textContent);
});
