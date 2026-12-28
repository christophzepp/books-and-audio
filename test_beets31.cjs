const test=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
class Node {
 constructor(tag){this.tagName=tag;this.children=[];}
 append(child){this.children.push(child);}
 replaceChildren(){this.children=[];}
 setAttribute(key,v){this[key]=v;}
 all(){return [this,...this.children.flatMap(e=>e.all())];}
 text(title){const x=this.all().find(n=>n.textContent===title);assert.ok(x,title);return x;}
}
function mount(){
 const calls=[];
 const root=new Node('main');
 const ctx={window:{},document:{createElement:t=>new Node(t)},confirm:()=>true};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/beets31.js'),'utf8'),ctx);
 const status={config:{enabled:true,mode:'docker',root:'media',retag:true,lyrics:true,days:7,hours:0,match:96},
  revision:'rev',roots:['media'],templates:['safe'],scans:{},receipts:[{state:'done',name:'<x>',id:'abc'}],
  queue:[{id:'7',op:'import',state:'queued'}]};
 ctx.window.BAbeets31(root,async (op,p)=>{calls.push([op,p]);return status;},()=>['checked']);
 return {calls,root,ctx};
}
test('No requests on render. Selected IDs only, no command-string interface.',async()=>{
 const {calls,root,ctx}=mount();
 assert.deepEqual(calls,[]);
 await root.text('Einstellungen und Verlauf laden').onclick();
 await root.text('Markierte Eingänge extern importieren').onclick();
 assert.deepEqual(JSON.parse(JSON.stringify(calls[1])),['import',{ids:['checked'],revision:'rev',confirm:true}]);
 assert.ok(!root.all().some(n=>n.tagName==='textarea'||n.type==='password'));
 ctx.confirm=()=>false;
 const size=calls.length;
 await root.text('Änderung zurücknehmen').onclick();
 assert.equal(size,calls.length);
 ctx.confirm=()=>true;
 await root.text('Auftrag abbrechen').onclick();
 assert.equal(calls[size][1].id,'7');
});
test('Settings, manual maintenance and rollback bind the visible revision',async()=>{
 const {calls,root}=mount();
 await root.text('Einstellungen und Verlauf laden').onclick();
 await root.text('Einstellungen speichern').onclick();
 assert.equal(calls[1][1].config.hours,0);
 assert.equal(calls[1][1].config.root,'media');
 await root.text('Liedtexte jetzt vormerken').onclick();
 assert.equal(calls[3][0],'lyrics');
 await root.text('Änderung zurücknehmen').onclick();
 assert.equal(calls[5][1].id,'abc');
 assert.equal(calls[5][1].revision,'rev');
});
