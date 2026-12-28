const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
function fixture(){
  const buttons={},calls=[],fields={},window={};
  const document={getElementById:()=>({addEventListener:(k,cb)=>buttons[k]=cb})};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/mcp31.js'),'utf8'),{window,document});
  const args={el:()=>({}), button:(box,label,cb)=>buttons[label]=cb, note:()=>{},
    choice:(box,name,options,value)=>({value}),field:(box,label,value)=>fields[label]={value},
    request:async(op,args)=>calls.push([op,args]),data:{name:'trigger_scan',revision:2,args:{service:'lidarr'}},
    result:{ticket:'abc'},target:'lidarr',verify:{value:'lidarr'},agree:{checked:false},current:()=>true,
    reload:async()=>{},mcp:{external:true,deletions:[],accounts:[{name:'bot',actions:['trigger_scan'],expires:Date.now()/1000+120}]}};
  return {ui:window.BAmcp31,buttons,args,calls,fields};
}
test('Ziel und aktive Freigabe müssen aktuell sein',async()=>{
  const {ui,args,calls,buttons}=fixture();
  ui.grant(args);
  const grant=buttons['Genau diese Aktion freigeben'];
  await assert.rejects(grant);
  args.agree.checked=true;args.verify.value='other';
  await assert.rejects(grant);
  args.verify.value='lidarr';
  await grant();
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],'authorize31');
  assert.equal(calls[0][1].uses,1);
  assert.equal(calls[0][1].account,'bot');
  assert.equal(calls[0][1].ticket,'abc');
});
test('Keine ungültigen Rechte anzeigen und keine Wiederanmeldung beim Abmelden',()=>{
  const {ui,args,buttons}=fixture();
  args.mcp.external=false;
  ui.grant(args);
  assert.equal(buttons['Genau diese Aktion freigeben'],undefined);
  buttons.click();
  ui.auto(()=>assert.fail('automatic re-login'));
});
test('Nur ein automatischer Anmeldeversuch',()=>{
  const {ui}=fixture();let calls=0;
  const start=async(action,data)=>{assert.equal(action,'start');assert.equal(data.kind,'automatic31');calls++;};
  ui.auto(start);ui.auto(start);
  assert.equal(calls,1);
});
