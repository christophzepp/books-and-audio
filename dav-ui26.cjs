'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const test = require('node:test');
const { JSDOM } = require('jsdom');

function fixture(){
  const dom=new JSDOM('<div id="dav26"></div>',{runScripts:'outside-only'});
  const w=dom.window;
  const calls=[];
  const data={available:true,running:true,history:[],accounts:[],pairs:[]};
  w.api=async (url,body)=>{calls.push([url,body]);return data;};
  w.formatDate=n=>String(n);
  w.confirm=()=>true;
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/dav26.js'),'utf8'));
  const root=w.document.getElementById('dav26');
  const byText=text=>[...root.querySelectorAll('button')].find(x=>x.textContent===text);
  return {w,calls,data,root,byText};
}

test('Host gate and logout clear the panel and discard a stale response',async t=>{
  const {w,data,root}=fixture(); t.after(()=>w.close());
  data.available=false;
  await w.BAdav26.open();
  assert.match(root.textContent,/BA_DAV26/);
  assert.equal(root.querySelectorAll('input').length,0);
  let deliver;
  w.api=()=>new Promise(resolve=>{deliver=resolve;});
  const pending=w.BAdav26.open();
  w.BAdav26.reset();
  deliver({...data,available:true});
  await pending;
  assert.equal(root.textContent,'');
});

test('Credentials only enter the account request, never status or local storage',async t=>{
  const {w,calls,root,byText}=fixture(); t.after(()=>w.close());
  await w.BAdav26.open();
  const field=root.querySelector('input[type=password]');
  assert.equal(field.autocomplete,'new-password');
  field.value='fixture-password';
  byText('Konto speichern').click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls.map(x=>x[0]),['/api/dav26/status','/api/dav26/account']);
  assert.equal(calls[1][1].password,'fixture-password');
  assert.equal(root.querySelector('input[type=password]').value,'');
  assert.equal(root.textContent.includes('fixture-password'),false);
});

test('Preview is text-only, one approval, and no automatic write',async t=>{
  const {w,calls,data,root,byText}=fixture(); t.after(()=>w.close());
  data.last={action:'preview',pair:'one',at:10,expires:310,name:'Termin',ok:true,
    applied:0,planned:1,counts:{create_b:1},a:1,b:0,token:'proof',
    examples:[{action:'create_b',title:'<img src=x onerror=alert(1)>'}]};
  await w.BAdav26.open();
  assert.equal(root.querySelectorAll('img').length,0);
  assert.match(root.textContent,/img src/);
  const approve=byText('Abgleich freigeben');
  assert.equal(approve.disabled,true);
  assert.equal(calls.length,1);
  root.querySelector('input[type=checkbox]').click();
  assert.equal(approve.disabled,false);
  approve.click();
  await new Promise(resolve=>setImmediate(resolve));
  approve.click();
  assert.equal(calls.length,2);
  assert.equal(calls[1][0],'/api/dav26/apply');
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1][1])),{id:'one',token:'proof',confirm:true});
});

test('Two discovered accounts can be mapped without starting a schedule',async t=>{
  const {w,data,calls,byText}=fixture(); t.after(()=>w.close());
  data.accounts=['a','b'].map(id=>({id,name:id,kind:'caldav',connected:true,services:['calendar'],found:{calendar:{one:'Test'}}}));
  await w.BAdav26.open();
  byText('Paar speichern').click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls[1][0],'/api/dav26/pair');
  assert.equal(calls[1][1].a,'a');
  assert.equal(calls[1][1].b,'b');
  assert.equal(calls[1][1].direction,'a_to_b');
  assert.equal(calls[1][1].conflict,'ask');
  assert.equal(calls.length,2);
});
