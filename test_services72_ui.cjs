'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const now = Math.floor(Date.now()/1000);
const failure = code => ({last:now, failures:3, code, retry_at:now+3600});
const cleared = {last:now+1, failures:0, code:200, retry_at:0};

// Use the original panels, with a read-only fixture for their status requests.
async function panel(t, script, endpoint, data) {
  const dom = new JSDOM('<div id="tracking26"></div>', {runScripts:'outside-only'});
  t.after(() => dom.window.close());
  const w = dom.window, root = w.document.querySelector('div'), requests = [];
  w.state = {authenticated:true, page:'deliveries'};
  w.$ = id => w.document.getElementById(id);
  w.element = (tag, cls='', text='') => Object.assign(w.document.createElement(tag), {className:cls,textContent:text});
  w.badge = (text, cls) => w.element('span', 'badge '+cls, text);
  w.formatDate = value => new Date(value*1000).toISOString();
  w.api = async url => {requests.push(url); return structuredClone(data);};
  w.eval(fs.readFileSync(path.join(__dirname,'admin_static',script+'.js'),'utf8'));
  if (script==='services26') await w.BAservices26.open('deliveries');
  else {
    w['BA'+script](root, ()=>true);
    const details=root.querySelector('details');
    details.open=true;
    await details.ontoggle();
  }
  assert.deepEqual(requests,[endpoint]);
  const refresh = async () => {
    const btn=[...root.querySelectorAll('button')].find(x=>['Status aktualisieren','Profile neu laden'].includes(x.textContent));
    assert(!btn.disabled);
    await btn.onclick();
    assert.equal(requests.at(-1),endpoint);
    assert(!root.querySelector('.notice.error'));
  };
  t.after(()=>assert(requests.every(x=>x===endpoint)));
  return {root,refresh};
}

test('08 · Floppy-Abruf meldet trotz laufendem Tracking Fehler und erholt sich', async t=>{
  const data={enabled:true,running:true,ready:true,available:true,fetch72:failure(503)};
  const {root,refresh}=await panel(t,'services26','/api/tracking26/status',data);
  assert.equal(root.querySelector('.badge.warning').textContent,'Abruffehler');
  assert.match(root.querySelector('p.warning').textContent,/Floppy-Abruf .*3 Fehlversuche in Folge · HTTP 503/);
  data.fetch72=cleared;
  await refresh();
  assert.equal(root.querySelector('.badge.good').textContent,'Läuft');
  assert.match(root.textContent,/Floppy-Abruf .*erfolgreich/);
  assert(!root.querySelector('.warning'));
});

test('09 · Buchquellen trennen Fehlversuche, Wartefrist, Profil und Lebenszeichen', async t=>{
  const profile={enabled:true,live:true,approved_series:[]};
  const data={available:true,live_allowed:true,healthy72:true,credentials:{},
    profiles:{listenarr:profile,prowlarr:profile},endpoints:{listenarr:{},prowlarr:{}},
    search72:{listenarr:cleared,prowlarr:failure(429)}};
  const {root,refresh}=await panel(t,'bookgui30','/api/book-sources30',data);
  const pick=root.querySelector('select');
  assert.equal(pick.value,'listenarr');
  assert.match(pick.querySelector('[value=prowlarr]').textContent,/Suchfehler/);
  assert.match(root.textContent,/Letzte Suche .*erfolgreich/);
  assert(!root.querySelector('p.warning'));
  pick.value='prowlarr';
  await pick.onchange();
  assert.match(root.querySelector('p.warning').textContent,/HTTP 429 · 3 Fehlversuche in Folge · Erneut ab/);
  assert.doesNotMatch(root.textContent,/Lebenszeichen fehlt/);
  data.search72.prowlarr=cleared;
  data.healthy72=false;
  await refresh();
  assert.equal(root.querySelector('select').value,'prowlarr');
  assert.match(root.querySelector('p.warning').textContent,/Lebenszeichen fehlt/);
  assert.doesNotMatch(root.textContent,/Suchfehler|HTTP 429|Erneut ab/);
  data.healthy72=true;
  await refresh();
  assert(!root.querySelector('p.warning'));
});

test('10 · Lidarr zeigt Suchfehler auch bei positivem Vergleich und aktivem Dienst', async t=>{
  const data={mode:'live',available:true,healthy:true,comparison:{state:'match'},
    config:{enabled:true},credentials:{},search72:failure(503)};
  const {root,refresh}=await panel(t,'lidarr29','/api/lidarr29/state',data);
  assert.match(root.textContent,/ModulBitte prüfenParallelvergleichÜbereinstimmung/);
  assert.match(root.querySelector('p.warning').textContent,/HTTP 503 · 3 Fehlversuche in Folge · Erneut ab/);
  data.search72.retry_at=now-1;
  await refresh();
  assert.match(root.querySelector('p.warning').textContent,/HTTP 503/);
  assert.doesNotMatch(root.textContent,/Erneut ab/);
  data.search72=cleared;
  await refresh();
  assert.match(root.textContent,/ModulBereit/);
  assert.match(root.textContent,/Letzte Quellensuche .*erfolgreich/);
  assert(!root.querySelector('p.warning'));
});
