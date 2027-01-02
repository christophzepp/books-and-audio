'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const {handler,session,config,route,Links} = require('./delivery75/gateway.cjs');
const env = {
  BA_DELIVERY_BIND:'10.0.0.3',BA_DELIVERY_PROXY:'127.0.0.1',BA_DELIVERY_CLIENT:'10.0.2.2',
  BA_DELIVERY_RSS:'radio.test',BA_DELIVERY_WEB:'pod.test,home.pod.test',
  BA_DELIVERY_PROFILE:'profile.test,home.profile.test',BA_DELIVERY_LAN:'10.0.1.1:6868',
  BA_DELIVERY_PROFILE_TO:'profile:6868',BA_DELIVERY_MINUS_TO:'pod:8000'
};
const cfg = config(env);
const headers = {host:cfg.rss,'x-forwarded-proto':'https','x-forwarded-for':cfg.client};
function decide(url,over={},method='GET',mode='rss',remoteAddress=cfg.proxy){
  const h={...headers,...over};
  return route({url,method,headers:h,headersDistinct:{host:[h.host],origin:[h.origin].flat().filter(x=>x!=null)},socket:{remoteAddress}},mode,cfg);
}
test('isolated peer and distinct fixed destinations',()=>{
  for (const extra of [{BA_DELIVERY_BIND:'0.0.0.0'},{BA_DELIVERY_MINUS_TO:'https://test:80'},
        {BA_DELIVERY_PROFILE:cfg.rss},{BA_DELIVERY_LAN:'example:6868'},{BA_DELIVERY_PROXY:cfg.client}])
    assert.throws(()=>config({...env,...extra}));
  assert.equal(decide('/p?key=k',{},'GET','rss',cfg.client).deny,403);
  for(const h of [{host:'pod.test'},{'x-forwarded-proto':'http'},{'x-forwarded-for':'10.0.2.2, 10.0.2.5'}])
    assert.equal(decide('/p?key=k',h).deny,403);
});
test('only signed read requests including current covers and byte ranges',()=>{
  for(const url of ['/p','/api?key=k','/login?key=k','/p?key=k&key=extra','/p?key=','/ui/?key=k',
          '/shows/file.jpg?key=k','/episodes/p/one.mp3','/p/cover-minuspod-bad.jpg','/%61dmin?key=k'])
    assert.equal(decide(url).deny,403,url);
  assert.equal(decide('/p?key=k',{},'POST').deny,403);
  const a=decide('/p?key=k',{cookie:'abc',authorization:'x','x-api-key':'x',range:'bytes=0-9','if-none-match':'x'});
  assert.equal(a.target,cfg.minus);
  for(const key of ['cookie','authorization','x-api-key','range','if-none-match']) assert.equal(a.h[key],undefined);
  assert.equal(decide('/p/cover-minuspod-0123abcd-'+'f'.repeat(64)+'.jpg',{},'HEAD').media,true);
  assert.equal(decide('/episodes/p/t.mp3?key=k&v=1',{range:'bytes=1-7'}).h.range,'bytes=1-7');
  assert.equal(decide('/episodes/p/t/artwork?key=k').media,true);
});
test('Profilarr checks original origins before canonicalization, keeps API and LAN isolated',()=>{
  const post=(path,h={})=>decide(path,{host:'home.profile.test',...h},'POST','profile');
  assert.equal(post('/login').deny,403);
  assert.equal(post('/login',{origin:'https://outside.test'}).deny,403);
  const origin='https://home.profile.test';
  assert.equal(post('/login',{origin:[origin,origin]}).deny,403);
  for(const p of ['/auth/setup','/auth/%73etup','/auth//setup','/x/../auth/setup'])
    assert.equal(post(p,{origin}).deny,403);
  assert.equal(post('/login',{origin}).h.origin,'https://profile.test');
  assert.equal(post('/api/v1/test',{'x-api-key':'fake'}).target,cfg.app);
  assert.equal(post('/x',{'x-api-key':'fake'}).deny,403);
  assert.equal(post('/x',{host:'10.0.1.1:6868','x-forwarded-proto':'http',origin:'http://10.0.1.1:6868'}).https,false);
  assert.equal(session('session=x; Secure; HttpOnly; SameSite=None; Path=/',true),'session=x; Path=/; HttpOnly; SameSite=Lax; Secure');
  assert.equal(session('session=x; Secure',false),'session=x; HttpOnly; SameSite=Lax');
  assert.equal(session('other=y',false),'other=y');
  assert.equal(decide('/',{host:'pod.test'},'GET','web').location,'https://pod.test/ui/');
});
test('links across single-byte chunks preserve UTF-8 and unrelated hosts',async()=>{
  const r=new Links('pod.test','radio.test');
  const chunks=[];r.on('data',d=>chunks.push(d));
  const text='Hörspiel https://pod.test/p?key=q & https://pod.test/a https://pod.test.example/a';
  for (const byte of Buffer.from(text)) r.write(Buffer.from([byte]));
  await new Promise(resolve=>r.end(resolve));
  assert.equal(Buffer.concat(chunks).toString(),text.replaceAll('https://pod.test/','https://radio.test/'));
});
test('loopback transport with an independent stub for both upstreams',async t=>{
  async function serve(fn){
    const s=http.createServer(fn);
    await new Promise((ok,bad)=>s.on('error',bad).listen(0,'127.0.0.1',ok));
    t.after(()=>s.close());
    return {hostname:'127.0.0.1',port:s.address().port};
  }
  const body=Buffer.from([1,2,255,9]);
  const minus=await serve((req,res)=>{
    if(req.url.startsWith('/redirect')) return res.writeHead(302,{location:'https://external.test'}).end();
    if(req.url.startsWith('/episodes')) return res.writeHead(206,{'Content-Type':'audio/mpeg','Content-Range':'bytes 0-3/500'}).end(body);
    if(req.url.startsWith('/denied')) return res.writeHead(403).end();
    if(req.url.startsWith('/bare')) return res.writeHead(200,{'Content-Type':'text/html'}).end('login');
    res.writeHead(200,{'Content-Type':'application/rss+xml; charset=utf-8','etag':'bad','Set-Cookie':'session=x',
        'Content-Encoding':req.url.startsWith('/gzip')?'gzip':'identity'});
    res.write('<rss>https://po'); res.end('d.test/show https://radio.test/show</rss>');
  });
  const app=await serve((req,res)=>res.writeHead(200,{'Set-Cookie':['session=c; Path=/','aux=v']}).end(req.headers.host));
  const request = (target,path,h={})=>new Promise((resolve,reject)=>{
    http.get({...target,path,headers:{...headers,...h}},res=>{
      const out=[];res.on('data',c=>out.push(c));
      res.on('end',()=>resolve({code:res.statusCode,h:res.headers,body:Buffer.concat(out)}));
    }).on('error',reject);
  });
  const rss=await serve(handler('rss',{...cfg,minus}));
  const web=await serve(handler('web',{...cfg,minus}));
  const prof=await serve(handler('profile',{...cfg,app}));
  const result=await request(rss,'/show?key=test');
  assert.equal(result.code,200);
  assert.equal(result.body.toString(),'<rss>https://radio.test/show https://radio.test/show</rss>');
  assert.equal(result.h['set-cookie'],undefined);assert.equal(result.h.etag,undefined);
  for (const name of ['redirect','gzip','bare']) assert.equal((await request(rss,'/'+name+'?key=x')).code,502);
  assert.equal((await request(rss,'/denied?key=bad')).code,403);
  const range=await request(rss,'/episodes/p/id.mp3?key=abc',{range:'bytes=0-3'});
  assert.equal(range.code,206);assert.deepEqual(range.body,body);
  assert.equal(range.h['content-range'],'bytes 0-3/500');
  const reply=await request(prof,'/login',{host:'home.profile.test'});
  assert.equal(reply.body.toString(),'profile.test');
  assert.deepEqual(reply.h['set-cookie'],['session=c; Path=/; HttpOnly; SameSite=Lax; Secure','aux=v']);
  assert.equal((await request(web,'/show',{host:'pod.test'})).body.toString(),'<rss>https://pod.test/show https://pod.test/show</rss>');
});
