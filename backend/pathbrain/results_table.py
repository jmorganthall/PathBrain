"""What each profile does well and badly: one row per profile, opening to its sites.

Two places measure page loads, and they are never mixed in one table: the desktop lab
(`_desktop`) and PathBrain's own browser on the NAS, whose per-site loads are read from each
run's raw once and kept (`read_in`).

On the PC, each profile also carries its place and its paints on the winner's own scale
(`_on_scale`), so the table, the charts and the winner can't disagree.

The other numbers are plain medians. Whether a profile is better or worse than SQM off is
judged separately, because sites have slow days: AP News has moved between 0.5 s and 7 s for
every profile at once, so a profile tested mostly on slow days looks slow. Each test is
compared with what SQM off typically got on that site that day on the same PC, connected the
same way (a forced test only with forced ones, as someone may have been using the PC), and a gap counts only when it
clears `CLEAR_SIGMA` standard errors over at least `MIN_TESTS` tests on each side.

It decides nothing. The crown is the Verdict's.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from math import hypot
from statistics import mean, median, quantiles
from time import monotonic
from typing import get_args
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import coordinator, duel, grade_rule, head_to_head_rank, lab, lab_loads, profile_names
from .background_load import condition_of
from .config_store import get_config
from .database import session_scope
from .domain.head_to_head_rank import RuleMatch
from .domain.results import (Load, Measure, OnScale, ProfileRow, Reading, Record, ResultsTable, RunningNow,
                             SiteLoad, SiteLoads, SiteRow, Source)
from .interpret.derive import derive
from .logging_config import get_logger
from .methodology import crown_keys, ensure_current_methodology
from .metrics import METRICS
from .models import BenchmarkResult, LabSample, Run, RunSiteLoads, RunStatus, Score
from .profile_aggregates import _comparable_runs, median_se
from .raw_access import browser_url_observations
from .settings_overrides import effective_fingerprint, effective_settings
from .settings_profile import is_sqm_off_profile, summarize

log = get_logger("results_table")

MEASURES: tuple[Measure, ...] = get_args(Measure)
#: What the NAS browser measures too; it records no fill.
_ON_NAS: tuple[Measure, ...] = ("first_paint", "largest_paint", "smoothness")
#: A gap counts when it is more than this many standard errors. Three, not two, because the
#: table asks about every profile and measure at once.
CLEAR_SIGMA = 3.0
MIN_TESTS = 8
#: Seconds one page view may spend reading old runs in. It reads none while a session holds
#: the line, because a busy NAS moves its own browser's timings.
READ_IN_SECONDS = 1.5

_reading_in = threading.Lock()


# ── Loads from PathBrain's own browser ────────────────────────────────────────────────


def _smoothness_key() -> str | None:
    """The crown's smoothness reading: its one leg that is not a time."""
    return next((k for k in crown_keys() if not k.endswith("_ms")), None)


def _site(url: str) -> str:
    return (urlsplit(url).hostname or url).removeprefix("www.")


def site_loads(raw, smoothness_key: str | None) -> SiteLoads:
    """Every page load in one browser result's raw, through the one derivation."""
    out = SiteLoads(smoothness_key=smoothness_key)
    for _i, url, obs in browser_url_observations(raw):
        if "nav" not in obs:
            continue
        try:
            got = derive("browser", {"urls": {url: obs}})
        except Exception:  # noqa: BLE001 - one malformed page never costs the table
            log.warning("Results table: a stored load of %s could not be read", url, exc_info=True)
            continue
        read = {"first_paint": "fcp_ms", "largest_paint": "lcp_ms", "smoothness": smoothness_key}
        out.loads.append(SiteLoad(site=_site(url), **{m: got[k] for m, k in read.items() if k in got}))
    return out


def read_in(session: Session, run_ids: list[int]) -> Mapping[int, SiteLoads]:
    """The per-site loads of these runs (newest first) that are read in, reading more from
    raw for as long as `READ_IN_SECONDS` allows and nothing is being measured."""
    key = _smoothness_key()
    have: dict[int, SiteLoads] = {}
    for i in range(0, len(run_ids), 500):
        rows = session.execute(select(RunSiteLoads.run_id, RunSiteLoads.loads)
                               .where(RunSiteLoads.run_id.in_(run_ids[i:i + 500])))
        have.update({rid: loads for rid, loads in rows if loads.smoothness_key == key})
    missing = [r for r in run_ids if r not in have]
    if not missing or coordinator.busy() or not _reading_in.acquire(blocking=False):
        return have
    try:
        until = monotonic() + READ_IN_SECONDS
        for rid in missing:
            raw = session.scalar(select(BenchmarkResult.raw).where(
                BenchmarkResult.run_id == rid, BenchmarkResult.plugin == "browser").limit(1))
            have[rid] = site_loads(raw, key)
            session.merge(RunSiteLoads(run_id=rid, loads=have[rid]))
            if monotonic() > until or coordinator.busy():
                break
        session.commit()
    finally:
        _reading_in.release()
    return have


