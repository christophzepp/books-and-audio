/* Offline DOM contract test, including the entry point when music imports are off. */
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

class Element {
  constructor(tag, text='') {
    Object.assign(this, {tag, textContent:text, children:[], value:'', isConnected:true});
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this[name] = value; }
  reportValidity() { return true; }
  querySelectorAll(selector) {
    return this.children.flatMap(e => [
      ...(selector.split(',').includes(e.tag) ? [e] : []),
      ...e.querySelectorAll(selector)
    ]);
  }
  find(tag, text) {
    const match = this.querySelectorAll(tag).find(e => e.textContent === text);
    assert.ok(match, tag + ' ' + text);
    return match;
  }
}
global.document = {
  createElement:tag => new Element(tag),
  createTextNode:text => new Element('text', text)
};
global.window = {};
require('./admin_static/lidarr29.js');
require('./admin_static/music22.js');
const config = {
  enabled:true, lidarr_url:'http://lidarr:8686', tidarr_url:'http://tidarr:8484', sab_url:'http://sabnzbd:8080',
  country:'DE', cooldown_hours:24, workers:2, interval:1800
};
const state = {
  revision:9, available:true, healthy:true, mode:'shadow', config,
  credentials:{lidarr_key:true, tidarr_key:true, sab_key:false}, ports:{indexer:8980, sab:8981, tidarr:8982},
  comparison:null, counts:{ok:7}
};
const submit = form => form.onsubmit({preventDefault() {}});

async function setup(response=state) {
  const calls = [];
  global.api = async (url, body) => {
    calls.push({url, body});
    return response;
  };
  const root = new Element('main');
  await window.BAmusic22(root, async action => {
    assert.equal(action, 'status');
    return {config:{enabled:false}, pending:0};
  });
  const panel = root.children.find(el => el.children[0]?.textContent === 'Lidarr-Quellen');
  assert.ok(panel);
  assert.equal(calls.length, 0);
  panel.open = true;
  await panel.ontoggle();
  assert.deepEqual(calls, [{url:'/api/lidarr29/state', body:{}}]);
  return {
    calls, panel, form:panel.querySelectorAll('form')[0],
    refresh:panel.find('button', 'Status aktualisieren'),
    compare:panel.find('button', 'Parallelvergleich starten')
  };
}

test('Music page includes the Lidarr module in the Docker image', () => {
  const read = file => fs.readFileSync(path.join(__dirname, file), 'utf8');
  assert.match(read('admin_static/index.html'), /src="\/lidarr29\.js" defer.*src="\/music22\.js" defer/);
  assert.match(read('.dockerignore'), /^!admin_static\/lidarr29\.js$/m);
});

test('Read-only comparison is separate from saving and cannot be queued twice', async () => {
  const response = {...state};
  const {calls, panel, compare, refresh} = await setup(response);
  panel.find('dd', 'Parallelbetrieb');
  panel.find('dd', '7');
  assert.equal(compare.disabled, false);
  response.comparison = {state:'queued', at:600, checks:[]};
  await compare.onclick();
  await compare.onclick();
  assert.equal(compare.disabled, true);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], {url:'/api/lidarr29/compare', body:{revision:9}});
  panel.find('dd', 'Vorgemerkt');
  response.comparison = {state:'different', at:700, checks:[{name:'Indexer', passed:false, detail:'<img src=x>'}]};
  await refresh.onclick();
  panel.find('dd', 'Abweichungen');
  panel.find('span', 'Prüfung nötig');
  panel.find('p', '<img src=x>');
  assert.equal(panel.querySelectorAll('img').length, 0);
  assert.equal(compare.disabled, false);
  assert.deepEqual(calls[2], {url:'/api/lidarr29/state', body:{}});
  response.comparison = {state:'match', at:900, checks:[]};
  await refresh.onclick();
  panel.find('dd', 'Übereinstimmung');
  assert.ok(panel.querySelectorAll('p').some(p => p.textContent.includes('unabhängiger Vergleich auf dem Server')));
  assert.deepEqual(calls.slice(3), [{url:'/api/lidarr29/state', body:{}}]);
});

