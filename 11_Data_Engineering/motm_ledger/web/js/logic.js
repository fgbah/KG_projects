/* Pure data logic for the site (no DOM). Works in the browser (window.MotmLogic) and Node (require). */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.MotmLogic = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const STATUS_LABEL = {
    verified: 'Verified', unverified: 'Unverified', disputed: 'Disputed',
    none: 'No award found', not_applicable: 'Not applicable',
  };
  const MATCH_STATUS_LABEL = {
    finished: 'Full time', scheduled: 'Scheduled', postponed: 'Postponed', abandoned: 'Abandoned',
    suspended: 'Suspended', cancelled: 'Cancelled', awarded: 'Result awarded',
  };
  const TIER_LABEL = { 1: 'Official', 2: 'Data provider', 3: 'Curated' };

  const yearOf = (m) => (m.date ? m.date.slice(0, 4) : null);

  /** A match contributes to totals only when finished and its award is verified (or unverified, if opted in). */
  function counts(m, includeUnverified) {
    if (m.status !== 'finished' || !m.award || !m.award.player) return false;
    return m.award.status === 'verified' || (includeUnverified && m.award.status === 'unverified');
  }

  const norm = (s) => String(s || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

  /**
   * Filters: {year, season, comp, team, player, status, verification}
   * team   -> matches involving the team (home or away)
   * player -> substring of the awarded player's name, or exact slug
   */
  function filterMatches(matches, f) {
    f = f || {};
    const p = f.player ? norm(f.player) : '';
    return matches.filter((m) => {
      if (f.year && yearOf(m) !== String(f.year)) return false;
      if (f.season && m.season !== f.season) return false;
      if (f.comp && m.competition !== f.comp) return false;
      if (f.team && m.home !== f.team && m.away !== f.team) return false;
      if (f.status && m.status !== f.status) return false;
      if (f.verification && m.award.status !== f.verification) return false;
      if (p) {
        const name = norm(m.award.player);
        if (!name || (!name.includes(p) && m.award.slug !== f.player)) return false;
      }
      return true;
    });
  }

  function rankRows(rows) {
    rows.sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
    rows.forEach((r) => { r.rank = 1 + rows.filter((o) => o.count > r.count).length; });
    return rows;
  }

  /** Player totals over a set of already-filtered matches. */
  function aggregate(matches, includeUnverified) {
    const by = new Map();
    for (const m of matches) {
      if (!counts(m, includeUnverified)) continue;
      const slug = m.award.slug;
      let r = by.get(slug);
      if (!r) {
        r = { slug, names: {}, count: 0, verified: 0, unverified: 0, matches: [], comps: new Set(), teams: new Set() };
        by.set(slug, r);
      }
      r.names[m.award.player] = (r.names[m.award.player] || 0) + 1;
      r.count += 1;
      if (m.award.status === 'verified') r.verified += 1; else r.unverified += 1;
      r.matches.push(m);
      r.comps.add(m.competition);
      if (m.award.team) r.teams.add(m.award.team);
    }
    const rows = [...by.values()].map((r) => {
      r.name = Object.entries(r.names).sort((a, b) => b[1] - a[1] || b[0].length - a[0].length)[0][0];
      r.matches.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
      r.comps = [...r.comps]; r.teams = [...r.teams];
      return r;
    });
    return rankRows(rows);
  }

  /** What is in the filtered set, so the page can say what was and was not counted. */
  function tally(matches, includeUnverified) {
    const t = { finished: 0, counted: 0, verified: 0, unverified: 0, disputed: 0, none: 0, notPlayed: 0 };
    for (const m of matches) {
      if (m.status !== 'finished') { t.notPlayed += 1; continue; }
      t.finished += 1;
      const s = m.award.status;
      if (s === 'verified') t.verified += 1;
      else if (s === 'unverified') t.unverified += 1;
      else if (s === 'disputed') t.disputed += 1;
      else t.none += 1;
      if (counts(m, includeUnverified)) t.counted += 1;
    }
    return t;
  }

  const uniqSorted = (arr, desc) => [...new Set(arr.filter(Boolean))].sort((a, b) => (desc ? b.localeCompare(a) : a.localeCompare(b)));

  function options(matches) {
    return {
      years: uniqSorted(matches.map(yearOf), true),
      seasons: uniqSorted(matches.map((m) => m.season), true),
      teams: uniqSorted(matches.flatMap((m) => [m.home, m.away])),
      ratingSources: uniqSorted(matches.flatMap((m) => (m.ratings || []).map((r) => r.source))),
    };
  }

  /** Average ratings by player and source. Scores from different providers are never combined. */
  function aggregateRatings(matches, filters) {
    const f = filters || {};
    const p = f.player ? norm(f.player) : '';
    const by = new Map();
    for (const m of matches) {
      if (m.status !== 'finished' || !m.date) continue;
      if (f.from && m.date < f.from) continue;
      if (f.to && m.date > f.to) continue;
      for (const r of m.ratings || []) {
        if (f.source && r.source !== f.source) continue;
        if (p && !norm(r.player).includes(p)) continue;
        const key = `${r.source_id || r.source}|${r.player_key || norm(r.player)}`;
        let row = by.get(key);
        if (!row) {
          row = { source: r.source, sourceId: r.source_id, sourceLogo: r.source_logo_url, player: r.player, total: 0, count: 0,
            minutes: 0, scaleMin: Number(r.scale_min), scaleMax: Number(r.scale_max),
            teams: new Set(), competitions: new Set() };
          by.set(key, row);
        }
        row.total += Number(r.rating);
        row.count += 1;
        if (Number.isFinite(Number(r.minutes))) row.minutes += Number(r.minutes);
        if (r.team) row.teams.add(r.team);
        row.competitions.add(m.competition);
      }
    }
    return [...by.values()].map((r) => ({ ...r, average: r.total / r.count,
      teams: [...r.teams], competitions: [...r.competitions] }))
      .sort((a, b) => a.source.localeCompare(b.source) || b.average - a.average || a.player.localeCompare(b.player));
  }

  /** Totals for one player split two ways: calendar year and season. Kept separate on purpose. */
  function playerProfile(matches, slug, includeUnverified) {
    const mine = matches.filter((m) => m.award.slug === slug && counts(m, includeUnverified));
    mine.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
    const group = (keyFn) => {
      const g = new Map();
      for (const m of mine) {
        const k = keyFn(m);
        const e = g.get(k) || { key: k, count: 0, comps: new Set() };
        e.count += 1; e.comps.add(m.competition); g.set(k, e);
      }
      return [...g.values()].map((e) => ({ ...e, comps: [...e.comps] })).sort((a, b) => b.key.localeCompare(a.key));
    };
    const names = {};
    mine.forEach((m) => { names[m.award.player] = (names[m.award.player] || 0) + 1; });
    const name = Object.entries(names).sort((a, b) => b[1] - a[1])[0];
    return {
      slug, name: name ? name[0] : null, total: mine.length, matches: mine,
      byYear: group(yearOf),
      bySeason: group((m) => `${m.competition}|${m.season}`),
      teams: [...new Set(mine.map((m) => m.award.team).filter(Boolean))],
    };
  }

  /** Plain-language description of what a period covers, so calendar-year and season totals are never confused. */
  function describePeriod(basis, period, matches, generatedAt) {
    const inScope = basis === 'season'
      ? matches.filter((m) => m.season === period)
      : matches.filter((m) => yearOf(m) === String(period));
    const dates = inScope.filter((m) => m.status === 'finished' && m.date).map((m) => m.date).sort();
    if (basis === 'season') {
      return {
        kind: 'Season', title: `Season ${period}`,
        text: 'Every match in the competition’s season of that name. League seasons run from late summer into the next spring, so these totals cross two calendar years.',
        range: dates.length ? [dates[0], dates[dates.length - 1]] : null,
        extra: [...new Set(inScope.map((m) => m.date && m.date.slice(0, 4)).filter(Boolean))].sort(),
      };
    }
    const now = generatedAt ? generatedAt.slice(0, 10) : null;
    const ytd = now && String(period) === now.slice(0, 4);
    const seasons = uniqSorted(inScope.map((m) => m.season), true);
    return {
      kind: 'Calendar year', title: ytd ? `${period} year to date` : `Calendar year ${period}`,
      text: `Every match played from 1 January${ytd ? '' : ' to 31 December'} ${period}${ytd ? ' to date' : ''}, whichever season it belongs to.`,
      range: [`${period}-01-01`, ytd ? now : `${period}-12-31`],
      extra: seasons,
    };
  }

  /** Freshness of the last fully successful update. */
  function freshness(meta, nowMs) {
    if (!meta || !meta.last_success) return { state: 'never', label: 'No successful update yet', ageHours: null };
    const age = (nowMs - Date.parse(meta.last_success)) / 3.6e6;
    const state = age > (meta.stale_after_hours || 36) ? 'stale' : 'fresh';
    return { state, ageHours: age, label: humanAge(age) };
  }

  function humanAge(hours) {
    if (hours < 0) return 'just now';
    if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min ago`;
    if (hours < 48) return `${Math.round(hours)} h ago`;
    return `${Math.round(hours / 24)} days ago`;
  }

  const safeUrl = (u) => (/^https?:\/\/[^\s]+$/i.test(u || '') ? u : null);

  function sourceHost(u) {
    try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return 'source'; }
  }

  function competitionSummary(matches) {
    const by = new Map();
    for (const m of matches) {
      const e = by.get(m.competition) || { id: m.competition, matches: 0, finished: 0, awards: 0, disputed: 0, seasons: new Set() };
      e.matches += 1;
      if (m.status === 'finished') e.finished += 1;
      if (m.award.status === 'verified') e.awards += 1;
      if (m.award.status === 'disputed') e.disputed += 1;
      e.seasons.add(m.season);
      by.set(m.competition, e);
    }
    return by;
  }

  return {
    STATUS_LABEL, MATCH_STATUS_LABEL, TIER_LABEL, counts, filterMatches, aggregate, tally, options,
    aggregateRatings,
    playerProfile, describePeriod, freshness, humanAge, safeUrl, sourceHost, competitionSummary, yearOf, norm,
  };
});
