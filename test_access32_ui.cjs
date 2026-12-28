const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
function fixture(){
  const buttons={},calls=[],fields={},window={};
  const document={getElementById:()=>null};
  const ctx=vm.createContext({window,document,api:async(route,data)=>calls.push({route,data}),
    location:{origin:'http://127.0.0.1:8790',reload(){}}});
  for(const name of ['mcp31','account25']){
    vm.runInContext(fs.readFileSync(path.join(__dirname,'admin_static',name+'.js'),'utf8'),ctx);
  }
  const add=(_,kind,label)=>{const node={replaceChildren(){}};if(kind==='button')buttons[label]=node;return node;};
  const input=(_,label,type,value)=>fields[label]={value,checked:false};
  const args={el:add,add,input,button:(_,name,cb)=>buttons[name]=cb, note:()=>{},
    field:(_,label,value,type)=>fields[label]={value,checked:type==='checkbox'&&value},
    request:async(op,args)=>{
       calls.push({op,args});
       return {sources:[],catalog:['lidarr','radarr'],candidates:[],revision:2,enabled:false,interval:90};
    },form:{},profile:()=>assert.fail('kein automatisches Speichern eines Profils')};
  return {window,buttons,args,calls,fields};
}
test('Nur explizit gewählte Docker-Namen senden',async()=>{
  const {window,buttons,args,calls,fields}=fixture();
  window.BAmcp31.inventory(args);
  await buttons['Freigabe und Ergebnisse laden']();
  assert.equal(fields['lidarr'].checked,false);
  fields['Docker-DNS für ausgewählte Dienste abfragen'].checked=true;
  fields['Diensteliste regelmäßig aktualisieren'].checked=true;
  fields['Freigegebenes privates Netz (CIDR)'].value='172.18.0.0/16';
  fields['lidarr'].checked=true;
  fields['Die ausgewählten Namen dürfen über Docker-DNS aufgelöst werden'].checked=true;
  fields['Verzeichnisse und Netzbereich geprüft'].checked=true;
  await buttons['Regel speichern']();
  assert.equal(calls[1].op,'directory31');
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1].args)),{
      inventoryRevision:2,enabled:true,confirmed:true,sources:['docker_dns'],dnsConsent:true,
      aliases:['lidarr'],network:'172.18.0.0/16',interval:90
  });
});
test('Loopback-Option setzt serverseitig bestätigte lokale Bindung voraus',async()=>{
  for(const local of [false,true]){
    const {window,buttons,args,calls,fields}=fixture();
    window.BAAccount25({...args,base:{isolated32:local,identity:{
      allow:[],local:[],minutes:10,oidc:{},proxies:[],linked:false
    }},dialog:{},password:{value:'fixture'},code:{value:''}});
    const option=fields['Ausschließlich lokaler Zugang ohne Anmeldepasswort'];
    assert.equal(option.disabled,!local);
    assert.equal(option.checked,false);
    if(local){
       option.checked=true;
       fields['Ich habe die Anmeldewege und erlaubten Netze geprüft'].checked=true;
       await buttons['Speichern und alle Sitzungen beenden'].onclick();
       assert.equal(calls[0].route,'/api/account');
       assert.equal(calls[0].data.loopback32,true);
       assert.equal(calls[0].data.confirm,true);
       assert.equal(calls[0].data.action,'identity25');
       assert.equal(calls[0].data.isolated32,undefined);
    }
  }
});
