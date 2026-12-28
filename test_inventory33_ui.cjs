const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
let JSDOM;
try { ({JSDOM}=require('jsdom')); }
catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;}
const browser=JSDOM?test:test.skip;
async function setup(t,docs){
  const dom=new JSDOM('<main></main>',{runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window, d=w.document, calls=[], drafts=[];
  w.fetch=()=>assert.fail('kein Netzwerkzugriff');
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static/mcp31.js'),'utf8'));
  const root=d.querySelector('main');
  function el(p,t,text=''){const e=d.createElement(t);e.textContent=text;p.append(e);return e;}
  function field(p,label,value,type='text'){
    const e=el(el(p,'label',label),'input');e.type=type;
    if(type==='checkbox')e.checked=value;else e.value=value;
    return e;
  }
  function button(p,label,callback){const b=el(p,'button',label);b.onclick=callback;return b;}
  const request=async(action,args)=>{
    calls.push(JSON.parse(JSON.stringify({action,...args})));
    const rule=args.rules?.[0];
    const rows=args.records?.length?[{name:'custom',addresses:['172.18.1.9','fd01::5'],aliases:[],
       status:rule?'new':'unknown',kind:rule?.target,urls:rule?['https://[fd01::5]:8096']:[]}]:[];
    return {revision:0,networks:args.networks||[],interval:0,defaults:{jellyfin:8096},profiles:[],
        source:args.source||'',rules:args.rules||[],candidates:rows,proof:args.passive33==='review'?'proof':''};
  };
  w.BAmcp31.inventory({inventory:root,el,field,button,note:(p,text)=>el(p,'p',text),request,
     form:root,profile:(_,details)=>drafts.push(details)});
  const click=name=>Array.from(d.querySelectorAll('button')).find(b=>b.textContent===name).onclick();
  const input=name=>Array.from(d.querySelectorAll('label')).find(l=>l.textContent.startsWith(name)).querySelector('input');
  assert.equal(calls.length,0);
  await click('Passives Inventar laden');
  const file={size:123,text:async()=>JSON.stringify(docs)};
  Object.defineProperty(d.querySelector('input[type=file]'),'files',{value:[file]});
  input('Private IPv4').value='172.18.0.0/16, fd01::/64';
  return {click,input,calls,drafts,d,w};
}
browser('Docker-Netzexport vor dem Senden lokal auf ausgewählte private Netzadressen reduzieren',async t=>{
  const docs=[{Options:{password:'PRIVATE'},Labels:{token:'PRIVATE'},Containers:{
    id:{Name:'custom',IPv4Address:'172.18.1.9/16',IPv6Address:'fd01::5/64',Key:'PRIVATE'},
    outside:{Name:'PRIVATE',IPv4Address:'172.17.1.1/16',IPv6Address:'fd02::4/64'},
    public:{Name:'PRIVATE',IPv4Address:'203.0.113.1/24'}
  }}];
  const {click,input,calls,drafts,d,w}=await setup(t,docs);
  await click('Export im Browser bereinigen');
  assert.equal(calls.length,1);
  assert.doesNotMatch(d.body.textContent,/PRIVATE|fd02::|203\.0/);
  await assert.rejects(async()=>click('Bereinigte Auswahl prüfen'),/auswählen/);
  const all=input('Alle angezeigten');all.checked=true;all.onchange();
  await click('Bereinigte Auswahl prüfen');
  assert.deepEqual(calls.at(-1).records,[{name:'custom',address:'172.18.1.9'},{name:'custom',address:'fd01::5'}]);
  const pick=d.querySelector('select');pick.value='jellyfin';pick.onchange();
  input('HTTPS für').checked=true;
  await click('Zuordnungen erneut prüfen');
  assert.deepEqual(calls.at(-1).rules,[{name:'custom',target:'jellyfin',port:null,tls:true}]);
  assert.equal(drafts.length,0);
  w.confirm=()=>false;
  await click('Geprüftes Inventar speichern');
  assert.equal(calls.length,3);
  w.confirm=()=>true;
  await click('Geprüftes Inventar speichern');
  assert.equal(calls.at(-1).proof,'proof');
  assert.equal(calls.at(-1).confirmed,true);
  assert.doesNotMatch(JSON.stringify(calls),/PRIVATE|fd02::|203\.0/);
  await click('Profilentwurf öffnen · https://[fd01::5]:8096');
  assert.equal(drafts[0].kind,'jellyfin');
  assert.equal(drafts[0].suggestion,true);
});
browser('Schlanke Liste und ungültige Zuordnungen bleiben lokal bis zur ausdrücklichen Auswahl',async t=>{
  const {click,input,calls}=await setup(t,[{name:'music',address:'fd01::9',aliases:['lidarr'],password:'PRIVATE'}]);
  input('Private IPv4').value='0.0.0.0/0';
  await assert.rejects(click('Export im Browser bereinigen'),/privaten/);
  input('Private IPv4').value='fd01::/64';
  await click('Export im Browser bereinigen');
  input('music · fd01::9').checked=true;
  await click('Bereinigte Auswahl prüfen');
  assert.equal(calls.length,2);
  assert.deepEqual(calls[1].records,[{name:'music',address:'fd01::9',aliases:['lidarr']}]);
});
