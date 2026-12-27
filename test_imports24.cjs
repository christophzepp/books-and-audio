'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const test=require('node:test');
class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.value=tag==='select'?'0':'';this.textContent='';}
  append(child){this.children.push(child);child.parent=this;}
  replaceChildren(...children){this.children=children;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);}
  setAttribute(name,val){this[name]=val;}
  nodes(){return [this,...this.children.flatMap(n=>n.nodes())];}
  get valueAsNumber(){return Number(this.value);}
}

async function setup(){
  const calls=[],root=new Node('main');
  const config={enabled:false,every:'day',at:'22:00',zone:'Europe/Berlin',dry:true,
    inspect_beets:true,beet_timeout:60,receipt_timeout:1800,rescan_artist:false,
    interval:60,keep:30,backups:5,stop_on_error:false,max_retries:2,retry_delay:180,limit:200,client:'',
    term:'',notify:'off',link:'',tools:0,tags:false,match_size:12,gap_size:5,duration:4,albums_per_type:0};
  const filters={timeout:20,manual_timeout:20,min_tracks:0,title_score:0,album_score:0,folder_score:0,whole_upgrades:false,takeout_flac:false,tag_match:false,recalculate:false,protect:[],system:[],forbidden:[],junk:[]};
  const run={id:'one',started:1,total:20,completed:4,attention:0,queued:1,failed:1,dry:true,trigger:'Manuell'};
  const data={config,filters,revision:'abc',enabled:true,approved:true,current:null,backups:[],history:[run]};
  const context={window:{},document:{createElement:t=>new Node(t)},confirm:()=>false};
  vm.runInNewContext(fs.readFileSync(__dirname+'/admin_static/imports23.js','utf8'),context);
  await context.window.BAimports23(root,async (action,p)=>{
    calls.push({action,p});
    if(action==='imports.runs.status')return data;
    if(action==='imports.runs.configure')return {...data,config:p.config,filters:p.filters,revision:'saved'};
    if(action==='imports.runs.start')return {...data,current:run};
    if(action==='imports.runs.stop')return data;
    if(action==='imports.runs.report')return {rows:[{title:'<img src=x>',result:'Vorschau'}]};
    if(action==='imports.runs.erase')return {...data,history:[]};
    throw Error('unexpected '+action);
  });
  assert.equal(calls.length,0);
  const click=async text=>{
    const button=root.nodes().find(n=>n.tagName==='button'&&n.textContent===text);
    assert.ok(button,text);
    await button.onclick();
    assert.equal(root.nodes().filter(n=>n.className==='notice error').length,0);
  };
  const input=text=>root.nodes().find(n=>n.tagName==='label'&&n.textContent.startsWith(text)).children[0];
  return {calls,root,context,input,click,data};
}

test('Importlauf startet nur auf Anforderung, hält auf Wunsch an und löscht Berichte nur nach Bestätigung',async()=>{
  const {root,click,calls,context}=await setup();
  await click('Läufe und Einstellungen laden');
  await click('Fällige Einträge erneut prüfen');
  assert.equal(calls.length,1);
  await click('Vorschau vormerken');
  assert.ok(calls.at(-1).p.dry);
  assert.equal(root.nodes().find(n=>n.tagName==='progress').value,4);
  await click('Nach aktuellem Arbeitsschritt anhalten');
  assert.equal(calls.at(-1).p.id,'one');
  await click('Einträge ansehen');
  assert.ok(root.nodes().some(n=>n.textContent.includes('<img src=x>')));
  assert.ok(!root.nodes().some(n=>n.tagName==='img'));
  await click('Laufbericht löschen');
  assert.equal(calls.at(-1).action,'imports.runs.report');
  context.confirm=()=>true;
  await click('Alle Vorschauberichte löschen');
  assert.equal(calls.at(-1).p.id,'dry');
});

test('Vollständiger Formularstand enthält die Typen und die Revision aus dem Importprofil',async()=>{
  const {input,click,calls,context,data}=await setup();
  await click('Läufe und Einstellungen laden');
  await click('Laufregeln speichern');
  assert.equal(calls.length,1);
  input('Zusätzliche KI').value='2';
  input('Zeitlimit je Beets').value='15';
  input('Zeitlimit für Zielbeleg').value='0';
  input('Künstlerordner nach').checked=true;
  input('Arbeitskopien zusätzlich').checked=false;
  input('Geschützte Ordner').value='/music/A, /music/B';
  context.confirm=()=>true;
  await click('Laufregeln speichern');
  const posted=JSON.parse(JSON.stringify(calls.at(-1).p));
  assert.deepEqual(posted.config,{...data.config,tools:2,beet_timeout:15,receipt_timeout:0,rescan_artist:true,inspect_beets:false});
  assert.deepEqual(posted.filters,{...data.filters,protect:['/music/A','/music/B']});
  assert.equal(posted.revision,'abc');
});
