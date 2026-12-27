'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const test=require('node:test');
class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.value=tag==='select'?'0':'';this.textContent='';}
  append(child){this.children.push(child);child.parent=this;}
  prepend(child){this.removeChild(child);this.children.unshift(child);}
  removeChild(child){this.children=this.children.filter(c=>c!==child);}
  replaceChildren(...children){this.children=children;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
  get valueAsNumber(){return Number(this.value);}
}

test('Meldekanäle verbergen Geheimnisse und versenden Tests ausschließlich nach Bestätigung',async()=>{
  const root=new Node('main'),calls=[];
  const data={revision:'abc',host:{},templates:[],config:{tasks:[],reports:{daily:'08:00',weekly:'',
     schema:{ntfy:{target:true,name:'ntfy',fields:[['priority','Priorität',1,5,3],['token','Zugriffstoken']]},
             telegram:{target:false,name:'Telegram',fields:[['token','Bot-Schlüssel'],['silent','Leise',false]]}},
     channels:[{id:'alt',kind:'ntfy',enabled:true,saved:['token'],options:{priority:4}}]}}};
  const context={window:{},document:{createElement:t=>new Node(t)},confirmation:async()=>false};
  vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/maintenance22.js','utf8'),context);
  await context.window.BAmaintenance22(root,async (action,p)=>{
    if(action==='status')return data;
    calls.push({action,p});return {ok:true};
  });
  const click=async text=>{
    const button=root.nodes().find(n=>n.tagName==='button'&&n.textContent===text);
    assert.ok(button,text);
    await button.onclick();
    assert.equal(root.nodes().filter(n=>n.className==='notice error').length,0);
  };
  const input=(text,index=0)=>root.nodes().filter(n=>n.tagName==='label'&&n.textContent===text)[index].children[0];
  await click('Meldungen');
  assert.equal(input('Zugriffstoken').type,'password');
  assert.equal(input('Zugriffstoken').placeholder,'Gespeichert');
  assert.equal(input('Zugriffstoken').value,'');
  await click('Testnachricht senden');
  assert.equal(calls.length,0);
  context.confirmation=async()=>true;
  await click('Testnachricht senden');
  assert.equal(calls.length,1);
  assert.equal(calls[0].action,'reports.test');
  assert.equal(calls[0].p.id,'alt');
  await click('Kanal hinzufügen');
  const sel=input('Typ',1);sel.value='telegram';sel.onchange();
  assert.equal(input('Aktiv',1).checked,false);
  input('Kanalname',1).value='chat';input('Bot-Schlüssel').value='x';input('Leise').checked=true;
  input('Kanal-IDs für ntfy oder Discord (kommagetrennt)').value='alt';
  const direct=input('Kanal-IDs für Direktentscheidungen');
  const consent=input('Titel und Zuordnungen an diese privaten Kanäle senden und dort Import oder Ablehnung erlauben');
  assert.equal(consent.checked,false);
  consent.checked=true;direct.value='alt';direct.oninput();
  assert.equal(consent.checked,false);
  consent.checked=true;
  await click('Berichte speichern');
  assert.equal(calls.length,2);
  assert.equal(calls[1].p.settings.direct_consent,true);
  assert.equal(String(calls[1].p.settings.direct_channels),'alt');
  assert.equal(calls[1].p.revision,'abc');
  const channels=calls[1].p.settings.channels;
  assert.equal(channels[0].options.priority,4);
  assert.equal(channels[1].options.silent,true);
  assert.equal(channels[1].enabled,false);
  assert.equal(channels[1].kind,'telegram');
  assert.equal(channels[1].options.token,'x');
});
