const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('Inline album rule, live preview, persistence and legacy item preset',async()=>{
  let timer;
  const calls=[], controls=new Map(), descriptions=[];
  const helpers={
    panel:()=>({open:true}),
    div:()=>({setAttribute(){},replaceChildren(){}}),
    button:(_,name,press)=>controls.set(name,press),
    field:(_,name,value='')=>{
      const control={value};controls.set(name,control);return control;
    },
    choose:(_,name,options)=>helpers.field(_,name,Object.keys(options)[0]),
    info:(_,message)=>descriptions.push(message),el:()=>{},
  };
  const presets={Legacy:[{field:'title',when:'',value:'title.strip()'}]};
  const api=async(op,p)=>{
    calls.push([op,p]);
    if(op==='preview32')return {changed:1,rows:[{name:'a',diff:{albumartist:['X','X, Y']}}]};
    if(op==='save32')presets[p.name]=p.rules;
    return {revision:'r',fields:['artists'],targets:['albumartist','title'],presets,
      methods:['strip'],functions:['sorted'],multi:['artists']};
  };
  const context={window:{},setTimeout:f=>{timer=f;},clearTimeout:()=>{timer=null;},confirm:()=>true};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/beets31.js'),'utf8'),context);
  const component=context.window.BAbeets32Inline({},api,()=>['a'],()=>({}),()=>({}),helpers);
  await controls.get('Vorlagen und Felder öffnen')();
  controls.get('Albumregel für beteiligte Interpreten')();
  await timer();
  const rule=calls[1][1].actions.rules32[0];
  assert.equal(rule.scope,'album');
  assert.match(rule.value,/for name in i.artists/);
  assert.equal(rule.field,'albumartist');
  assert.ok(descriptions.includes('albumartist · X → X, Y'));
  controls.get('Name für diese Vorlage').value='Collab';
  await controls.get('Vorlage speichern')();
  assert.equal(presets.Collab[0].scope,'album');
  const scope=controls.get('Geltungsbereich 1');
  scope.value='item';scope.onchange();
  await timer();
  assert.equal(calls.at(-1)[1].actions.rules32[0].scope,'item');
  controls.get('Profilvorlage').value='Legacy';
  controls.get('Vorlage laden')();
  assert.equal(component.actions().rules32[0].scope,'item');
  assert.equal(component.actions().rules32[0].field,'title');
});

