const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
let JSDOM;
try { ({ JSDOM } = require('jsdom')); } catch(e) { if(e.code !== 'MODULE_NOT_FOUND') throw e; }
const browser=JSDOM?test:test.skip;
function setup(t){
  const dom=new JSDOM('<main/>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  const player=w.document.querySelector('main');
  const buttons={},calls=[];
  w.HTMLMediaElement.prototype.play=async function(){this.started=true;};
  w.HTMLMediaElement.prototype.pause=function(){this.stopped=true;};
  w.eval(fs.readFileSync('admin_static/discovery23.js','utf8'));
  const el=(parent,tag,text='')=>{
    const child=w.document.createElement(tag);child.textContent=text;parent.append(child);return child;
  };
  const helper=(parent,text)=>el(parent,'div',text);
  const send=async(op,p)=>{
    calls.push(p);
    if(p.clear)return {samples:[],queue_stamp:''};
    const clip=c=>'/api/care-audio/'+c.repeat(32);
    return {providers:['local','spotify'],queue_stamp:'two',samples:[
      {id:'x',artist:'X',sources:[{source:'local',preview:clip('a')},{source:'spotify',local_match:true,preview:clip('b')}]},
      {id:'y',artist:'Y',sources:[]}
    ]};
  };
  const sample=w.BAsamples31({player,send,batch:'b',el,
    field:(_,label,value)=>({value,checked:value===true}),fields:helper,
    help:helper,row:helper,button:(_,name,callback)=>buttons[name]=callback,bar:helper});
  return {w,player,sample,buttons,calls};
}
browser('Zählt Künstler statt Dateien und prüft beim Leeren den aktuellen Stand', async t=>{
  const {player,sample,buttons,calls}=setup(t);
  await sample.restore();
  assert.match(player.textContent,/1 von 2 Künstlern lokal verfügbar/);
  await buttons['Warteschlange leeren']();
  assert.equal(calls[1].queue_stamp,'two');
  assert.match(player.textContent,/geleert/);
});
browser('Seitenwechsel beendet Hörprobe und trennt Wiedergabeereignisse', async t=>{
  const {player,sample,buttons}=setup(t);
  await sample.restore();
  await buttons['Hörproben nacheinander abspielen']();
  const audio=player.querySelector('audio');
  assert.ok(audio.started);
  player.remove();
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(audio.stopped);
  assert.equal(audio.hasAttribute('src'),false);
  assert.equal(audio.onended,null);
  assert.equal(audio.onerror,null);
});
