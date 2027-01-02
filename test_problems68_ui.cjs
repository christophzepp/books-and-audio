const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }

(JSDOM?test:test.skip)('Reparaturen laden ohne Aktion, prüfen Freigabe und binden Version und Hostbeleg',async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window,root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/problems68.js'),'utf8'));
  const calls=[];
  const data={config:{media:'review',catalog:'off',server:'observe',ai:'review',master:'arr',master_episode:'inherit',master_movie:'jellyfin',interval:30,
    limit:2,audio:'de',subtitles:'en',allow_replace:true,allow_bazarr:false,allow_refresh:false,allow_remux:false},
    open:2,total:2,revision:'r',entries:['uncertain','held'].map(state=>({state,title:'<img>',area:'media',
      allowed:true,rev:'v',id:state,reason:'Fehler',proposal:'Ersetzen',risk:'replace',evidence:'{"ok":1}'})),
    server:{connected:true,jobs:[{id:'one',hash:'proof',label:'Test'}]}};
  await w.BAproblems68(root,async(action,p)=>{
    calls.push({action,p});
    return action==='problems68_status'?data:{ok:true};
  });
  const button=text=>[...root.querySelectorAll('button')].find(b=>b.textContent===text);
  assert.equal(calls.length,1);
  assert.equal(root.querySelector('img'),null);
  assert.equal(button('Serverauftrag starten').disabled,true);
  assert.equal(button('Zurückstellen'),undefined);
  assert.equal(button('Maßnahme freigeben').disabled,true);
  const c=root.querySelector('article input');
  c.checked=true;c.onchange();
  w.confirm=()=>false;
  await button('Maßnahme freigeben').onclick();
  assert.equal(calls.length,1);
  w.confirm=()=>true;
  data.config.server='review';
  await button('Maßnahme freigeben').onclick();
  assert.equal(calls[1].action,'problems68_approve');
  assert.equal(calls[1].p.checked,true);
  assert.equal(calls[1].p.rev,'v');
  assert.equal(button('Serverauftrag starten').disabled,false);
  await button('Serverauftrag starten').onclick();
  assert.equal(calls.at(-2).p.hash,'proof');
  assert.equal(calls.at(-2).p.revision,'r');
  const input=root.querySelector('input[type=number]');
  const catalogs=[...root.querySelectorAll('select')].filter(s=>s.querySelector('option[value=inherit]'));
  assert.deepEqual(catalogs.map(s=>s.value),['inherit','jellyfin']);
  catalogs[0].value='nfo';
  input.value=90;
  input.dispatchEvent(new w.Event('input',{bubbles:true}));
  await root.querySelector('form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-2).p.settings.interval,90);
  assert.equal(calls.at(-2).p.settings.master_episode,'nfo');
  assert.equal(calls.at(-2).p.settings.master_movie,'jellyfin');
  assert.equal(calls.at(-2).p.confirm,true);
  await button('Behoben').onclick();
  assert.equal(calls.at(-1).p.filter,'resolved');
});
