"""Turns the award reports for one match into a single, honest resolution.

Statuses
--------
verified        A winner is backed by enough evidence (see rules) and nobody disagrees.
unverified      A winner is reported, but only by one lower-trust source.
disputed        Active reports name different players. No winner is chosen.
none            The match is finished but no award report exists (yet).
not_applicable  The match did not finish normally, so no award is expected.

Rules for "verified" (all must hold):
  1. every active report names the same player (see util.same_player), and
  2. EITHER at least one report comes from a source whose tier is <=
     verification.single_source_max_tier and carries a source URL,
     OR at least two distinct sources agree.
A manual override (with a source URL and a note) resolves a match as verified
and lists any disagreeing reports as informational conflicts.

Nothing here guesses: an unclear case is ``unverified`` or ``disputed``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .util import Aliases, is_http_url, same_player, slugify, norm_text

COUNTED_MATCH_STATUS = "finished"


@dataclass
class Report:
    source_id: str
    source_name: str
    tier: int
    player: str
    award_name: str
    url: str
    team: str | None = None
    retrieved_at: str = ""


@dataclass
class Override:
    player: str
    source_url: str
    note: str
    team: str | None = None
    award_name: str | None = None


@dataclass
class Resolution:
    status: str
    player: str | None = None
    team: str | None = None
    award_name: str | None = None
    verified_by: list[str] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    note: str = ""

    @property
    def player_slug(self) -> str | None:
        return slugify(self.player) if self.player else None


def _cluster(reports: list[Report], aliases: Aliases) -> list[list[Report]]:
    clusters: list[list[Report]] = []
    for r in reports:
        for cl in clusters:
            if same_player(cl[0].player, r.player, aliases):
                cl.append(r)
                break
        else:
            clusters.append([r])
    return clusters


def _display_report(cluster: list[Report]) -> Report:
    # Prefer the most trusted source; among equals prefer the fullest spelling of the name.
    return sorted(cluster, key=lambda r: (r.tier, -len(norm_text(r.player)), r.source_name))[0]


def resolve(match_status: str, reports: list[Report], override: Override | None,
            aliases: Aliases, single_source_max_tier: int = 2) -> Resolution:
    if match_status != COUNTED_MATCH_STATUS:
        note = {
            "abandoned": "Match abandoned; no award counted.",
            "suspended": "Match suspended; no award counted.",
            "postponed": "Match postponed; no award expected yet.",
            "cancelled": "Match cancelled.",
            "awarded": "Result awarded administratively; no award counted.",
            "scheduled": "Match not played yet.",
        }.get(match_status, "No award expected.")
        return Resolution("not_applicable", note=note)

    clusters = _cluster(reports, aliases)

    def conflict_rows(skip: list[Report] | None = None) -> list[dict]:
        skip_ids = {id(r) for r in (skip or [])}
        return [
            {"player": r.player, "award_name": r.award_name, "source": r.source_name,
             "tier": r.tier, "url": r.url, "retrieved_at": r.retrieved_at}
            for cl in clusters for r in cl if id(r) not in skip_ids
        ]

    if override:
        agreeing = next((cl for cl in clusters if same_player(cl[0].player, override.player, aliases)), [])
        award = override.award_name or (agreeing[0].award_name if agreeing else "Player of the Match")
        return Resolution(
            "verified", override.player, override.team or (agreeing[0].team if agreeing else None), award,
            verified_by=["manual correction"] + sorted({r.source_name for r in agreeing}),
            conflicts=conflict_rows(skip=agreeing) if len(clusters) > 1 or not agreeing else [],
            note=f"Manual correction: {override.note} ({override.source_url})",
        )

    if not clusters:
        return Resolution("none", note="No award report found yet.")

    if len(clusters) > 1:
        return Resolution(
            "disputed", conflicts=conflict_rows(),
            note="Sources name different players. No winner is counted until this is resolved.",
        )

    cluster = clusters[0]
    best = _display_report(cluster)
    distinct_sources = sorted({r.source_name for r in cluster})
    trusted = [r for r in cluster if r.tier <= single_source_max_tier and is_http_url(r.url)]
    if trusted or len(distinct_sources) >= 2:
        return Resolution(
            "verified", best.player, best.team or next((r.team for r in cluster if r.team), None),
            best.award_name, verified_by=distinct_sources,
        )
    return Resolution(
        "unverified", best.player, best.team or next((r.team for r in cluster if r.team), None),
        best.award_name, verified_by=distinct_sources,
        note="Reported by a single curated/community source; needs a second source or an official one.",
    )
