const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
function setup(){
  const calls=[], choices={}, buttons={}, audios=[], links=[];
  const window={confirm:()=>true};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/discovery23.js'),'utf8'),{window});
  const el=(_,tag,text)=>{
    const node={textContent:text,replaceChildren(){},setAttribute(){},removeAttribute(){},remove(){}};
    if(tag==='audio'){
      Object.assign(node,{pause(){this.paused=true;},async play(){this.played=true;}});
      audios.push(node);
    }
    if(tag==='a')links.push(node);
    assert.notEqual(tag,'iframe');
    return node;
  };
  const helper=(_,s)=>el(null,'div',s);
  const player=helper();
  async function send(action,p){
    calls.push({action,p});
    const samples=(p.ids||[]).map(id=>({id,artist:id,preferred:'local',sources:[
      {source:'local',status:'hit',title:'Own recording',preview:'/api/care-audio/'+id.repeat(32)},
      {source:'spotify',status:'hit',title:'Metadata',href:'https://open.spotify.com/track/'+'A'.repeat(22)},
      {source:'youtube',status:'hit',title:'Invalid',href:'https://invalid.invalid/'},
      {source:'local',status:'hit',title:'Invalid',preview:'https://invalid.invalid/'}
    ]}));
    return {samples,providers:p.providers||['local']};
  }
  const sample=window.BAsamples31({player,send,batch:'batch',el,
    field:(_,label,value)=>choices[label]={value,checked:value===true},fields:helper,
    help:helper,row:helper,button:(_,name,callback)=>buttons[name]=callback,bar:helper});
  return {sample,window,buttons,choices,calls,audios,links};
}
test('Nur nach Einwilligung nach Metadaten suchen, nur offizielle Links',async()=>{
  const {sample,window,choices,calls,links,audios}=setup();
  choices['Spotify'].checked=true;
  choices['Bevorzugte Quelle'].value='spotify';
  window.confirm=()=>false;
  await sample(['a']);
  assert.equal(calls.length,0);
  window.confirm=()=>true;
  await sample(['a']);
  assert.equal(calls[0].p.providers.join(','),'spotify,local');
  assert.equal(links.length,1);
  assert.match(links[0].href,/^https:\/\/open\.spotify\.com\/track\//);
  assert.equal(links[0].rel,'noopener noreferrer');
  assert.equal(audios.length,0);
});
test('Lokale Liste, Fehler überspringen, 30 Sekunden, Reihenfolge und Leeren',async()=>{
  const {sample,buttons,calls,audios}=setup();
  await sample(['a','b','c']);
  assert.equal(calls[0].p.providers.join(','),'local');
  await buttons['Hörproben nacheinander abspielen']();
  assert.equal(audios[0].src,'/api/care-audio/'+'a'.repeat(32));
  audios[0].onerror();
  assert.equal(audios[1].src,'/api/care-audio/'+'b'.repeat(32));
  audios[1].currentTime=30;
  audios[1].ontimeupdate();
  assert.equal(audios[2].src,'/api/care-audio/'+'c'.repeat(32));
  await buttons['Nach oben']();
  assert.equal(audios[2].paused,true);
  assert.equal(calls[1].p.restore,true);
  assert.equal(calls[1].p.ids.join(','),'a,c,b');
  await buttons['Warteschlange leeren']();
  assert.equal(calls[2].p.clear,true);
});