test('Changed origins require their own key and only explicit new keys are submitted', async () => {
  const {calls, form, compare, refresh, panel} = await setup();
  const keys = form.querySelectorAll('input').filter(i => i.type === 'password');
  assert.equal(keys.length, 3);
  assert.ok(keys.every(i => !i.value && i.autocomplete === 'new-password' && !i.name));
  form.find('label', 'Tidarr-Ländercode').children[0].value = 'at';
  form.find('label', 'Lidarr-URL').children[0].value = 'http://alternate:8686';
  const interval = form.find('label', 'Vergleichsintervall in Sekunden').children[0];
  interval.value = '10';
  form.oninput();
  assert.equal(compare.disabled, true);
  await submit(form);
  panel.find('p', 'Wähle 0 oder mindestens 300 Sekunden.');
  interval.value = '0';
  await submit(form);
  panel.find('p', 'Bitte gib den API-Schlüssel für Lidarr ein.');
  global.confirmation = async () => false;
  await refresh.onclick();
  assert.equal(calls.length, 1);
  keys[0].value = 'example-new-key';
  await submit(form);
  assert.deepEqual(calls[1], {url:'/api/lidarr29/save', body:{
    revision:9, config:{...config, lidarr_url:'http://alternate:8686', country:'AT', interval:0},
    secrets:{lidarr_key:'example-new-key', tidarr_key:'', sab_key:''}
  }});
  assert.ok(panel.querySelectorAll('input').every(i => i.type !== 'password' || !i.value));
});

test('SABnzbd comparison key follows its origin and original audio settings are respected', async () => {
  const {calls, panel, form} = await setup({...state, credentials:{...state.credentials, sab_key:true}});
  const cooldown = form.find('label', 'Wiederholungssperre in Stunden').children[0];
  assert.equal(cooldown.min, 0);
  assert.equal(cooldown.max, 168);
  assert.equal(form.find('label', 'Parallele Audioprüfungen').children[0].value, 2);
  cooldown.value = '0';
  form.find('label', 'SABnzbd-URL').children[0].value = 'http://alternate:8080';
  await submit(form);
  panel.find('p', 'Bitte gib den API-Schlüssel für SABnzbd ein.');
  assert.equal(calls.length, 1);
  form.find('label', 'SABnzbd-API-Schlüssel (optional)').children[0].value = 'example-sab-key';
  await submit(form);
  assert.deepEqual(calls[1], {url:'/api/lidarr29/save', body:{
    revision:9, config:{...config, sab_url:'http://alternate:8080', cooldown_hours:0},
    secrets:{lidarr_key:'', tidarr_key:'', sab_key:'example-sab-key'}
  }});
});

test('Missing host profile permits preparation, never activation', async () => {
  const {form, compare, calls} = await setup({...state, available:false, mode:'off', credentials:{}});
  assert.equal(compare.disabled, true);
  assert.equal(form.querySelectorAll('input')[0].disabled, true);
  await submit(form);
  assert.deepEqual(calls[1].body.config, {...config, enabled:false});
});

test('Live mode is read-only, including comparison', async () => {
  const {form, panel, compare, calls} = await setup({...state, mode:'live'});
  panel.find('dd', 'Livebetrieb');
  assert.equal(compare.disabled, true);
  await compare.onclick();
  assert.ok(form.querySelectorAll('input').every(i => i.disabled));
  assert.equal(form.querySelectorAll('button').length, 0);
  assert.equal(form.onsubmit, undefined);
  assert.equal(calls.length, 1);
});