def _nas(session: Session, since: datetime) -> tuple[list[Load], int]:
    version = ensure_current_methodology(session, get_config(session)).version
    rows = session.execute(
        select(Run.id, Run.started_at, Run.background_load, effective_fingerprint())
        .join(Score, Score.run_id == Run.id)
        .where(*_comparable_runs(version), Run.created_at >= since, Run.started_at.is_not(None))
        .order_by(Run.id.desc())
    ).all()
    runs = {rid: (fp, at.date()) for rid, at, load, fp in rows if condition_of(load) is None}
    got = read_in(session, list(runs))
    loads = [
        Load(*(runs[rid][0], x.site, rid, runs[rid][1]),
              {m: v for m in _ON_NAS if (v := getattr(x, m)) is not None})
        for rid, one in got.items() for x in one.loads
    ]
    return loads, len(runs) - len(got)


# ── Loads from the desktop ────────────────────────────────────────────────────────────


#: Each finished test's counted loads, with what they were read from: page loads are append-only, so
#: they hold until another load arrives for that test or its run is changed. Only what the last read
#: asked for is kept.
_tests: dict[int, tuple[tuple, list[Load]]] = {}
_reading_tests = threading.Lock()
_loads: list[Load] = []  # those of `_tests`, the same list until one of them changes
#: The table's rows worked out from ``_loads``, so asking again between two tests is cheap.
_rows: tuple[list[Load], list[str], list[ProfileRow]] | None = None
_tests_read = 0  # since the start, from their page loads
#: Each profile's settings. Its fingerprint is made from them, so one that was found holds.
_settings: dict[str, list] = {}


def tests_read() -> int:
    return _tests_read


def in_order(tests: Mapping[int, tuple[tuple, list[Load]]]) -> list[Load]:
    return [load for rid in sorted(tests) for load in tests[rid][1]]


def _desktop(session: Session, days: int, smoothness: str | None) -> list[Load]:
    """Every load that counts (`lab.why_not_counted`), in one entry with all its measures. Loads made
    while someone may have been using the PC are shown too, and compared only with SQM off's made the
    same way."""
    with _reading_tests:  # a second viewer waits for the first one's reading instead of repeating it
        return _read_desktop(session, days, smoothness)


def _read_desktop(session: Session, days: int, smoothness: str | None) -> list[Load]:
    global _tests, _loads, _tests_read
    since = datetime.now(timezone.utc) - timedelta(days=days)
    counted = (LabSample.received_at >= since, LabSample.trial.is_(False))
    unstamped = lab.sites_before_stamps(session)
    keys = {rid: (*key, smoothness, *unstamped) for rid, *key in session.execute(
        select(Run.id, Run.status, Run.finished_at, effective_fingerprint(), func.count(LabSample.id), func.max(LabSample.id))
        .join(LabSample, LabSample.run_id == Run.id).where(Run.status.in_(lab.FINISHED), *counted).group_by(Run.id))}
    had = _tests
    now = {rid: had[rid] for rid, key in keys.items() if rid in had and had[rid][0] == key}
    new = [rid for rid in keys if rid not in now]
    for i in range(0, len(new), 200):
        batch = new[i:i + 200]
        now.update({rid: (keys[rid], []) for rid in batch})
        rows = session.execute(
            select(LabSample, Run, effective_fingerprint()).join(Run, LabSample.run_id == Run.id)
            .where(Run.id.in_(batch), *counted).order_by(LabSample.id)).all()
        for sample, run, fp in lab.once(rows):
            if (load := _load(sample, run, fp, smoothness, unstamped)) is not None:
                now[run.id][1].append(load)
    if new or len(now) != len(had):
        _tests, _loads = now, in_order(now)
        _tests_read += len(new)
    return _loads


