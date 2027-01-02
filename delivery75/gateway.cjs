'use strict';
// Private Books & Audio worker. Fixed upstreams only. No secret store, logging
// of request data, access to the UI, mounted volumes or public listening port.
const http = require('node:http');
const net = require('node:net');
const { Transform, pipeline } = require('node:stream');

function config(env) {
  function text(key) {
    const value = env['BA_DELIVERY_' + key];
    if (!value || value.trim() !== value) throw Error(key);
    return value;
  }
  function ip(key) {
    const v = text(key);
    if (!net.isIPv4(v) || v === '0.0.0.0') throw Error(key);
    return v;
  }
  function host(v) {
    if (!v.split('.').every(p => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(p)) || v.length > 253) throw Error('host');
    return v;
  }
  function target(key) {
    const parts = text(key).split(':');
    if (parts.length !== 2 || !/^[1-9]\d{0,4}$/.test(parts[1]) || +parts[1] > 65535) throw Error(key);
    return {hostname:host(parts[0]),port:+parts[1]};
  }
  const bind = ip('BIND'), proxy = ip('PROXY'), client = ip('CLIENT');
  const rss = host(text('RSS'));
  const web = text('WEB').split(',').map(host);
  const profile = text('PROFILE').split(',').map(host);
  const names = [rss,...web,...profile];
  if (new Set(names).size !== names.length || new Set([bind,proxy,client]).size !== 3) throw Error('overlap');
  const lan = (env.BA_DELIVERY_LAN || '').split(',').filter(Boolean);
  for (const addr of lan) {
    const [address,port,...extra] = addr.split(':');
    if (extra.length || !net.isIPv4(address) || !/^[1-9]\d{0,4}$/.test(port || '') || +port > 65535) throw Error('lan');
  }
  return {bind,proxy,client,rss,web,profile,lan,minus:target('MINUS_TO'),app:target('PROFILE_TO')};
}

// Replace exact links across arbitrary TCP chunks, including inside CDATA.
// Retain at most one incomplete prefix. Audio never passes through this stream.
class Links extends Transform {
  constructor(from,to) {
    super();
    this.from = Buffer.from('https://' + from + '/');
    this.to = Buffer.from('https://' + to + '/');
    this.tail = Buffer.alloc(0);
  }
  _transform(chunk, enc, done) {
    const data = Buffer.concat([this.tail,chunk]);
    let start = 0, pos;
    while ((pos = data.indexOf(this.from,start)) !== -1) {
      this.push(data.subarray(start,pos));
      this.push(this.to);
      start = pos + this.from.length;
    }
    const cut = Math.max(start,data.length - this.from.length + 1);
    this.push(data.subarray(start,cut));
    this.tail = Buffer.from(data.subarray(cut));
    done();
  }
  _flush(done) { this.push(this.tail); done(); }
}

function session(value, secure) {
  const [name,...parts] = value.split(';');
  if (!/^session=/i.test(name.trim())) return value;
  return [name,...parts.filter(p => !/^(?:secure|httponly|samesite)$/i.test(p.split('=')[0].trim()))]
    .join(';') + '; HttpOnly; SameSite=Lax' + (secure ? '; Secure' : '');
}

const reserved = /^\/(?:ui|health|admin|pair|static|api|login|logout|setup|docs|settings|status|auth|config|metrics|openapi|episodes)$/i;
const cover = /^\/(?:episodes\/)?[a-zA-Z0-9_-]+\/cover-minuspod(?:-(?:[a-f0-9]{8}-)?[a-f0-9]{64})?\.jpg$/;
const audio = /^\/episodes\/[a-zA-Z0-9_-]+\/[a-zA-Z0-9_-]+(?:\.mp3|\/artwork)$/;
const xml = /^(?:application\/(?:rss\+xml|atom\+xml|xml)|text\/xml)$/i;
function clean(headers) {
  const h = Object.assign(Object.create(null),headers);
  for (const name of ['connection','keep-alive','upgrade','te','trailer','transfer-encoding','proxy-connection',
    'proxy-authenticate','proxy-authorization',...(h.connection || '').toLowerCase().split(',')]) delete h[name.trim()];
  return h;
}

