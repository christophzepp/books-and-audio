const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
class Element {
  constructor(tagName){this.tagName=tagName;this.children=[];this.textContent='';this.value='';}
  append(child){this.children.push(child);child.parent=this;}
  remove(){this.parent.children=this.parent.children.filter(c=>c!==this);}
  setAttribute(name,v){this[name]=v;}
  replaceChildren(){this.children=[];}
  all(){return [this,...this.children.flatMap(n=>n.all())];}
  text(s){const item=this.all().find(n=>n.textContent===s);assert.ok(item,s);return item;}
  focus(){this.onfocus?.();}
  click(){return this.onclick();}
}
async function mount(){
  const root=new Element('main'), calls=[], timers=new Map();
  let time=0;
  const context={window:{},document:{createElement:t=>new Element(t)},URL,
    clearTimeout:id=>timers.delete(id), setTimeout:f=>{timers.set(++time,f);return time;},
    confirm:()=>true};
  for(const file of ['beets31.js','care23.js']){
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static',file),'utf8'),context);
  }
  await context.window.BAcare23(root, async (name,p)=>{
    if(name==='cleanup_care_status')return {inbox:'/ssd',enabled:true,torrents:[],peers:[],
       rules:{speed:0,upper:100,lower:0,private:false,community:false,tags:[],hashes:[],trackers:[]}};
    const op=name.slice('cleanup_care_plus_beets25_'.length);
    if(op==='status')return {config:{profile:'Test',database:'A.db',directory:'Musik',online:false,console:true,start:'Uploads'},
       fields:[],actions:{},sources:[],yaml:'settings',reference:'2.0.0',watch:{},receipts:[],queue:[],tagged:0,
       folders:{Uploads:{tagged:0,managed:0,rows:[{id:'one',file:'A.flac',status:'bereit',editable:true}]}}};
    calls.push([op,p]);
    if(op==='terminal'){
      if(p.line==='import one')return p.confirm?{accepted:true}:{proof:'proof',rows:[{}]};
      return {commands:['<b>help</b>']};
    }
    if(op==='inline32'||op==='save32')return {revision:'one',presets:{},fields:['title','artist'],targets:['title','artist'],methods:['upper'],functions:['int']};
    if(op==='preview32')return {changed:1,rows:[{name:'A.flac',diff:{title:['a','A']}}]};
    if(op==='preview')return {target:'',rows:[],proof:'preview'};
    throw Error('unexpected operation '+op);
  });
  await root.text('Bibliothek öffnen').click();
  return {root,calls,context,timers};
}

test('Beets command history stays local, imports wait for an explicit confirmation',async()=>{
  const {root,calls,context}=await mount();
  assert.equal(calls.length,0);
  await root.text('Hilfe').click();
  root.text('<b>help</b>');
  const input=root.text('Befehl').children[0];
  input.onkeydown({key:'ArrowUp',preventDefault(){}});
  assert.equal(input.value,'help');
  input.value='import one';
  await root.text('Befehl ausführen').click();
  const confirm=root.text('Angezeigten Import ausführen');
  context.confirm=()=>false;
  await confirm.click();
  assert.equal(calls.length,2);
  context.confirm=()=>true;
  await confirm.click();
  assert.equal(calls[2][1].proof,'proof');
  assert.equal(calls[2][1].confirm,true);
  await root.text('Verlauf leeren').click();
  assert.equal(calls.length,3);
  assert.ok(!root.all().some(n=>n.textContent==='<b>help</b>'));
});

test('Rule editor debounces preview, filters fields and persists the visible revision',async()=>{
  const {root,calls,timers}=await mount();
  await root.text('Ordner auswählen').click();
  root.text('Python-Ausdrücke für Tags').parent.open=true;
  await root.text('Vorlagen und Felder öffnen').click();
  await root.text('Ausdruck hinzufügen').click();
  const expr=root.text('Python-Ausdruck').children[0];
  expr.value='title.upper()';expr.oninput();expr.oninput();
  assert.equal(timers.size,1);
  await [...timers.values()][0]();
  root.text('title · a → A');
  const filter=root.text('Felder filtern').children[0];
  filter.value='art';filter.oninput();
  assert.equal(calls[1][1].actions.rules32[0].value,'title.upper()');
  assert.equal(calls[1][1].ids[0],'one');
  root.text('Name für diese Vorlage').children[0].value='Normal';
  await root.text('Vorlage speichern').click();
  assert.equal(calls[2][1].revision,'one');
  assert.equal(calls[2][1].name,'Normal');
  assert.equal(calls[2][1].rules[0].value,'title.upper()');
});