def _desktop_rows(loads: list[Load]) -> tuple[list[str], list[ProfileRow]]:
    """`rows_from` for `_desktop`'s loads. The rows are the caller's to fill in; their sites are shared."""
    global _rows
    with _reading_tests:
        if _rows is None or _rows[0] is not loads:
            _rows = (loads, *rows_from(loads))
        _of, sites, rows = _rows
    return sites, [r.model_copy() for r in rows]


def _load(sample: LabSample, run: Run, fp: str | None, smoothness: str | None, unstamped: list[str]) -> Load | None:
    """One stored page load, or None when it doesn't count, was made on a loaded line, or measured nothing."""
    rec, condition = sample.record, lab.load_condition(run, sample)
    if condition not in (lab.CROWN_CONDITION, lab.IN_USE) or lab.why_not_counted(rec, run, fp) or not fp:
        return None
    at = lab._parse(rec.recorded_at)
    metric_of: dict[Measure, str | None] = {**{m: m for m in MEASURES}, "smoothness": smoothness}
    values = {m: float(v) for m, metric in metric_of.items() if metric and (v := lab._FROM_RECORD[metric](rec)) is not None}
    if at is None or not values:
        return None
    return Load(fp, lab._site_of(rec.host, sample.sites or unstamped), run.id, at.date(), values,
                forced=run.status == RunStatus.FORCED,
                machine=f"{sample.device or ''}|{sample.link or ''}{'|in use' if sample.any_time else ''}")


# ── Judging ───────────────────────────────────────────────────────────────────────────


def _judge(mine: list[float], off: list[float]) -> Reading:
    """This profile's tests against SQM off's, one number per test, both already measured from
    SQM off's typical that day. Is the gap clear of the noise on both sides?"""
    if len(mine) < MIN_TESTS or len(off) < MIN_TESTS:
        return Reading()
    gap = median(mine) - median(off)
    bar = CLEAR_SIGMA * hypot(*(median_se(_iqr(v), len(v)) or 0.0 for v in (mine, off)))
    return Reading(vs_off=gap, call="unclear" if abs(gap) <= bar else "better" if gap < 0 else "worse")


def _iqr(values: list[float]) -> float:
    low, _mid, high = quantiles(values, n=4, method="inclusive")
    return high - low


def _width(values: list[float]) -> float | None:
    if len(values) < lab_loads.MIN_FOR_SPREAD:
        return None
    return _iqr(values)


