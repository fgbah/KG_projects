'use strict';
const test = require('node:test');
const assert = require('node:assert');
const L = require('../js/logic.js');

const m = (id, date, season, comp, home, away, status, award) => ({
  id, date, season, competition: comp, home, away, status,
  award: Object.assign({ status: 'none', player: null, slug: null, team: null }, award),
  reports: [],
});
const win = (name, status = 'verified') => ({ status, player: name, slug: L.norm(name).replace(/ /g, '-') });

const data = [
  // January to May 2026 belongs to season 2025-26 but calendar year 2026.
  m('1', '2026-02-01', '2025-26', 'pl', 'A', 'B', 'finished', win('Ann Ace')),
  m('2', '2026-03-01', '2025-26', 'pl', 'A', 'C', 'finished', win('Ann Ace')),
  m('3', '2025-11-01', '2025-26', 'pl', 'B', 'C', 'finished', win('Ann Ace')),
  m('4', '2026-09-01', '2026-27', 'pl', 'B', 'A', 'finished', win('Bo Best')),
  m('5', '2026-09-08', '2026-27', 'pl', 'C', 'A', 'finished', win('Cy Cool', 'unverified')),
  m('6', '2026-09-15', '2026-27', 'pl', 'C', 'B', 'finished', { status: 'disputed', conflicts: [] }),
  m('7', '2026-09-22', '2026-27', 'pl', 'A', 'B', 'abandoned', { status: 'not_applicable' }),
  m('8', '2026-09-29', '2026-27', 'pl', 'A', 'C', 'finished', { status: 'none' }),
  m('9', '2026-10-06', '2026-27', 'pl', 'A', 'C', 'finished', win('Ann Ace')),
];

test('calendar-year and season totals differ for the same player', () => {
  const cal = L.aggregate(L.filterMatches(data, { year: '2026' }), false).find((r) => r.name === 'Ann Ace');
  const sea = L.aggregate(L.filterMatches(data, { season: '2025-26' }), false).find((r) => r.name === 'Ann Ace');
  assert.strictEqual(cal.count, 3);   // Feb, Mar (2025-26) + Oct (2026-27)
  assert.strictEqual(sea.count, 3);   // Nov 2025, Feb, Mar 2026
  const y2025 = L.aggregate(L.filterMatches(data, { year: '2025' }), false)[0];
  assert.strictEqual(y2025.count, 1);
});

test('only verified awards count by default; unverified is opt-in; disputed never', () => {
  const names = (unv) => L.aggregate(data, unv).map((r) => r.name);
  assert.ok(!names(false).includes('Cy Cool'));
  assert.ok(names(true).includes('Cy Cool'));
  const t = L.tally(data, true);
  assert.strictEqual(t.disputed, 1);
  assert.strictEqual(t.notPlayed, 1);       // the abandoned match
  assert.strictEqual(t.counted, 6);
  const dispute = data.find((x) => x.id === '6');
  assert.strictEqual(L.counts(dispute, true), false);
});

test('abandoned matches never count even if an award is attached', () => {
  const x = m('x', '2026-01-01', '2025-26', 'pl', 'A', 'B', 'abandoned', win('Zed Zero'));
  assert.strictEqual(L.counts(x, true), false);
});

test('ranking uses competition ranking for ties', () => {
  const rows = L.aggregate(data, true);
  assert.deepStrictEqual(rows.map((r) => [r.name, r.rank]), [['Ann Ace', 1], ['Bo Best', 2], ['Cy Cool', 2]]);
});

test('team filter matches home or away; player filter matches by substring', () => {
  assert.strictEqual(L.filterMatches(data, { team: 'C' }).length, 6);
  assert.strictEqual(L.filterMatches(data, { player: 'ann' }).length, 4);
  assert.strictEqual(L.filterMatches(data, { player: 'ANN ace', year: '2025' }).length, 1);
});

test('player profile keeps year and season splits separate', () => {
  const p = L.playerProfile(data, 'ann-ace', false);
  assert.strictEqual(p.total, 4);
  assert.deepStrictEqual(p.byYear.map((y) => [y.key, y.count]), [['2026', 3], ['2025', 1]]);
  assert.deepStrictEqual(p.bySeason.map((s) => [s.key, s.count]), [['pl|2026-27', 1], ['pl|2025-26', 3]]);
});

test('period descriptions say which kind of total they are', () => {
  const cal = L.describePeriod('calendar', '2026', data, '2026-10-20T12:00:00Z');
  assert.match(cal.title, /year to date/);
  assert.deepStrictEqual(cal.range, ['2026-01-01', '2026-10-20']);
  assert.deepStrictEqual(cal.extra, ['2026-27', '2025-26']);
  const past = L.describePeriod('calendar', '2025', data, '2026-10-20T12:00:00Z');
  assert.deepStrictEqual(past.range, ['2025-01-01', '2025-12-31']);
  const sea = L.describePeriod('season', '2025-26', data, '2026-10-20T12:00:00Z');
  assert.strictEqual(sea.kind, 'Season');
  assert.deepStrictEqual(sea.extra, ['2025', '2026']);
});

test('freshness states', () => {
  const now = Date.parse('2026-10-20T12:00:00Z');
  assert.strictEqual(L.freshness({ last_success: null }, now).state, 'never');
  assert.strictEqual(L.freshness({ last_success: '2026-10-20T09:00:00Z', stale_after_hours: 36 }, now).state, 'fresh');
  assert.strictEqual(L.freshness({ last_success: '2026-10-18T09:00:00Z', stale_after_hours: 36 }, now).state, 'stale');
  assert.strictEqual(L.humanAge(0.2), '12 min ago');
});

test('only http(s) links are allowed', () => {
  assert.strictEqual(L.safeUrl('https://a.example/x'), 'https://a.example/x');
  assert.strictEqual(L.safeUrl('javascript:alert(1)'), null);
  assert.strictEqual(L.safeUrl('data:text/html,hi'), null);
});
