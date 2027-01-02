'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }

(JSDOM?test:test.skip)('Dauerhaft entfernte Podcastfolge nur nach expliziter Entscheidung abschließen', async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/problems68.js'),'utf8'));
  const calls=[];
  const row={title:'PinePods',area:'library',rev:'old-rev',id:'opaque',state:'review',
    task:'podcasts.match',page71:'podcasts',canRetire71:true,risk:'read'};
  const data={config:{media:'review',catalog:'off',server:'observe',library:'observe',ai:'off',
        interval:30,limit:2,audio:'de',subtitles:'en'},open:1,total:1,revision:'r',
      entries:[row],server:{connected:true,jobs:[]}};
  await w.BAproblems68(root,async(action,p)=>{
    if(action==='problems68_status')return data;
    calls.push({action,p});
    row.state='resolved';
    row.receipt={source:'retired71',verified:false,message:'Dauerhafte Entfernung manuell bestätigt.'};
    return {ok:true};
  });
  const button=()=>[...root.querySelectorAll('button')].find(b=>b.textContent==='Entfernung bestätigen');
  w.confirm=()=>false;
  await button().onclick();
  assert.equal(calls.length,0);
  w.confirm=prompt=>prompt.includes('Hörstände und Sperren bleiben erhalten');
  await button().onclick();
  assert.equal(calls.length,1);
  assert.equal(calls[0].action,'problems68_retire71');
  assert.equal(calls[0].p.removed,true);
  assert.equal(calls[0].p.confirm,true);
  assert.equal(calls[0].p.rev,'old-rev');
  assert.equal(button(),undefined);
  assert.match(root.textContent,/Entfernung bestätigt/);
  assert.doesNotMatch(root.textContent,/Erfolg geprüft|Erfolg noch nicht bestätigt/);
});