def _measure(loads: list[Load], m: Measure, sites: list[str]):
    """``(per profile, per (profile, site))`` readings of one measure."""
    values: dict[tuple[str, str], list[float]] = defaultdict(list)
    tests: dict[tuple[str, str], dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    #: The day of each test, the machine it ran on and whether it was forced (someone may have
    #: been using the PC): what moves every profile, so only tests alike in it are compared.
    day: dict[int, tuple[date, str, bool]] = {}
    for x in loads:
        if m in x.values and x.site in sites:
            values[x.fingerprint, x.site].append(x.values[m])
            tests[x.fingerprint, x.site][x.run_id].append(x.values[m])
            day[x.run_id] = (x.day, x.machine, x.forced)
    # What SQM off typically got on each site each day, on each machine.
    off_that_day: dict[tuple[str, tuple[date, str, bool]], list[float]] = defaultdict(list)
    for (fp, site), runs in tests.items():
        if is_sqm_off_profile(fp):
            for rid, vs in runs.items():
                off_that_day[site, day[rid]].append(median(vs))
    typical = {k: median(v) for k, v in off_that_day.items()}
    #: Each test's distance from that, by (profile, site) and then by the test's day.
    away: dict[tuple[str, str], dict[int, float]] = {
        (fp, site): {rid: median(vs) - typical[site, day[rid]] for rid, vs in runs.items()
                     if (site, day[rid]) in typical}
        for (fp, site), runs in tests.items()}
    off = sorted({fp for fp, _s in tests if is_sqm_off_profile(fp)})
    # Averaged over the sites, for the tests that loaded every one of them.
    whole: dict[str, dict[int, float]] = {}
    for fp in {fp for fp, _s in tests}:
        shared = set.intersection(*(set(away[fp, s]) if (fp, s) in away else set() for s in sites)) if sites else set()
        whole[fp] = {rid: mean(away[fp, s][rid] for s in sites) for rid in shared}

    def by_day(tested: Iterable[Mapping[int, float]]) -> Mapping[tuple[date, str, bool], list[float]]:
        out: dict[tuple[date, str, bool], list[float]] = defaultdict(list)
        for one in tested:
            for rid, v in one.items():
                out[day[rid]].append(v)
        return out

    def against_off(mine: Mapping[int, float], off: Mapping[tuple[date, str, bool], list[float]]) -> Reading:
        days = {day[rid] for rid in mine}
        return _judge(list(mine.values()), [v for d in days if d in off for v in off[d]])

    off_site = {site: by_day(away[f, site] for f in off if (f, site) in away) for site in sites}
    off_whole = by_day(whole[f] for f in off)

    per_site: dict[tuple[str, str], Reading] = defaultdict(Reading)
    for (fp, site), gaps in away.items():
        if not is_sqm_off_profile(fp):
            per_site[fp, site] = against_off(gaps, off_site[site])
        per_site[fp, site].value = median(values[fp, site])
    per_profile: dict[str, Reading] = defaultdict(Reading)
    for fp, gaps in whole.items():
        medians = [v for s in sites if (v := per_site[fp, s].value) is not None]
        if len(medians) < len(sites):
            continue  # an average over fewer sites is not the same number
        if not is_sqm_off_profile(fp):
            per_profile[fp] = against_off(gaps, off_whole)
        per_profile[fp].value = mean(medians)
    return per_profile, per_site


def rows_from(loads: list[Load]) -> tuple[list[str], list[ProfileRow]]:
    """The table's sites and rows. A site counts when at least half the profiles loaded it, so
    one that was tried once, or dropped mid-week, does not blank every profile's average."""
    fps = {x.fingerprint for x in loads}
    loaded: dict[str, set[str]] = defaultdict(set)
    for x in loads:
        loaded[x.site].add(x.fingerprint)
    sites = sorted(s for s, by in loaded.items() if 2 * len(by) >= len(fps))
    judged = {m: _measure(loads, m, sites) for m in MEASURES}

    mine: dict[tuple[str, str], list[Load]] = defaultdict(list)
    for x in loads:
        mine[x.fingerprint, x.site].append(x)
    out = []
    for fp in fps:
        opened = []
        for site in sites:
            here = mine[fp, site]
            if not here:
                continue
            paints = [x.values["largest_paint"] for x in here if "largest_paint" in x.values]
            opened.append(SiteRow(
                site=site, loads=max(sum(m in x.values for x in here) for m in MEASURES),
                forced_loads=max(sum(m in x.values and x.forced for x in here) for m in MEASURES),
                readings={m: judged[m][1][fp, site] for m in MEASURES},
                spread=_width(paints), fastest=min(paints, default=None), slowest=max(paints, default=None)))
        widths = [s.spread for s in opened if s.spread is not None]
        out.append(ProfileRow(
            fingerprint=fp, loads=sum(s.loads for s in opened), forced_loads=sum(s.forced_loads for s in opened),
            tests=len({x.run_id for site in sites for x in mine[fp, site]}),
            readings={m: judged[m][0][fp] for m in MEASURES},
            spread=mean(widths) if len(widths) == len(sites) and widths else None, sites=opened))
    return sites, out


# ── The page ──────────────────────────────────────────────────────────────────────────


def _records(source: Source, met: Mapping[tuple[str, str], RuleMatch]) -> Mapping[str, Record]:
    out: dict[str, Record] = defaultdict(Record)
    if source == "nas":
        for r in duel.standings()["standings"]:
            out[r["fingerprint"]] = Record(won=r["wins"], lost=r["losses"], unsettled=r["draws"])
        return out
    for (a, b), match in met.items():
        for fp, ahead in ((a, match.gap), (b, -match.gap)):
            if ahead == 0:
                out[fp].unsettled += 1
            elif ahead > 0:
                out[fp].won += 1
            else:
                out[fp].lost += 1
    return out


def _on_scale(session: Session) -> tuple[Mapping[tuple[str, str], RuleMatch], Mapping[str, OnScale]]:
    """The head-to-heads under the rule in force, and every compared profile's place and paints on its scale."""
    rule = tuple(grade_rule.current(session)) or head_to_head_rank.DEFAULT_RULE
    met, placed = head_to_head_rank.scale(session, rule)
    paints = placed if set(lab.PAINTS) <= set(rule) else head_to_head_rank.scale(session)[1]
    at = {p.fingerprint: p.at for p in paints}
    return met, {p.fingerprint: OnScale(place=i, pairs=p.pairs, first_paint=at[p.fingerprint]["first_paint"],
                                   largest_paint=at[p.fingerprint]["largest_paint"])
            for i, p in enumerate(placed, 1) if p.fingerprint in at}


def _settings_of(session: Session, fps: list[str]) -> Mapping[str, list]:
    """Each profile's settings, from its newest run that stored them."""
    if new := [fp for fp in fps if fp not in _settings]:  # this goes through every run there is
        newest = (select(func.max(Run.id)).where(effective_fingerprint().in_(new), effective_settings().is_not(None))
                  .group_by(effective_fingerprint()))
        _settings.update({fp: settings for fp, settings in session.execute(
            select(effective_fingerprint(), effective_settings()).where(Run.id.in_(newest)))})
    return {fp: _settings[fp] for fp in fps if fp in _settings}


def running(session: Session) -> RunningNow | None:
    """The test in progress. Cheap: the page asks every few seconds."""
    row = session.execute(
        select(Run.id, Run.iterations, Run.iterations_completed, effective_fingerprint())
        .where(Run.status == RunStatus.RUNNING).order_by(Run.started_at.desc()).limit(1)
    ).first()
    if row is None:
        return None
    rid, total, done, fp = row
    return RunningNow(
        run_id=rid, fingerprint=fp, name=profile_names.names_for(session, [fp])[fp] if fp else None,
        done=done or 0, total=total or 1,
        desktop_loads=session.scalar(select(func.count(LabSample.id)).where(LabSample.run_id == rid)) or 0)


def lab_unit(metric: str | None) -> str:
    return lab_loads._UNITS[metric] if metric in lab_loads._UNITS else "ms"


def _smoothness_words(source: Source, lab_metric: str | None) -> tuple[str | None, str]:
    if source == "desktop":
        if lab_metric is None:
            return None, "score"
        return lab_metric.replace("_", " ").capitalize(), lab_unit(lab_metric)
    key = _smoothness_key()
    return next((m.label for m in METRICS if m.source_key == key), key), "score"


def build(session: Session, *, source: Source | None = None, days: int = 7) -> ResultsTable:
    """The table for one ``source``; without one, the desktop as soon as it has two profiles
    to compare, else PathBrain's own browser."""
    from . import kept_reads  # it imports this module

    since = datetime.now(timezone.utc) - timedelta(days=days)
    lab_metric = lab.lab_config(get_config(session)).smoothness_metric
    desktop = _desktop(session, days, lab_metric)
    chosen: Source = source or ("desktop" if len({x.fingerprint for x in desktop}) > 1 else "nas")
    loads, unread = (desktop, 0) if chosen == "desktop" else _nas(session, since)
    sites, rows = _desktop_rows(loads) if chosen == "desktop" else rows_from(loads)

    met, on_scale = _on_scale(session) if chosen == "desktop" else ({}, {})
    records = _records(chosen, met)
    # Said here, because a profile only a PC has measured is in no NAS ranking to look it up in.
    names = profile_names.names_for(session, [r.fingerprint for r in rows])
    settings = _settings_of(session, [r.fingerprint for r in rows])
    for r in rows:
        r.record = records[r.fingerprint]
        r.on_scale = on_scale[r.fingerprint] if r.fingerprint in on_scale else None
        r.name = names[r.fingerprint]
        stored = settings[r.fingerprint] if r.fingerprint in settings else None
        r.label = summarize(stored) if stored else ""
        r.is_sqm_off = is_sqm_off_profile(r.fingerprint, stored)
    if chosen == "desktop":
        kept_reads.save_if_grown()
    label, unit = _smoothness_words(chosen, lab_metric)
    return ResultsTable(
        source=chosen, sources=(["desktop"] if desktop else []) + ["nas"], days=days, sites=sites,
        smoothness_label=label, smoothness_unit=unit,
        rows=rows, unread_tests=unread, running=running(session))


def read_ahead() -> None:
    """Read the stored tests in, so the first person to look doesn't wait for it."""
    try:
        with session_scope() as session:
            if lab.lab_config(get_config(session)).decides_crown:
                build(session, source="desktop")
    except Exception:  # noqa: BLE001 - only a head start: the page reads them itself
        log.warning("The stored tests could not be read ahead", exc_info=True)


__all__ = ["CLEAR_SIGMA", "MIN_TESTS", "build", "read_ahead", "read_in", "rows_from", "running", "site_loads"]
