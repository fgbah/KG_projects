/* Man of the Match Ledger: single-page app over three static JSON files.
   All text from data is inserted through esc(); links only if http(s). */
(function () {
  'use strict';
  const L = window.MotmLogic;
  const PAGE_SIZE = 40;
  const S = { meta: null, comps: [], matches: [], compById: {}, matchById: {}, opts: null };

  /* ---------- helpers ---------- */
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ESC[c]);
  const $ = (sel, root) => (root || document).querySelector(sel);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;

  function fmtDate(iso) {
    if (!iso) return 'Date to be set';
    return new Date(iso.slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  }
  function fmtStamp(iso) {
    if (!iso) return 'never';
    return new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short' });
  }
  const comp = (id) => S.compById[id] || { id, name: id, short: id };

  function parseHash() {
    const raw = location.hash.replace(/^#/, '') || '/';
    const [path, qs] = raw.split('?');
    return { parts: path.split('/').filter(Boolean).map(decodeURIComponent), params: Object.fromEntries(new URLSearchParams(qs || '')) };
  }
  function href(path, params) {
    const q = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => { if (v !== '' && v != null && v !== false) q.set(k, v === true ? '1' : v); });
    const s = q.toString();
    return '#' + path + (s ? '?' + s : '');
  }

  /* ---------- small components ---------- */
  const ICON = { verified: '✓', unverified: '?', disputed: '!', none: '–', not_applicable: '–' };
  function badge(status) {
    return `<span class="badge badge-${esc(status)}"><span class="ico" aria-hidden="true">${ICON[status] || '–'}</span>${esc(L.STATUS_LABEL[status] || status)}</span>`;
  }
  const demoBadge = (m) => (m.demo ? ' <span class="badge badge-demo">Demo data</span>' : '');
  const card = (n, cls) => `<span class="acard ${cls || ''}" aria-label="${n} awards">${n}</span>`;

  function sourceLinks(m, max) {
    const reps = (m.reports || []).filter((r) => L.safeUrl(r.url));
    if (!reps.length) return '<span class="muted">No source yet</span>';
    const shown = reps.slice(0, max || 2).map((r) =>
      `<a href="${esc(L.safeUrl(r.url))}" target="_blank" rel="noopener noreferrer">${esc(r.source)}<span class="vh"> (opens source)</span></a>`);
    const more = reps.length > shown.length ? ` <a href="${href('/match/' + m.id)}">+${reps.length - shown.length} more</a>` : '';
    return shown.join(', ') + more;
  }

  function scoreText(m) {
    if (m.status === 'finished' && m.home_score != null) return `${m.home_score}–${m.away_score}${m.score_detail ? ' ' + esc(m.score_detail) : ''}`;
    return L.MATCH_STATUS_LABEL[m.status] || m.status;
  }

  function fixtureHtml(m) {
    return `<span class="fixture"><a href="${href('/match/' + m.id)}">${esc(m.home)} <span class="score num">${scoreText(m)}</span> ${esc(m.away)}</a></span>`;
  }

  function matchRow(m, inPlayer) {
    const c = comp(m.competition);
    const winner = m.award.player
      ? `<span class="winner">${m.award.slug ? `<a href="${href('/player/' + m.award.slug)}">${esc(m.award.player)}</a>` : esc(m.award.player)}</span> <span class="award-name">${esc(m.award.award_name || '')}</span>`
      : `<span class="muted">${esc(m.award.status === 'disputed' ? 'Sources disagree' : L.STATUS_LABEL[m.award.status] || '')}</span>`;
    const note = m.status !== 'finished' ? `<div class="mrow-sub">${esc(L.MATCH_STATUS_LABEL[m.status] || m.status)}: no award is counted.</div>` : '';
    return `<li class="mrow ${inPlayer ? 'mrow-in-player' : ''}">
      <span class="mdate num">${esc(fmtDate(m.date))}</span>
      <div>${fixtureHtml(m)}<div class="mcomp">${esc(c.name)} · ${esc(m.season)}${demoBadge(m)}</div></div>
      ${inPlayer ? '' : `<div>${winner}</div>`}
      <div class="mright">${badge(m.award.status)}<span class="src">${sourceLinks(m, 1)}</span></div>
      ${note}
    </li>`;
  }

  function select(name, label, options, value, allLabel) {
    const opts = (allLabel != null ? [{ value: '', label: allLabel }] : []).concat(options);
    return `<div class="field"><label for="f-${name}">${esc(label)}</label><select id="f-${name}" name="${name}">${
      opts.map((o) => `<option value="${esc(o.value)}"${String(o.value) === String(value || '') ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select></div>`;
  }
  const searchBox = (value) => `<div class="field"><label for="f-q">Player</label><input id="f-q" name="q" type="search" placeholder="Search by name" value="${esc(value || '')}" autocomplete="off"></div>`;
  const checkBox = (name, label, on) => `<label class="check"><input type="checkbox" name="${name}" value="1"${on ? ' checked' : ''}>${esc(label)}</label>`;
  const compOptions = () => S.comps.filter((c) => S.matches.some((m) => m.competition === c.id)).map((c) => ({ value: c.id, label: c.name }));
  const listOptions = (arr) => arr.map((v) => ({ value: v, label: v }));

  /* ---------- pages ---------- */
  function pageSummary(p) {
    if (!S.matches.length) {
      return { title: 'Totals', html: '<h1>Man of the Match totals</h1><div class="empty sect"><p>No matches have been collected yet.</p><p class="small">Run an update (<code>make update</code>) or load the demo data (<code>make demo</code>).</p></div>' };
    }
    const basis = p.basis === 'season' ? 'season' : 'calendar';
    const curYear = (S.meta.generated_at || '').slice(0, 4);
    const periods = basis === 'season' ? S.opts.seasons : S.opts.years;
    const period = periods.includes(p.period) ? p.period : (basis === 'calendar' && periods.includes(curYear) ? curYear : periods[0]);
    const unv = p.unv === '1';
    const f = { comp: p.comp, team: p.team, player: p.q };
    f[basis === 'season' ? 'season' : 'year'] = period;
    const scoped = L.filterMatches(S.matches, f);
    const rows = L.aggregate(scoped, unv);
    const t = L.tally(scoped, unv);
    const info = L.describePeriod(basis, period, S.matches.filter((m) => !p.comp || m.competition === p.comp), S.meta.generated_at);
    const filtersHtml = `<form class="filters" data-route="/" role="search" aria-label="Filter totals">
      <div class="field"><span class="lab" id="lab-basis">Totals by</span><div class="seg" role="radiogroup" aria-labelledby="lab-basis">
        <input type="radio" name="basis" id="b-cal" value="calendar"${basis === 'calendar' ? ' checked' : ''}><label for="b-cal">Calendar year</label>
        <input type="radio" name="basis" id="b-sea" value="season"${basis === 'season' ? ' checked' : ''}><label for="b-sea">Season</label></div></div>
      ${select('period', basis === 'season' ? 'Season' : 'Year', listOptions(periods), period)}
      ${select('comp', 'Competition', compOptions(), p.comp, 'All competitions')}
      ${select('team', 'Team (matches involving)', listOptions(S.opts.teams), p.team, 'All teams')}
      ${searchBox(p.q)}
      <div class="filters-wide">${checkBox('unv', 'Include unverified awards in totals', unv)}<a class="btn" href="#/">Reset filters</a></div>
    </form>`;
    const range = info.range ? `${fmtDate(info.range[0])} to ${fmtDate(info.range[1])}` : 'no finished matches yet';
    const crossing = info.kind === 'Calendar year'
      ? (info.extra.length ? ` Spans seasons ${info.extra.join(' and ')}.` : '')
      : '';
    const periodHtml = `<div class="period ${basis === 'season' ? 'period-season' : 'period-cal'}">
      <span class="period-kind">${esc(info.kind)}</span><span class="period-title">${esc(info.title)}</span>
      <p class="period-text">${esc(info.text)} Covers ${esc(range)}.${esc(crossing)}</p></div>`;
    const stats = `<ul class="stats">
      <li><strong class="num">${t.counted}</strong>awards counted</li>
      <li><strong class="num">${t.finished}</strong>finished matches</li>
      ${t.unverified && !unv ? `<li><strong class="num">${t.unverified}</strong>unverified, not counted</li>` : ''}
      ${t.disputed ? `<li><strong class="num">${t.disputed}</strong>disputed, not counted</li>` : ''}
      ${t.none ? `<li><strong class="num">${t.none}</strong>with no award found</li>` : ''}
      ${t.notPlayed ? `<li><strong class="num">${t.notPlayed}</strong>postponed, abandoned or upcoming</li>` : ''}</ul>`;
    const list = rows.length ? `<ol class="plist">${rows.map((r) => playerRow(r)).join('')}</ol>`
      : `<div class="empty"><p>No awards counted for these filters.</p><p class="small">${t.unverified && !unv ? 'Some awards are unverified; tick “Include unverified awards” to see them. ' : ''}Try a different year or clear the team and player filters.</p></div>`;
    return { title: 'Totals', html: `<h1>Man of the Match totals</h1>
      <p class="lede">Who has won the official player-of-the-match award, counted only where a source can be checked.</p>
      ${filtersHtml}${periodHtml}${stats}${list}` };
  }

  function playerRow(r) {
    const comps = r.comps.map((c) => comp(c).short).join(', ');
    const teams = r.teams.length ? r.teams.join(', ') + ' · ' : '';
    const split = r.unverified ? `${r.verified} verified, ${r.unverified} unverified` : `${r.verified} verified`;
    return `<li><details class="prow"><summary>
      <span class="rank num">${r.rank}</span>
      <span><span class="pname"><a href="${href('/player/' + r.slug)}">${esc(r.name)}</a></span><br><span class="pmeta"><span class="chev" aria-hidden="true">▸</span>${esc(teams)}${esc(comps)} · show ${plural(r.count, 'match', 'matches')}</span></span>
      <span class="split">${esc(split)}</span>${card(r.count)}</summary>
      <div class="prow-body"><ul class="mlist">${r.matches.map((m) => matchRow(m, false)).join('')}</ul></div></details></li>`;
  }

  function pageMatches(p) {
    const f = { year: p.year, season: p.season, comp: p.comp, team: p.team, player: p.q, verification: p.v };
    const statusSel = p.status || 'played';
    let list = L.filterMatches(S.matches, f);
    if (statusSel === 'played') list = list.filter((m) => m.status !== 'scheduled');
    else if (statusSel !== 'all') list = list.filter((m) => m.status === statusSel);
    const page = Math.max(1, parseInt(p.page || '1', 10) || 1);
    const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    const cur = Math.min(page, pages);
    const slice = list.slice((cur - 1) * PAGE_SIZE, cur * PAGE_SIZE);
    const statusOpts = [
      { value: 'played', label: 'Played or disrupted (default)' }, { value: 'finished', label: 'Full time only' },
      { value: 'postponed', label: 'Postponed' }, { value: 'abandoned', label: 'Abandoned' },
      { value: 'suspended', label: 'Suspended' }, { value: 'cancelled', label: 'Cancelled' },
      { value: 'scheduled', label: 'Upcoming' }, { value: 'all', label: 'Everything' }];
    const verOpts = ['verified', 'unverified', 'disputed', 'none'].map((v) => ({ value: v, label: L.STATUS_LABEL[v] }));
    const keep = { year: p.year, season: p.season, comp: p.comp, team: p.team, q: p.q, status: p.status, v: p.v };
    const pager = pages > 1 ? `<nav class="pager" aria-label="Pages">
      ${cur > 1 ? `<a class="btn" href="${href('/matches', { ...keep, page: cur - 1 })}">Previous</a>` : '<span></span>'}
      <span class="muted">Page ${cur} of ${pages}</span>
      ${cur < pages ? `<a class="btn" href="${href('/matches', { ...keep, page: cur + 1 })}">Next</a>` : '<span></span>'}</nav>` : '';
    return { title: 'Matches', html: `<h1>Matches</h1>
      <p class="lede">Every collected match with its award, how well it is verified, and where the claim comes from.</p>
      <form class="filters" data-route="/matches" role="search" aria-label="Filter matches">
        ${select('year', 'Calendar year', listOptions(S.opts.years), p.year, 'Any year')}
        ${select('season', 'Season', listOptions(S.opts.seasons), p.season, 'Any season')}
        ${select('comp', 'Competition', compOptions(), p.comp, 'All competitions')}
        ${select('team', 'Team', listOptions(S.opts.teams), p.team, 'All teams')}
        ${searchBox(p.q)}
        ${select('status', 'Match status', statusOpts, statusSel)}
        ${select('v', 'Verification', verOpts, p.v, 'Any')}
        <div class="filters-wide"><span class="muted small">${plural(list.length, 'match', 'matches')}</span><a class="btn" href="#/matches">Reset filters</a></div>
      </form>
      ${slice.length ? `<ul class="mlist">${slice.map((m) => matchRow(m, false)).join('')}</ul>` : '<div class="empty"><p>No matches for these filters.</p></div>'}
      ${pager}` };
  }

  function pageMatch(id) {
    const m = S.matchById[id];
    if (!m) return notFound('match');
    const c = comp(m.competition);
    const reps = m.reports || [];
    const matchRatings = m.ratings || [];
    const reportRows = reps.map((r) => `<tr><td>${esc(r.source)}</td><td>${esc(L.TIER_LABEL[r.tier] || r.tier)}</td><td>${esc(r.player)}${r.team ? `<div class="small muted">${esc(r.team)}</div>` : ''}</td><td>${esc(r.award_name)}</td>
      <td class="num">${esc(fmtStamp(r.retrieved_at))}</td><td>${L.safeUrl(r.url) ? `<a href="${esc(L.safeUrl(r.url))}" target="_blank" rel="noopener noreferrer">${esc(L.sourceHost(r.url))}</a>` : '–'}</td></tr>`).join('');
    const ratingRows = matchRatings.map((r) => `<tr><td>${L.safeUrl(r.source_logo_url) ? `<a href="${esc(L.safeUrl(r.url) || '#')}" target="_blank" rel="noopener noreferrer"><img class="rating-source-logo" src="${esc(L.safeUrl(r.source_logo_url))}" alt="${esc(r.source)} logo"></a>` : ''} ${esc(r.source)}</td><td>${esc(r.player)}${r.team ? `<div class="small muted">${esc(r.team)}</div>` : ''}</td>
      <td class="num">${Number(r.rating).toFixed(2)} (${esc(r.scale_min)}–${esc(r.scale_max)})</td><td class="num">${r.minutes == null ? '–' : esc(r.minutes)}</td>
      <td>${L.safeUrl(r.url) ? `<a href="${esc(L.safeUrl(r.url))}" target="_blank" rel="noopener noreferrer">Source</a>` : '–'}</td></tr>`).join('');
    const conflicts = (m.conflicts || []).length ? `<div class="conflict"><strong>${m.award.status === 'disputed' ? 'Sources disagree.' : 'Other reports disagree with the corrected result.'}</strong>
      ${m.award.note ? esc(m.award.note) : ''}<ul>${m.conflicts.map((x) => `<li>${esc(x.source)} names ${esc(x.player)} (${esc(x.award_name)})${L.safeUrl(x.url) ? ` · <a href="${esc(L.safeUrl(x.url))}" target="_blank" rel="noopener noreferrer">${esc(L.sourceHost(x.url))}</a>` : ''}</li>`).join('')}</ul></div>` : '';
    const changes = (m.changes || []).length ? `<div class="sect"><h2>Change history</h2><div class="tablewrap"><table><thead><tr><th>When</th><th>What changed</th><th>From</th><th>To</th></tr></thead><tbody>${
      m.changes.map((x) => `<tr><td class="num">${esc(fmtStamp(x.at))}</td><td>${esc(x.what)}${x.reason ? `<div class="small muted">${esc(x.reason)}</div>` : ''}</td><td>${esc(x.old == null ? '–' : x.old)}</td><td>${esc(x.new == null ? '–' : x.new)}</td></tr>`).join('')}</tbody></table></div></div>` : '';
    const winner = m.award.player
      ? `<a href="${href('/player/' + m.award.slug)}">${esc(m.award.player)}</a>${m.award.team ? ` <span class="muted">(${esc(m.award.team)})</span>` : ''}`
      : '<span class="muted">No winner is recorded</span>';
    const html = `<p class="crumbs"><a href="#/matches">Matches</a> / <a href="${href('/competition/' + c.id)}">${esc(c.name)}</a></p>
      <h1>${esc(m.home)} <span class="num">${scoreText(m)}</span> ${esc(m.away)}</h1>
      <p class="lede">${esc(c.name)} · season ${esc(m.season)} · ${esc(fmtDate(m.date))}${demoBadge(m)}</p>
      <div class="box sect"><div class="phead">${m.award.player ? card(1, 'acard-lg') : ''}<div>
        <h2>${m.award.player ? 'Award winner' : 'Award'}</h2><p style="margin:0">${winner}</p>
        <p class="small muted" style="margin:0.3rem 0 0">${m.award.award_name ? `Called “${esc(m.award.award_name)}” by the source. ` : ''}${badge(m.award.status)}
        ${(m.award.verified_by || []).length ? ` Confirmed by ${esc(m.award.verified_by.join(', '))}.` : ''}</p></div></div>
        ${m.award.status !== 'disputed' && m.award.note ? `<p class="small" style="margin-top:0.7rem">${esc(m.award.note)}</p>` : ''}</div>
      ${conflicts}
      <div class="sect"><h2>Sources</h2>${reps.length ? `<div class="tablewrap"><table><thead><tr><th>Source</th><th>Type</th><th>Player</th><th>Award name</th><th>Retrieved</th><th>Link</th></tr></thead><tbody>${reportRows}</tbody></table></div>`
        : '<div class="empty">No source has reported an award for this match yet.</div>'}</div>
      <div class="sect"><h2>Player ratings</h2><p class="sect-note">Ratings are shown separately for each provider because their scales and methods differ.</p>
        ${matchRatings.length ? `<div class="tablewrap"><table><thead><tr><th>Source</th><th>Player</th><th>Rating</th><th>Minutes</th><th>Link</th></tr></thead><tbody>${ratingRows}</tbody></table></div>`
          : '<div class="empty">No player ratings have been imported for this match.</div>'}</div>
      <div class="sect"><h2>Match record</h2><dl class="kv"><dt>Status</dt><dd>${esc(L.MATCH_STATUS_LABEL[m.status] || m.status)}</dd>
        <dt>Fixture and score from</dt><dd>${esc(m.fixture_source || 'unknown')}</dd><dt>Record updated</dt><dd>${esc(fmtStamp(m.updated_at))}</dd></dl></div>${changes}`;
    return { title: `${m.home} v ${m.away}`, html };
  }

  function pageRatings(p) {
    const rows = L.aggregateRatings(S.matches, { ...p, player: p.q });
    const sources = S.opts.ratingSources.map((v) => ({ value: v, label: v }));
    const ranked = [];
    let sourceRank = 0, lastSource = null, lastAverage = null;
    for (const row of rows) {
      if (row.source !== lastSource) { sourceRank = 0; lastAverage = null; lastSource = row.source; }
      if (row.average !== lastAverage) sourceRank += 1;
      lastAverage = row.average;
      ranked.push({ ...row, rank: sourceRank });
    }
    const body = ranked.map((r) => `<tr><td class="num">${r.rank}</td><td><strong>${esc(r.player)}</strong>
      <div class="small muted">${esc(r.teams.join(', '))}</div></td><td>${L.safeUrl(r.sourceLogo) ? `<a href="${esc(L.safeUrl(r.url) || '#')}" target="_blank" rel="noopener noreferrer"><img class="rating-source-logo" src="${esc(L.safeUrl(r.sourceLogo))}" alt="${esc(r.source)} logo"></a>` : ''} ${esc(r.source)}</td>
      <td class="num r"><strong>${r.average.toFixed(2)}</strong> (${esc(r.scaleMin)}–${esc(r.scaleMax)})</td>
      <td class="num">${r.count}</td><td class="num">${r.minutes || '–'}</td>
      <td>${esc(r.competitions.map((id) => comp(id).short).join(', '))}</td></tr>`).join('');
    const filters = `<form class="filters" data-route="/ratings" role="search" aria-label="Filter player ratings">
      <div class="field"><label for="f-from">From</label><input id="f-from" name="from" type="date" value="${esc(p.from || '')}"></div>
      <div class="field"><label for="f-to">To</label><input id="f-to" name="to" type="date" value="${esc(p.to || '')}"></div>
      ${select('source', 'Rating source', sources, p.source, 'All sources')}
      ${searchBox(p.q)}
      <div class="filters-wide"><span class="muted small">${ranked.length} player/source rows</span><a class="btn" href="#/ratings">Reset filters</a></div>
    </form>`;
    return { title: 'Player ratings', html: `<h1>Player ratings</h1>
      <p class="lede">Source-specific match ratings averaged over the selected dates. Each provider is ranked separately.</p>
      ${filters}${ranked.length ? `<div class="tablewrap"><table><thead><tr><th>Rank</th><th>Player</th><th>Source</th><th class="r">Average</th><th>Matches rated</th><th>Minutes</th><th>Competitions</th></tr></thead><tbody>${body}</tbody></table></div>`
        : '<div class="empty">No player ratings match these filters. Import ratings from a configured source, then export the site data.</div>'}` };
  }

  function pagePlayer(slug, p) {
    const unv = p.unv === '1';
    const prof = L.playerProfile(S.matches, slug, unv);
    const pendingUnv = L.playerProfile(S.matches, slug, true).total - L.playerProfile(S.matches, slug, false).total;
    if (!prof.total && !pendingUnv) return notFound('player');
    const yearRows = prof.byYear.map((y) => `<tr><td class="num"><strong>${esc(y.key)}</strong></td><td class="num r">${y.count}</td><td>${esc(y.comps.map((c) => comp(c).short).join(', '))}</td></tr>`).join('');
    const seasonRows = prof.bySeason.map((s) => { const [cid, season] = s.key.split('|'); return `<tr><td><a href="${href('/competition/' + cid, { season })}">${esc(comp(cid).name)}</a></td><td class="num">${esc(season)}</td><td class="num r">${s.count}</td></tr>`; }).join('');
    const html = `<p class="crumbs"><a href="#/">Totals</a> / Player</p>
      <div class="phead">${card(prof.total || 0, 'acard-lg')}<div><h1>${esc(prof.name || slug)}</h1>
      <p class="lede" style="margin:0.2rem 0 0">${plural(prof.total, 'award')} counted${prof.teams.length ? ' · ' + esc(prof.teams.join(', ')) : ''}</p></div></div>
      <form class="filters" data-route="/player/${esc(slug)}"><div class="filters-wide">${checkBox('unv', 'Include unverified awards', unv)}
        ${pendingUnv && !unv ? `<span class="small muted">${plural(pendingUnv, 'unverified award')} not counted</span>` : '<span></span>'}</div></form>
      <div class="grid2">
        <div><h2>Calendar-year totals</h2><p class="sect-note">Matches played between 1 January and 31 December, across all seasons and competitions.</p>
          <div class="tablewrap"><table><thead><tr><th>Year</th><th class="r">Awards</th><th>Competitions</th></tr></thead><tbody>${yearRows}</tbody></table></div></div>
        <div><h2>Season totals</h2><p class="sect-note">Matches in each competition’s season, which can cross two calendar years.</p>
          <div class="tablewrap"><table><thead><tr><th>Competition</th><th>Season</th><th class="r">Awards</th></tr></thead><tbody>${seasonRows}</tbody></table></div></div></div>
      <div class="sect"><h2>Matches behind these totals</h2><ul class="mlist">${prof.matches.map((m) => matchRow(m, false)).join('')}</ul></div>`;
    return { title: prof.name || 'Player', html };
  }

  function pageCompetitions() {
    const sum = L.competitionSummary(S.matches);
    const groups = [['league', 'Domestic leagues'], ['uefa', 'UEFA competitions'], ['fifa', 'FIFA competitions']];
    const html = groups.map(([kind, label]) => {
      const items = S.comps.filter((c) => c.kind === kind && c.enabled);
      if (!items.length) return '';
      return `<div class="sect"><h2>${label}</h2><ul class="ccards">${items.map((c) => {
        const s = sum.get(c.id);
        return s ? `<li class="ccard"><h3><a href="${href('/competition/' + c.id)}">${esc(c.name)}</a></h3>
          <span class="muted small">${esc(c.gender === 'women' ? 'Women' : 'Men')} · ${esc(c.country)}</span>
          <span class="small"><strong class="num">${s.awards}</strong> verified awards · ${plural(s.finished, 'finished match', 'finished matches')}</span>
          <span class="small muted">Seasons: ${esc([...s.seasons].sort().reverse().join(', '))}${s.disputed ? ` · ${s.disputed} disputed` : ''}</span></li>`
          : `<li class="ccard off"><h3><a href="${href('/competition/' + c.id)}">${esc(c.name)}</a></h3><span class="small">No matches collected yet.${c.providers.length ? '' : ' No fixture source is configured for this competition.'}</span></li>`;
      }).join('')}</ul></div>`;
    }).join('');
    const off = S.comps.filter((c) => !c.enabled);
    return { title: 'Competitions', html: `<h1>Competitions</h1><p class="lede">The competition list is configuration, not code. Add or remove a competition in <code>config/competitions.toml</code>.</p>${html}
      ${off.length ? `<div class="sect"><h2>Configured but switched off</h2><p class="sect-note">${esc(off.map((c) => c.name).join('; '))}.</p></div>` : ''}` };
  }

  function pageCompetition(id, p) {
    const c = S.compById[id];
    if (!c) return notFound('competition');
    const mine = S.matches.filter((m) => m.competition === id);
    const seasons = L.options(mine).seasons;
    if (!mine.length) {
      return { title: c.name, html: `<p class="crumbs"><a href="#/competitions">Competitions</a></p><h1>${esc(c.name)}</h1>
        <div class="empty sect"><p>No matches have been collected for this competition yet.</p><p class="small">${c.enabled ? (c.providers.length ? 'The next scheduled update should pick them up.' : 'No fixture source is configured for it; add a provider code in the configuration, or supply awards through the curated CSV.') : 'It is switched off in the configuration.'}</p></div>` };
    }
    const season = seasons.includes(p.season) ? p.season : seasons[0];
    const unv = p.unv === '1';
    const scoped = mine.filter((m) => m.season === season);
    const rows = L.aggregate(scoped, unv).slice(0, 15);
    const t = L.tally(scoped, unv);
    const recent = scoped.filter((m) => m.status !== 'scheduled').slice(0, 15);
    const html = `<p class="crumbs"><a href="#/competitions">Competitions</a></p>
      <h1>${esc(c.name)}</h1><p class="lede">${esc(c.gender === 'women' ? 'Women' : 'Men')} · ${esc(c.country)}</p>
      <form class="filters" data-route="/competition/${esc(id)}">${select('season', 'Season', listOptions(seasons), season)}
        <div class="filters-wide">${checkBox('unv', 'Include unverified awards', unv)}<span></span></div></form>
      <div class="period period-season"><span class="period-kind">Season</span><span class="period-title">${esc(c.name)} ${esc(season)}</span>
        <p class="period-text">Season totals for this competition only. Calendar-year totals are on the <a href="#/">Totals page</a>.</p></div>
      <ul class="stats"><li><strong class="num">${t.counted}</strong>awards counted</li><li><strong class="num">${t.finished}</strong>finished matches</li>
        ${t.disputed ? `<li><strong class="num">${t.disputed}</strong>disputed</li>` : ''}${t.none ? `<li><strong class="num">${t.none}</strong>no award found</li>` : ''}</ul>
      <h2>Most awards</h2>${rows.length ? `<ol class="plist">${rows.map(playerRow).join('')}</ol>` : '<div class="empty">No awards counted for this season yet.</div>'}
      <div class="sect"><h2>Latest matches</h2><ul class="mlist">${recent.map((m) => matchRow(m, false)).join('')}</ul>
        <p style="margin-top:0.8rem"><a class="btn" href="${href('/matches', { comp: id, season })}">All matches in this season</a></p></div>`;
    return { title: c.name, html };
  }

  function pageAbout() {
    const m = S.meta;
    const src = m.sources.map((s) => `<tr><td><strong>${esc(s.id)}</strong></td><td>${esc(s.role)}</td><td>${esc(L.TIER_LABEL[s.tier] || s.tier)}</td>
      <td>${s.enabled ? 'On' : 'Off'}</td><td class="num">${esc(s.last_success ? fmtStamp(s.last_success) : '–')}</td>
      <td>${s.consecutive_failures ? `<span class="badge badge-disputed">${s.consecutive_failures} failed run${s.consecutive_failures > 1 ? 's' : ''}</span> ${esc(s.last_error || '')}` : (s.enabled ? 'Healthy' : '')}</td></tr>`).join('');
    const issues = (m.recent_issues || []).length ? `<div class="sect"><h2>Recent collection problems</h2><div class="tablewrap"><table><thead><tr><th>When</th><th>Level</th><th>Message</th></tr></thead><tbody>${
      m.recent_issues.map((e) => `<tr><td class="num">${esc(fmtStamp(e.at))}</td><td>${esc(e.level)}</td><td>${esc(e.message)}</td></tr>`).join('')}</tbody></table></div></div>` : '';
    return { title: 'About the data', html: `<h1>About the data</h1>
      <p class="lede">How awards are found, checked and counted, and where coverage runs out.</p>
      <div class="box sect"><h2>Freshness</h2><dl class="kv"><dt>Last successful update</dt><dd>${esc(fmtStamp(m.last_success))}</dd>
        <dt>Latest run</dt><dd>${m.last_run ? `${esc(m.last_run.status)} at ${esc(fmtStamp(m.last_run.finished_at))}` : 'none'}</dd>
        <dt>Site data generated</dt><dd>${esc(fmtStamp(m.generated_at))}</dd><dt>Matches stored</dt><dd>${m.counts.matches}</dd>
        <dt>Data mode</dt><dd>${esc(m.mode)}</dd></dl></div>
      <div class="sect"><h2>What “verified” means</h2>
        <p>A winner is <strong>verified</strong> when every source names the same player and either one official or trusted data-provider source (with a link) reports it, or two independent sources agree.</p>
        <p>It is <strong>unverified</strong> when only one curated or community source reports it. It is <strong>disputed</strong> when sources name different players; no winner is chosen. Disputed awards are never counted, and unverified ones are counted only if you tick the box.</p>
        <p>Manual corrections need a source link and a note, and show up in the match’s history.</p></div>
      <div class="sect"><h2>Player ratings</h2>
        <p>Ratings are stored by source and are not combined across providers. The Ratings page shows a provider-specific average over the chosen date range.</p>
        <p>Ratings can be imported from a curated CSV or collected from the documented API-Football endpoint when enabled. This project does not scrape BBC, L'Équipe, SofaScore, FotMob, or WhoScored pages or call undocumented endpoints.</p></div>
      <div class="sect"><h2>Calendar year or season</h2>
        <p><strong>Calendar-year totals</strong> count every match played between 1 January and 31 December. <strong>Season totals</strong> count every match in a competition’s season, which for leagues runs from summer into the following spring. January to May 2026, for example, falls in the 2025-26 season but in the 2026 calendar year. Dates are the kickoff date in UTC.</p></div>
      <div class="sect"><h2>Sources</h2><div class="tablewrap"><table><thead><tr><th>Source</th><th>Role</th><th>Trust</th><th>State</th><th>Last success</th><th>Health</th></tr></thead><tbody>${src}</tbody></table></div></div>
      <div class="sect"><h2>Coverage limits</h2><ul>
        <li>Not every competition has a data source that reports player-of-the-match awards. Matches without a report show “No award found”, never a guess.</li>
        <li>Each award is whatever name the source uses (“Man of the Match”, “Player of the Match” and similar), shown as reported.</li>
        <li>Players are matched by name. Two players with the same name would be merged; an alias list fixes the opposite problem of one player spelled two ways.</li>
        <li>Women’s competitions are supported by the configuration but are switched off until a source covers them.</li>
        <li>Awards can arrive hours or days after a match and are re-checked on every update.</li></ul></div>
      ${issues}` };
  }

  function notFound(what) {
    return { title: 'Not found', html: `<div class="empty sect"><h1>Not found</h1><p>That ${esc(what)} is not in the data.</p><p><a class="btn" href="#/">Back to totals</a></p></div>` };
  }

  /* ---------- chrome ---------- */
  function renderChrome(route) {
    const items = [['/', 'Totals'], ['/ratings', 'Ratings'], ['/matches', 'Matches'], ['/competitions', 'Competitions'], ['/about', 'About']];
    const cur = route.parts[0] || '';
    const active = { '': '/', ratings: '/ratings', matches: '/matches', match: '/matches', competitions: '/competitions', competition: '/competitions', about: '/about', player: '/' }[cur];
    $('#nav').innerHTML = items.map(([p, l]) => `<a href="#${p}"${p === active ? ' aria-current="page"' : ''}>${l}</a>`).join('');
    const fr = L.freshness(S.meta, Date.now());
    const f = $('#fresh');
    f.className = `fresh fresh-${fr.state}`;
    const text = fr.state === 'never' ? 'No successful update yet' : fr.state === 'stale' ? `Out of date: last update ${fr.label}` : `Updated ${fr.label}`;
    f.title = S.meta.last_success ? `Last successful update: ${fmtStamp(S.meta.last_success)}` : 'No update has completed successfully';
    f.innerHTML = `<span class="dot" aria-hidden="true"></span><span>${esc(text)}</span>`;
    const b = [];
    if (S.meta.mode !== 'live') b.push(`<div class="banner"><div class="banner-in"><strong>${S.meta.mode === 'demo' ? 'Demo data.' : 'Contains demo data.'}</strong> Clubs, players, scores and source links ${S.meta.mode === 'demo' ? 'on this site' : 'marked “Demo data”'} are fictional and exist only to show how the site works.</div></div>`);
    const lr = S.meta.last_run;
    if (lr && lr.status !== 'ok' && S.meta.mode === 'live' && (!S.meta.last_success || lr.finished_at > S.meta.last_success)) {
      b.push(`<div class="banner banner-warn"><div class="banner-in">The latest update finished with problems (${esc(lr.status)}). Some results may be missing or old. <a href="#/about">See source health</a>.</div></div>`);
    }
    $('#banners').innerHTML = b.join('');
    $('#foot').innerHTML = `Site data generated ${esc(fmtStamp(S.meta.generated_at))}. Player-of-the-match awards are reported by the sources linked on each match; this site does not decide them.`;
  }

  /* ---------- routing ---------- */
  function route() {
    const r = parseHash();
    const [a, b] = r.parts;
    let page;
    try {
      if (!a) page = pageSummary(r.params);
      else if (a === 'ratings') page = pageRatings(r.params);
      else if (a === 'matches') page = pageMatches(r.params);
      else if (a === 'match') page = pageMatch(b);
      else if (a === 'player') page = pagePlayer(b, r.params);
      else if (a === 'competitions') page = pageCompetitions();
      else if (a === 'competition') page = pageCompetition(b, r.params);
      else if (a === 'about') page = pageAbout();
      else page = notFound('page');
    } catch (e) {
      console.error(e);
      page = { title: 'Error', html: `<div class="err"><strong>Something went wrong showing this page.</strong><p>${esc(e.message)}</p></div>` };
    }
    renderChrome(r);
    $('#main').innerHTML = page.html;
    document.title = `${page.title} · Man of the Match Ledger`;
    const key = r.parts.join('/');
    if (!route.first && key !== route.last) window.scrollTo(0, 0);   // keep scroll while filtering
    route.first = false; route.last = key;
    if (route.focusId) {                                             // keep keyboard focus on the control just used
      const el = document.getElementById(route.focusId);
      if (el) { el.focus(); if (el.setSelectionRange && el.value) { try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* not a text input */ } } }
      route.focusId = null;
    }
  }
  route.first = true;

  function onFilterChange(ev) {
    const form = ev.target.closest('form[data-route]');
    if (!form) return;
    ev.preventDefault();
    const data = new FormData(form);
    const params = {};
    for (const [k, v] of data.entries()) { if (v !== '') params[k] = v; }
    if (ev.target.name === 'basis') delete params.period;   // year and season lists differ
    route.focusId = ev.target.id || null;
    if (ev.type === 'submit' || ev.type === 'change') location.hash = href(form.dataset.route, params).slice(1);
  }

  async function boot() {
    try {
      const get = (f) => fetch(`data/${f}`, { cache: 'no-cache' }).then((r) => { if (!r.ok) throw new Error(`${f}: HTTP ${r.status}`); return r.json(); });
      const [meta, comps, matches] = await Promise.all([get('meta.json'), get('competitions.json'), get('matches.json')]);
      S.meta = meta; S.comps = comps; S.matches = matches;
    } catch (e) {
      $('#main').innerHTML = `<div class="err"><strong>The data files could not be loaded.</strong><p>${esc(e.message)}</p>
        <p class="small">Run <code>make demo</code> (demo data) or <code>make update</code> (live data) to create <code>web/data/</code>, and serve the <code>web</code> folder over HTTP, for example with <code>make serve</code>.</p></div>`;
      $('#fresh').innerHTML = '<span class="dot"></span><span>No data</span>';
      return;
    }
    S.comps.forEach((c) => { S.compById[c.id] = c; });
    S.matches.forEach((m) => { S.matchById[m.id] = m; });
    S.opts = L.options(S.matches);
    document.addEventListener('change', onFilterChange);
    document.addEventListener('submit', onFilterChange);
    window.addEventListener('hashchange', route);
    route();
    document.documentElement.dataset.ready = '1';
  }
  boot();
})();
