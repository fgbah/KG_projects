'use strict';
/* Render smoke test: loads the real index.html and app.js in jsdom against web/data and visits every route.
   Skipped unless jsdom is installed (npm install --no-save jsdom). */
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

let JSDOM, VirtualConsole;
try { ({ JSDOM, VirtualConsole } = require('jsdom')); } catch (e) { /* optional dependency */ }

const WEB = path.resolve(__dirname, '..');
const hasData = fs.existsSync(path.join(WEB, 'data', 'matches.json'));

async function load(hash) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.stack || e)));
  vc.on('error', (e) => errors.push(String(e)));
  const html = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8');
  const dom = new JSDOM(html, {
    url: 'http://localhost/' + (hash ? '#' + hash : ''), runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc,
  });
  const w = dom.window;
  w.fetch = (u) => {
    const f = path.join(WEB, u);
    return Promise.resolve({ ok: fs.existsSync(f), status: fs.existsSync(f) ? 200 : 404, json: () => Promise.resolve(JSON.parse(fs.readFileSync(f, 'utf8'))) });
  };
  w.scrollTo = () => {};
  w.eval(fs.readFileSync(path.join(WEB, 'js/logic.js'), 'utf8'));
  w.eval(fs.readFileSync(path.join(WEB, 'js/app.js'), 'utf8'));
  for (let i = 0; i < 50 && !w.document.documentElement.dataset.ready; i++) await new Promise((r) => setTimeout(r, 20));
  return { w, errors };
}

const skip = !JSDOM || !hasData;
const opts = { skip: skip ? 'jsdom or web/data missing' : false };

test('summary page renders totals, period banner and freshness', opts, async () => {
  const { w, errors } = await load('/');
  const d = w.document;
  assert.deepStrictEqual(errors, []);
  assert.ok(d.querySelectorAll('.prow').length > 5, 'player rows');
  assert.match(d.querySelector('.period-kind').textContent, /Calendar year/);
  assert.match(d.querySelector('.period-title').textContent, /year to date/);
  assert.ok(d.querySelector('#fresh').textContent.length > 3);
  assert.ok(d.querySelector('.prow a[href^="#/player/"]'));
});

test('season basis shows a season banner', opts, async () => {
  const { w, errors } = await load('/?basis=season&period=2025-26');
  assert.deepStrictEqual(errors, []);
  assert.match(w.document.querySelector('.period-kind').textContent, /Season/);
  assert.match(w.document.querySelector('.period-title').textContent, /2025-26/);
});

test('every route renders without errors', opts, async () => {
  const matches = JSON.parse(fs.readFileSync(path.join(WEB, 'data/matches.json'), 'utf8'));
  const withAward = matches.find((m) => m.award.status === 'verified');
  const disputed = matches.find((m) => m.award.status === 'disputed');
  const routes = ['/', '/matches', '/matches?status=abandoned', '/matches?v=disputed&page=2', '/competitions', '/competition/premier-league',
    '/competition/europa-league', '/about', `/match/${withAward.id}`, `/match/${disputed.id}`, `/player/${withAward.award.slug}`,
    '/match/nope', '/player/nope', '/nonsense', '/?comp=la-liga&q=zzzz'];
  for (const r of routes) {
    const { w, errors } = await load(r);
    assert.deepStrictEqual(errors, [], `errors on ${r}`);
    assert.ok(w.document.querySelector('#main').textContent.trim().length > 20, `empty page ${r}`);
    assert.ok(!w.document.querySelector('.err'), `error box on ${r}`);
  }
});

test('demo banner, source links and verification badges are visible; unsafe links are not rendered', opts, async () => {
  const { w } = await load('/matches');
  const d = w.document;
  assert.match(d.querySelector('#banners').textContent, /Demo data/);
  assert.ok(d.querySelectorAll('.badge-verified').length > 0);
  assert.ok(d.querySelectorAll('.mrow .src a[href^="https://"]').length > 0);
  const bad = [...d.querySelectorAll('a')].filter((a) => /^javascript:/i.test(a.getAttribute('href') || ''));
  assert.strictEqual(bad.length, 0);
});

test('dispute page shows both conflicting sources', opts, async () => {
  const matches = JSON.parse(fs.readFileSync(path.join(WEB, 'data/matches.json'), 'utf8'));
  const disputed = matches.find((m) => m.award.status === 'disputed');
  const { w } = await load(`/match/${disputed.id}`);
  const d = w.document;
  assert.ok(d.querySelector('.conflict'));
  assert.ok(d.querySelectorAll('table tbody tr').length >= 2);
});