test('Live tuning separates active and pending values and only stages the three settings', async () => {
  const tuning = {revision:3, country:'AT', workers:4, cooldown_hours:12, pending:true};
  const response = {...state, mode:'live', tuning};
  const {form, panel, compare, calls} = await setup(response);
  panel.find('h3', 'Aktive Einstellungen');
  panel.find('h3', 'Für den nächsten Neustart vorgemerkt');
  const metrics = panel.querySelectorAll('dd').map(el => el.textContent);
  assert.deepEqual(metrics.slice(3, 9), ['DE', '2', '24', 'AT', '4', '12']);
  const field = label => form.find('label', label).children[0];
  const country = field('Tidarr-Ländercode');
  const workers = field('Parallele Audioprüfungen');
  const cooldown = field('Wiederholungssperre in Stunden');
  assert.deepEqual(form.querySelectorAll('input').filter(i => !i.disabled), [country, workers, cooldown]);
  assert.deepEqual([country.value, workers.value, cooldown.value], ['AT', 4, 12]);
  assert.equal(compare.disabled, true);
  assert.equal(form.find('button', 'Für nächsten Neustart vormerken').type, 'submit');
  country.value = 'ch';
  workers.value = '1';
  cooldown.value = '0';
  field('Lidarr-URL').value = 'http://should-not-submit:8686';
  field('Lidarr-API-Schlüssel').value = 'should-not-submit';
  form.oninput();
  await compare.onclick();
  response.tuning = {revision:4, country:'CH', workers:1, cooldown_hours:0, pending:true};
  await submit(form);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], {url:'/api/lidarr29/tune', body:{revision:9,
    tuning:{revision:3, country:'CH', workers:1, cooldown_hours:0}}});
  panel.find('p', 'Änderungen für den nächsten Neustart vorgemerkt.');
  assert.deepEqual(panel.querySelectorAll('dd').map(el => el.textContent).slice(3, 9),
    ['DE', '2', '24', 'CH', '1', '0']);
  assert.equal(compare.disabled, true);
});

test('Live tuning preserves unsaved input on conflicts and supports clearing pending changes', async () => {
  const tuning = {revision:1, country:'CH', workers:2, cooldown_hours:24, pending:true};
  const response = {...state, mode:'live', tuning};
  const {form, panel, calls, compare, refresh} = await setup(response);
  panel.find('h3', 'Für den nächsten Neustart vorgemerkt');
  const country = form.find('label', 'Tidarr-Ländercode').children[0];
  country.value = 'at';
  form.oninput();
  global.confirmation = async () => false;
  await refresh.onclick();
  assert.equal(calls.length, 1);
  const api = global.api;
  global.api = async () => { throw new Error('Das Profil hat sich geändert.'); };
  await submit(form);
  panel.find('p', 'Das Profil hat sich geändert.');
  assert.equal(country.value, 'at');
  assert.equal(compare.disabled, true);
  assert.equal(form.querySelectorAll('input').filter(i => !i.disabled).length, 3);
  global.api = api;
  country.value = 'DE';
  response.tuning = {...tuning, country:'DE', revision:2, pending:false};
  await submit(form);
  panel.find('p', 'Für den nächsten Neustart sind keine Änderungen vorgemerkt.');
  panel.find('p', 'Die Einstellungen entsprechen dem aktiven Stand.');
  assert.deepEqual(calls[1], {url:'/api/lidarr29/tune', body:{revision:9,
    tuning:{revision:1, country:'DE', workers:2, cooldown_hours:24}}});
});

test('Detached panel ignores stale responses and errors can be retried', async () => {
  const {refresh, panel} = await setup();
  global.api = async () => { throw new Error('Status nicht verfügbar'); };
  await refresh.onclick();
  panel.find('p', 'Status nicht verfügbar');
  assert.equal(refresh.disabled, false);
  global.api = async () => ({...state, mode:'live'});
  const result = refresh.onclick();
  panel.isConnected = false;
  await result;
  panel.find('dd', 'Parallelbetrieb');
});
