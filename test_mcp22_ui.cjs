/* Run with node test_mcp22_ui.cjs. No browser, external accounts or service access. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const crypto=require('node:crypto').webcrypto;
class El{
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';}
  append(...els){this.children.push(...els);}
  replaceChildren(...els){this.children=els;}
  setAttribute(attr,val){this[attr]=val;}
  set innerHTML(val){throw new Error('Untrusted content passed to innerHTML');}
  all(){return [this,...this.children.flatMap(n=>n.all())];}
}
const els=Object.fromEntries(['extra-reviews','extra-overview','review-count','metric-blocked'].map(id=>[id,new El('div')]));
const jobs=new Map(),commands=[];
let requests=[1,2].map(n=>({id:'id'+n,target:String(n),reason:'<img onerror=alert()>',tool:'lidarr.suggest_search',actor:'test',at:10}));
async function api(url,body){
  if(body){
    assert.equal(body.module,'ai22');
    commands.push(body.action);
    if(body.action==='mcp.review'){
      assert.ok(['reviewed','declined'].includes(body.payload.decision));
      assert.ok(requests.some(r=>r.id===body.payload.id));
      requests=requests.filter(r=>r.id!==body.payload.id);
      jobs.set(body.id,{reviewed:true});
    }else{
      assert.equal(body.action,'list');
      jobs.set(body.id,{requests});
    }
    return {id:body.id};
  }
  if(url==='/api/modules')return {timeline:{},events:[],notices:[],errors:[]};
  return {state:'done',result:jobs.get(url.split('/').pop())};
}
const ctx={window:{},state:{authenticated:true},crypto,document:{createElement:t=>new El(t)},
  $:id=>els[id],formatDate:String,blockedBooks:()=>[{}],podcastIssues:()=>[{}],setTimeout:f=>f(),api};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'admin_static/modules22.js'),'utf8'),ctx);
(async()=>{
  await ctx.window.BAopen('overview');
  assert.equal(els['review-count'].textContent,'4');
  assert.equal(els['metric-blocked'].textContent,'4');
  assert.ok(els['extra-overview'].all().some(el=>el.href==='#reviews'));
  await ctx.window.BAopen('reviews');
  const reviews=()=>els['extra-reviews'].all();
  assert.equal(reviews().filter(el=>el.textContent==='<img onerror=alert()>').length,2);
  assert.equal(reviews().filter(el=>el.tag==='img').length,0);
  const review=reviews().find(el=>el.textContent==='Als geprüft markieren');
  await Promise.all([review.onclick(),review.onclick()]);
  assert.equal(reviews().filter(el=>el.tag==='article').length,1);
  assert.equal(els['review-count'].textContent,'3');
  await reviews().find(el=>el.textContent==='Verwerfen').onclick();
  assert.equal(reviews().filter(el=>el.tag==='article').length,0);
  assert.equal(els['review-count'].textContent,'2');
  assert.equal(els['metric-blocked'].textContent,'2');
  assert.deepEqual(commands,['list','list','mcp.review','list','mcp.review','list']);
  requests=[{id:'secret-on-logout'}];
  const pending=ctx.window.BAopen('reviews');
  ctx.state.authenticated=false;
  ctx.window.BAreset();
  await pending;
  assert.equal(reviews().length,1);
  assert.equal(ctx.window.BAmcpCount,0);
  console.log('MCP dashboard and central review queue OK');
})().catch(err=>{console.error(err);process.exitCode=1;});
