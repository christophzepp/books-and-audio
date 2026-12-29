const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
let JSDOM;
try { ({JSDOM}=require('jsdom')); } catch(e) { if(e.code!=='MODULE_NOT_FOUND')throw e; }

(JSDOM?test:test.skip)('Bibliothek lädt erst auf Anforderung, zeigt geprüfte Befunde und trennt Freigabe und Vorschau',async t=>{
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, root=w.document.querySelector('main');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/library47.js'),'utf8'));
  const calls=[];
  const script='<img src=x onerror=alert()>';
  const call=async(action,p)=>{
    calls.push(action);
    if(action==='library47_status')return {summary:{pending:1,state:'finished'},music_active:true,
      revision:'r',options:{enabled:true,roots:['music-library'],lidarr:true,edit:true},counts:{tags:1},run:{},backups:[]};
    if(action==='library47_findings')return {rows:[{code:'tags',title:script,id:'a',details:{mid:42,proposed:{title:'Bestätigung'}}}]};
    if(action==='library47_detail')return {present:true,source:'music-library',metadata:{title:script,extension:'.flac'},
        kind:'music',confirmed:true,mapping:{file:5},checks:{result:'valid'}};
    if(action==='library47_preview'){
      assert.equal(p.profile,'r');assert.equal(p.tags.title,'Bestätigung');
      return {revision:'checked'};
    }
    if(action==='library47_apply'){
      assert.equal(p.revision,'checked');assert.equal(p.confirm,true);return {backup:'original'};
    }
    throw new Error('Unexpected action '+action);
  };
  w.BAlibrary47(root,call);
  assert.deepEqual(calls,[]);
  const section=root.querySelector('details');
  section.open=true;
  await section.ontoggle();
  const click=async text=>{
    const button=[...root.querySelectorAll('button')].find(x=>x.textContent===text);
    assert.ok(button,text);await button.onclick();
  };
  await click('Befunde anzeigen');
  assert.ok(root.textContent.includes(script));
  assert.equal(root.querySelector('img'),null);
  await click('Nachweis #42');
  await click('Vorschau prüfen');
  w.confirm=()=>false;
  await click('Änderungen nach Sicherung übernehmen');
  assert.deepEqual(calls,['library47_status','library47_findings','library47_detail','library47_preview']);
  w.confirm=()=>true;
  await click('Änderungen nach Sicherung übernehmen');
  assert.ok(root.textContent.includes('Sicherung original'));
  assert.equal(calls.at(-1),'library47_apply');
});