function route(req,mode,cfg) {
  const input = req.headers;
  const host = (input.host || '').toLowerCase();
  const bare = host.replace(/:443$/,'');
  const proto = input['x-forwarded-proto'];
  const peer = (input['x-forwarded-for'] || '').split(',').at(-1).trim();
  const read = ['GET','HEAD'].includes(req.method);
  if (req.socket.remoteAddress !== cfg.proxy || !net.isIP(peer) || !/^\/(?!\/)/.test(req.url) ||
      /[\\#\r\n]/.test(req.url) || (req.headersDistinct.host || []).length !== 1) return {deny:403};
  const path = req.url.split('?',1)[0];
  const h = clean(input);
  for (const name of Object.keys(h)) {
    if (/^(?:forwarded$|x-forwarded-|x-real-ip$|x-original-|x-rewrite-|x-http-method-override$)/.test(name)) delete h[name];
  }
  h['x-real-ip'] = h['x-forwarded-for'] = peer;
  h['x-forwarded-proto'] = 'https';
  h['x-forwarded-port'] = '443';
  let media = false;
  if (mode === 'profile') {
    const https = !cfg.lan.includes(host);
    if (https && !cfg.profile.includes(bare)) return {deny:421};
    if (!https && proto !== 'http') return {deny:403};
    const expected = https ? 'https://' + bare : 'http://' + host;
    if (https && proto !== 'https') return {deny:308,location:expected + req.url};
    const origins = req.headersDistinct.origin || [];
    const api = path.startsWith('/api/v1/') && !!h['x-api-key'];
    let decoded;
    try { decoded = decodeURIComponent(path); } catch { return {deny:403}; }
    if (/[\\%\x00-\x1f]/.test(decoded) || /(?:^|\/)\.{1,2}(?:\/|$)/.test(decoded) ||
        /^\/auth\/setup/i.test(decoded.replace(/\/{2,}/g,'/')) ||
        origins.length > 1 || (origins.length && origins[0].toLowerCase() !== expected) ||
        (!origins.length && !read && req.method !== 'OPTIONS' && !api)) return {deny:403};
    if (origins.length) h.origin = 'https://' + cfg.profile[0];
    h.host = cfg.profile[0];
    h['x-forwarded-host'] = host;
    if (!https) {
      h['x-forwarded-proto'] = 'http';
      h['x-forwarded-port'] = host.split(':')[1];
    }
    return {h,target:cfg.app,https};
  }
  if (mode === 'rss') {
    if (peer !== cfg.client || bare !== cfg.rss || proto !== 'https' || !read ||
        reserved.test(path) || h['content-length'] && h['content-length'] !== '0' || input['transfer-encoding']) return {deny:403};
    media = cover.test(path) || audio.test(path);
    if (!media && !/^\/[a-zA-Z0-9_-]+$/.test(path)) return {deny:403};
    const keys = new URLSearchParams(req.url.slice(path.length)).getAll('key');
    const signedCover = cover.test(path) && /-[a-f0-9]{64}\.jpg$/.test(path);
    if (keys.length > 1 || (!signedCover && !keys[0])) return {deny:403};
    // MinusPod validates the key or cover signature. Never inject credentials.
    for (const name of ['authorization','cookie','referer','origin','x-api-key','x-auth-token']) delete h[name];
    if (!media) for (const name of ['range','if-range','if-none-match','if-modified-since']) delete h[name];
  } else {
    if (mode !== 'web' || !cfg.web.includes(bare)) return {deny:421};
    if (proto !== 'https' || path === '/') return {deny:302,location:'https://' + bare + (path === '/' ? '/ui/' : req.url)};
  }
  h.host = h['x-forwarded-host'] = bare;
  if (!media) h['accept-encoding'] = 'identity';
  return {h,target:cfg.minus,media};
}

function handler(mode,cfg) {
  return (req,res) => {
    const internal = mode === 'rss';
    const profile = mode === 'profile';
    function fail(code) {
      if (res.headersSent) { res.destroy(); return; }
      res.writeHead(code,{'cache-control':'private, no-store','referrer-policy':'no-referrer'});
      res.end();
    }
    let r;
    try { r = route(req,mode,cfg); } catch { return fail(400); }
    if (r.deny) {
      if (r.location) res.setHeader('location',r.location);
      return fail(r.deny);
    }
    const upstream = http.request({...r.target,method:req.method,path:req.url,headers:r.h}, source => {
      const h = clean(source.headers);
      const type = (h['content-type'] || '').split(';')[0].trim().toLowerCase();
      const rewrite = !profile && !r.media && (xml.test(type) || type === 'text/html');
      const code = source.statusCode;
      if (profile) {
        if (h['set-cookie']) h['set-cookie'] = h['set-cookie'].map(v => session(v,r.https));
      } else {
        h['referrer-policy'] = 'no-referrer';
        h['x-content-type-options'] = 'nosniff';
      }
      if (internal) {
        delete h['set-cookie'];
        h['cache-control'] = 'private, no-store';
        // Never allow redirects to move an authenticated fetch to another host.
        if (code >= 300 && code < 400 && code !== 304 ||
            (code >= 200 && code < 300 && !r.media && !xml.test(type))) {
          source.destroy(); return fail(502);
        }
      }
      if (rewrite) {
        if (code === 206 || (h['content-encoding'] && h['content-encoding'] !== 'identity')) {
          source.destroy(); return fail(502);
        }
        for (const name of ['content-length','last-modified','etag','content-md5','digest','accept-ranges','content-range']) delete h[name];
      }
      res.writeHead(code,h);
      const streams = [source];
      if (rewrite) streams.push(internal ? new Links(cfg.web[0],cfg.rss) : new Links(cfg.rss,cfg.web[0]));
      pipeline(...streams,res,() => {});
    });
    upstream.setTimeout(180000,() => upstream.destroy());
    upstream.on('error',() => fail(502));
    req.on('error',() => upstream.destroy());
    res.on('close',() => { if (!res.writableFinished) upstream.destroy(); });
    req.pipe(upstream);
  };
}
function start(cfg) {
  const listeners = [];
  for (const [mode,port] of [['rss',8791],['web',8792],['profile',8793]]) {
    const server = http.createServer({requestTimeout:180000,headersTimeout:30000},handler(mode,cfg));
    server.maxConnections = 128;
    server.listen(port,cfg.bind);
    listeners.push(server);
  }
  const health = http.createServer((req,res) => {
    res.writeHead(req.url === '/health' && listeners.every(s => s.listening) ? 204 : 503);
    res.end();
  }).listen(8794,'127.0.0.1');
  process.once('SIGTERM',() => {
    for (const s of [health,...listeners]) s.close();
    setTimeout(() => process.exit(0),15000).unref();
  });
}
if (require.main === module) {
  if (process.argv[2] === '--health') {
    http.get('http://127.0.0.1:8794/health',r => process.exit(r.statusCode === 204 ? 0 : 1))
      .on('error',() => process.exit(1)).setTimeout(2000,() => process.exit(1));
  } else start(config(process.env));
}
module.exports = {Links,config,route,handler,session};
