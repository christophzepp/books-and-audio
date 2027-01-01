'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';}
  append(child){child.parent=this;this.children.push(child);}
  replaceChildren(){this.children=[];}
  setAttribute(name,value){this[name]=value;}
  reportValidity(){this.invalid=true;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
  change(value){
    assert.ok(!this.disabled);
    this.value=value;
    for(let n=this;n;n=n.parent)n.onchange?.();
  }
}
const root=new Element('div');
let accepted=false;
const context={window:{confirm:()=>accepted},document:{createElement:t=>new Element(t)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/series22.js'),'utf8'),context);
const find=(tag,title,area=root)=>area.nodes().find(n=>n.tag===tag&&n.textContent===title);
const button=title=>find('button',title);
const input=(title,area)=>find('label',title,area)?.children[0];
const row=title=>find('strong',title).parent;
const page={config:{rules:[],sources:{}},summary:{},libraries:[],counts:{},progress:{},history:[],entries:[],total:0};
const service=(id,label,writable,repair=false)=>({id,label,writable,repair,ready:false,pending:false,
  count:null,baseline:null,added:0,missing:0,blocked:0,removed:0,samples:[]});
const source=service('audiobookshelf','Audiobookshelf',false);
const dest=service('chaptarr','Chaptarr',true,true);
const extra=service('listenarr','Listenarr',true);
const catalog={revision:1,services:[source,dest,extra],events:[],config:{leader:'',targets:[],guards:{},interval:60,batch:25}};
const calls=[];
async function call(action,payload){
  calls.push({action,payload:structuredClone(payload)});
  if(action==='status')return {...page,catalog:structuredClone(catalog)};
  assert.equal(payload.revision,catalog.revision++);
  if(action==='catalog_save')catalog.config=structuredClone(payload.config);
  if(action==='catalog_preview'){
    Object.assign(source,{count:3,pending:true,checked:1700000000,samples:['<script>Test</script>']});
    Object.assign(dest,{count:0,pending:true,checked:1700000000,missing:3,issue:'Referenz fehlt'});
  }
  if(action==='catalog_confirm'){
    const item=catalog.services.find(s=>s.id===payload.service);
    Object.assign(item,{ready:true,pending:false,baseline:item.count,issue:''});
  }
  if(action==='catalog_run'){
    catalog.events.push({service:dest.id,at:1700000010,message:'Eintrag ergänzt.'});
    Object.assign(dest,{count:1,added:1,missing:2});
    return {}; // Reload from status when the command carries no snapshot.
  }
  if(action==='catalog_connect')extra.custom=true;
  if(action==='catalog_disconnect')extra.custom=false;
  return {catalog:structuredClone(catalog)};
}
(async()=>{
  await context.window.BAseries22(root,call);
  assert.equal(calls.length,1);
  assert.ok(!button('Jetzt abgleichen'));
  assert.ok(!input('Sync-Ziel',row('Audiobookshelf')));
  const leader=input('Führender Katalog'), target=input('Sync-Ziel',row('Chaptarr'));
  assert.equal(target.disabled,true);
  leader.change('listenarr');
  assert.equal(input('Sync-Ziel',row('Listenarr')).disabled,true);
  target.change('on');
  leader.change('chaptarr');
  assert.equal(target.value,'off');
  leader.change('audiobookshelf');
  target.change('on');
  input('Wachstumsschutz',row('Chaptarr')).change('on');
  input('Neue Titel (Anzahl)',row('Chaptarr')).change('125');
  input('Oder Wachstum in %',row('Chaptarr')).change('8');
  assert.equal(button('Katalogstatus aktualisieren').disabled,true);
  const interval=input('Intervall in Minuten');
  interval.change('2');
  await button('Katalogregeln speichern').onclick();
  assert.equal(interval.invalid,true);
  interval.change('45');
  await button('Katalogregeln speichern').onclick();
  assert.equal(calls.length,1);
  accepted=true;
  await button('Katalogregeln speichern').onclick();
  assert.equal(catalog.config.leader,source.id);
  assert.deepEqual(catalog.config.targets,[dest.id]);
  assert.equal(catalog.config.interval,45);
  assert.deepEqual(catalog.config.guards.chaptarr,{enabled:true,absolute:125,percent:8});
  assert.equal(catalog.config.guards.listenarr.enabled,false);
  assert.ok(!button('Chaptarr · Referenz bestätigen'));
  await button('Katalogvorschau laden').onclick();
  assert.equal(calls.at(-1).action,'catalog_preview');
  assert.ok(find('p','<script>Test</script>'));
  assert.ok(!root.nodes().some(n=>n.tag==='script'));
  assert.ok(find('p','Referenz fehlt'));
  accepted=false;
  await button('Chaptarr · Referenz bestätigen').onclick();
  assert.equal(calls.at(-1).action,'catalog_preview');
  accepted=true;
  await button('Chaptarr · Referenz bestätigen').onclick();
  assert.equal(calls.at(-1).payload.service,dest.id);
  assert.ok(!button('Chaptarr · Referenz bestätigen'));
  await button('Audiobookshelf · Referenz bestätigen').onclick();
  assert.equal(calls.at(-1).payload.service,source.id);
  accepted=false;
  await button('Jetzt abgleichen').onclick();
  assert.equal(calls.at(-1).action,'catalog_confirm');
  accepted=true;
  await button('Jetzt abgleichen').onclick();
  assert.equal(calls.at(-2).action,'catalog_run');
  assert.equal(calls.at(-1).action,'status');
  assert.ok(root.nodes().some(n=>n.textContent.includes('Chaptarr · Eintrag ergänzt.')));
  assert.ok(root.nodes().some(n=>n.textContent.includes('Ergänzt 1')));
  input('Dienst').change('chaptarr');
  assert.ok(button('Verbindung prüfen und speichern').disabled);
  input('Dienst').change('listenarr');
  input('Dienstadresse').change('https://dienst');
  const key=input('API-Schlüssel');
  assert.equal(key.type,'password');
  key.change('temporary-secret');
  await button('Verbindung prüfen und speichern').onclick();
  assert.equal(calls.at(-1).action,'catalog_connect');
  assert.equal(calls.at(-1).payload.key,'temporary-secret');
  assert.equal(key.value,'');
  assert.ok(!root.nodes().some(n=>n.textContent.includes('temporary-secret')||n.value==='temporary-secret'));
  input('Dienst').change('listenarr');
  assert.equal(button('Eigene Verbindung entfernen').hidden,false);
  await button('Eigene Verbindung entfernen').onclick();
  assert.equal(calls.at(-1).action,'catalog_disconnect');
  assert.deepEqual(Object.keys(calls.at(-1).payload).sort(),['revision','service']);
  input('Neue Titel (Anzahl)',row('Chaptarr')).change('');
  input('Wachstumsschutz',row('Chaptarr')).change('off');
  await button('Katalogregeln speichern').onclick();
  assert.deepEqual(catalog.config.guards.chaptarr,{enabled:false,absolute:125,percent:8});
  input('Führender Katalog').change('');
  input('Wachstumsschutz',row('Listenarr')).change('on');
  await button('Katalogregeln speichern').onclick();
  assert.deepEqual(catalog.config.targets,[]);
  assert.equal(catalog.config.guards.listenarr.enabled,true);
  assert.ok(button('Jetzt prüfen'));
  await context.window.BAseries22(root,async action=>{
    if(action==='status')return {...page,catalog:{...catalog,services:[]}};
    throw new Error('Zugang nicht lesbar.');
  });
  input('Dienst').change('readarr');
  input('Dienstadresse').change('https://dienst');
  const failedKey=input('API-Schlüssel');
  failedKey.change('bad-key');
  await button('Verbindung prüfen und speichern').onclick();
  assert.ok(find('p','Zugang nicht lesbar.'));
  assert.equal(failedKey.value,'');
  await context.window.BAseries22(root,async()=>page);
  assert.ok(!button('Katalogregeln speichern'));
  assert.ok(button('Einstellungen speichern'));
  let view;
  await context.window.BAseries22(root,async(action,payload)=>{
    assert.equal(action,'status');
    view=payload.view;
    return {...page,withoutFiles:41};
  });
  assert.ok(root.nodes().some(n=>n.textContent.includes('41 Einträge ohne Dateien')));
  const filter=input('Ansicht');
  filter.value='withoutFiles';
  await filter.onchange();
  assert.equal(view,'withoutFiles');
  console.log('Katalog 57 · Quellen, Schutz, Vorschau, Bestätigung und Verbindungen geprüft');
})().catch(err=>{console.error(err);process.exitCode=1;});
