"""The desktop lab: real page loads measured on a powerful machine outside the NAS.

The NAS's headless Chromium is a weak instrument: a busy NAS moved scores about 30 times
more than the profiles did. The lab moves the measuring to a wired desktop. The field
recorder extension, in lab mode, asks PathBrain every 30 seconds whether a profile is live for
testing (:func:`current_window`). PathBrain answers with the run in progress once
it is the desktop's turn in it (`desktop.give_turn`), because a run is exactly the stretch of
time where one profile is applied and checked: the runner reads the firewall's fingerprint
at the start and fails the run if it moved by the end. The
desktop loads the lab sites in a window of its own, then posts what each load measured
(:func:`store_batch`).

So PathBrain only switches settings and keeps the books; the desktop does the measuring.
A sample counts only if its run completed and the sample was recorded inside the run's
window (:func:`summary`). Raw samples are append-only and never rewritten.

Off by default (``config["lab"]["enabled"]``). Nothing here touches the firewall.
"""
from __future__ import annotations

import functools
import re
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import Row, func, select
from sqlalchemy.orm import Session

from . import desktop, pc_keys, pc_links
from .background_load import condition_of
from .domain.head_to_head_rank import RankMeasure
from .domain.lab import (
    FLAG_WORDS,
    LAB_METRICS,
    PAINTS,
    SLOW_PAINTS,
    HeadToHead,
    LabBatch,
    LabConfig,
    LabDecision,
    LabRecord,
    LabRule,
    LabStored,
    LabSummary,
    LabSummaryRow,
    LabWindow,
    Lead,
    LoadStamp,
    Matchups,
    MetricMatch,
    PairResult,
    ReadingKey,
    SiteCall,
    SiteList,
    WindowReading,
)
from .domain.night import Placed
from .interpret.visual_fill import longest_freeze, wait_after_first_paint
from .lab_stats import clear_side as _clear
from .lab_stats import enough_pairs as _enough_pairs
from .logging_config import get_logger
from .models import AppConfig, LabSample, Run, RunStatus
from .settings_overrides import effective_fingerprint

log = get_logger("lab")



class BatchRefused(ValueError):
    """The batch names a run PathBrain doesn't have."""


def lab_config(config: dict) -> LabConfig:
    """The ``lab`` section over its defaults (a config without one is a lab that is off)."""
    return LabConfig.model_validate(config["lab"]) if "lab" in config else LabConfig()


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def current_window(session: Session, config: dict, *, device: str | None = None,
                   now: datetime | None = None) -> LabWindow:
    """The run in progress, if the lab is on and it is this desktop's turn in that run."""
    cfg = lab_config(config)
    if not cfg.enabled:
        return LabWindow(open=False, reason="lab_off")
    # Closed or open, the desktop learns which sites this lab tests, so its own test uses them.
    closed = functools.partial(LabWindow, open=False, sites=list(cfg.sites), settings=cfg.pages)
    now = now or datetime.now(timezone.utc)
    row = session.execute(
        select(Run, effective_fingerprint().label("fp")).where(Run.status == RunStatus.RUNNING)
        .order_by(Run.started_at.desc()).limit(1)
    ).first()
    run, fp = (row[0], row[1]) if row is not None else (None, None)
    if run is None or run.started_at is None:
        return closed(reason="no_run")
    if desktop.turn_run_id() != run.id:
        return closed(reason="nas_measuring")
    turn = desktop.turn()
    if turn is None or turn.device != device:
        return closed(reason="another_device")
    if now - as_utc(run.started_at) > timedelta(minutes=cfg.max_window_minutes):
        return closed(reason="run_too_old")
    if not fp:
        return closed(reason="profile_unknown")
    return LabWindow(open=True, window_id=run.id, fingerprint=fp,
                     sites=list(cfg.sites), loads_per_site=turn.loads_per_site or cfg.loads_per_site,
                     reason="run_in_progress", wait_ms=max(0, round(1000 * (turn.ready_at - time.monotonic()))),
                     stagger_ms=turn.stagger_ms,
                     forced=turn.forced or turn.any_time, settings=cfg.pages)


#: One round is stored at a time, so the same one sent twice at once can't slip past the check.
_storing = threading.Lock()


def store_batch(session: Session, batch: LabBatch, *, browser: str | None = None) -> LabStored:
    """Append the round's page loads, unchanged, against the run they measured, each stamped with
    what measured it. The PC sends a round again when the answer got lost: what is already stored
    stays as it is and is not stored twice."""
    with _storing:
        return _store(session, batch, browser)


def _store(session: Session, batch: LabBatch, browser: str | None) -> LabStored:
    from .config_store import get_config

    known = session.execute(select(Run.id).where(Run.id == batch.window_id)).scalar_one_or_none()
    if known is None:
        raise BatchRefused(f"no run {batch.window_id}")
    now = datetime.now(timezone.utc)
    links = pc_links.current(session)
    link = links[batch.device] if batch.device in links else None
    any_time, trial = desktop.was_any_time(batch.window_id), batch.device in pc_keys.trials(session)
    version, sites = desktop.measured_by(batch.window_id, batch.device)
    if sites is None:
        sites = lab_config(get_config(session)).sites
    have = session.execute(select(LabSample.seq, LabSample.record).where(
        LabSample.run_id == batch.window_id, LabSample.device.is_not_distinct_from(batch.device))).all()
    new = [(seq, rec) for seq, rec in enumerate(batch.records) if (seq, rec) not in have]
    for seq, rec in new:
        session.add(LabSample(received_at=now, run_id=batch.window_id, device=batch.device,
                              link=link, any_time=any_time, trial=trial, seq=seq, extension_version=version,
                              browser=browser, sites=sites, record=rec))
    session.commit()
    log.info("Lab: stored %d load(s) for run %s from %s%s", len(new), batch.window_id, batch.device or "an unnamed device",
             f"; {len(batch.records) - len(new)} were stored already" if len(new) < len(batch.records) else "")
    return LabStored(stored=len(new), window_id=batch.window_id)


_BROWSERS = (("Edge", re.compile(r"Edg/(\d+)")), ("Chrome", re.compile(r"Chrome/(\d+)")))


def browser_of(user_agent: str | None) -> str | None:
    """The browser and its main version, from what it sends with every request. None: neither Edge
    nor Chrome, so it isn't known."""
    for name, pattern in _BROWSERS:
        if found := pattern.search(user_agent or ""):
            return f"{name} {found[1]}"
    return None


def _parse(ts: str) -> datetime | None:
    try:
        return as_utc(datetime.fromisoformat(ts.replace("Z", "+00:00")))
    except ValueError:
        return None


#: The runs whose loads are judged: ordinary ones, and all-day testing's, measured on a PC alone.
JUDGED = (RunStatus.COMPLETE, RunStatus.PC_ONLY)
#: The condition of loads measured while someone may have been using the PC (`testing_hours`).
IN_USE = "in_use"


def load_condition(run: Run, sample: LabSample) -> str | None:
    """The condition a load was measured under: the run's background load, and whether someone may
    have been using the PC. Only windows of one condition are ever paired, so loads made beside
    somebody's work never meet idle ones, and never reach the crown (`CROWN_CONDITION`)."""
    load = condition_of(run.background_load)
    if not sample.any_time:
        return load
    return IN_USE if load is None else f"{load}:{IN_USE}"


#: Runs whose page loads count for the profile they ran on: finished, with the firewall's settings
#: read before and after. Head-to-heads take ``JUDGED`` ones only (`window_readings`): a forced
#: test has no back-to-back partner, and someone may have been using the PC. A first look is one
#: test each, for deciding where to look next (`first_look`), not for picking a winner. A trial
#: night (`nas_trial`) judges the NAS, not the profiles.
FINISHED = (*JUDGED, RunStatus.FORCED, RunStatus.FIRST_LOOK, RunStatus.NAS_TRIAL)


def why_not_counted(rec: LabRecord, run: Run, fingerprint: str | None) -> str | None:
    """Why this page load is unusable, in words, or None when it counts for its profile. The
    one rule every lab reading applies: the run finished (`FINISHED`) under a known profile, the
    load was recorded inside it, the page was visible while it painted, and the extension flagged
    nothing else wrong (`FLAG_WORDS`). Being slow is never a reason: a slow load is a result."""
    if run.status == RunStatus.STAGGER_TRIAL:
        return "an experiment with how pages are loaded"
    if run.status not in FINISHED or not fingerprint:
        return "its test stopped early"
    at = _parse(rec.recorded_at)
    start, end = as_utc(run.started_at), as_utc(run.finished_at)
    if at is None or start is None or end is None or not (start <= at <= end):
        return "recorded outside its test"
    if rec.hidden_before_paint:
        return FLAG_WORDS["hidden"]
    if rec.flags:
        return FLAG_WORDS[rec.flags[0]]  # the extension puts the root cause first
    return None


#: A site that takes this long to start answering has stalled. Usually it is 0.06 to 0.4 s.
STALLED_MS = 2000.0


def hiccup(rec: LabRecord, run: Run, fingerprint: str | None) -> str | None:
    """Why the test this load is from can't be half of a head-to-head, or None when all is well: the load
    failed (`why_not_counted`) or its site stalled. A page the PC only drew too slowly did load, so just
    that load and its match are left out (`_matched`): pairs with one agree as well as those without."""
    if rec.flags and set(rec.flags) == {"slow_drawing"}:
        rec = rec.model_copy(update={"flags": []})
    if (why := why_not_counted(rec, run, fingerprint)) is not None:
        return why
    return "the site took too long to answer" if rec.ttfb_ms is not None and rec.ttfb_ms > STALLED_MS else None


def summary(session: Session, *, days: int = 7, now: datetime | None = None) -> LabSummary:
    """Median FCP and LCP per (profile, load condition) over the last ``days``.

    A sample counts only if its run finished (so the profile held for the whole run) and
    it was recorded between the run's start and finish, and only if the page painted while
    visible (``hidden_before_paint`` loads are dropped)."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id)
        .where(Run.status.in_(FINISHED), LabSample.received_at >= since, LabSample.trial.is_(False))
    ).all()
    groups: dict[tuple[str, str | None], dict] = {}
    for sample, run, fp in once(rows):
        rec = sample.record
        if why_not_counted(rec, run, fp):
            continue
        key = (fp, load_condition(run, sample))
        g = groups.setdefault(key, {"runs": set(), "first": [], "largest": [], "loads": 0})
        g["runs"].add(run.id)
        g["loads"] += 1
        # The extension's record fields, as measured; not a crown choice.
        if rec.fcp_ms is not None:
            g["first"].append(rec.fcp_ms)
        if rec.lcp_ms is not None:
            g["largest"].append(rec.lcp_ms)
    out = [
        LabSummaryRow(
            fingerprint=fp, condition=cond, windows=len(g["runs"]), loads=g["loads"],
            fcp_ms_median=round(median(g["first"]), 1) if g["first"] else None,
            lcp_ms_median=round(median(g["largest"]), 1) if g["largest"] else None,
        )
        for (fp, cond), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))
    ]
    return LabSummary(days=days, rows=out)


#: The condition that decides the crown: an idle PC on a link with no background load. Loaded
#: windows are judged too, on request, but separately: they never reach the crown.
CROWN_CONDITION = None


#: How each per-page lab metric is read from one page load (the extension's record, raw).
_FROM_RECORD = {
    "largest_paint": lambda r: r.lcp_ms,
    "first_paint": lambda r: r.fcp_ms,
    "time_to_first_byte": lambda r: r.ttfb_ms,
    "layout_shift": lambda r: r.cls,
    "blocking_time": lambda r: r.long_tasks.blocking_ms if r.long_tasks else None,
    "long_task_time": lambda r: r.long_tasks.total_ms if r.long_tasks else None,
    "long_task_count": lambda r: r.long_tasks.count if r.long_tasks else None,
    "wait_after_first_paint": wait_after_first_paint,
    "longest_freeze": longest_freeze,
}


#: Where the site list for loads from before stamps is kept (`lab_pairs.fill_from_past`).
SITES_BEFORE_STAMPS = "lab_sites_before_stamps"


def sites_before_stamps(session: Session) -> list[str]:
    """The site list for loads that carry none: the one in force when stamps began, so editing the
    list since then never regroups them."""
    from .config_store import get_config

    row = session.scalar(select(AppConfig).where(AppConfig.key == SITES_BEFORE_STAMPS))
    return lab_config(get_config(session)).sites if row is None else SiteList.model_validate(row.value).sites


def _site_of(host: str, sites: list[str]) -> str:
    """The lab site a page belongs to (www.wikipedia.org and en.wikipedia.org are both
    wikipedia.org), or the host itself when it is on no configured site."""
    return next((s for s in sites if host == s or host.endswith("." + s)), host)


def _with_loads(w: WindowReading, passes: dict[str, dict[str, dict[int, float]]]) -> WindowReading:
    """The window judged on ``passes`` alone: its medians and slowest loads come from them."""
    return w.model_copy(update={
        "passes": passes,
        "sites": {site: {m: median(v.values()) for m, v in by_metric.items() if v}
                  for site, by_metric in passes.items() if any(by_metric.values())},
        "slowest": {site: {slow: max(by_metric[m].values()) for m, slow in zip(PAINTS, SLOW_PAINTS)
                           if m in by_metric and len(by_metric[m]) > 1}
                    for site, by_metric in passes.items()}})


def _matched(x: WindowReading, y: WindowReading) -> tuple[WindowReading, WindowReading]:
    """Two windows cut to the loads both have: a load left out of one takes its match, the
    same visit to the same site, out of the other. So neither side is judged on more loads."""
    def cut(w: WindowReading, other: WindowReading) -> WindowReading:
        kept = {site: {m: {n: v for n, v in loads.items() if n in other.passes[site][m]}
                       for m, loads in by_metric.items() if m in other.passes[site]}
                for site, by_metric in w.passes.items() if site in other.passes}
        return _with_loads(w, kept)

    return cut(x, y), cut(y, x)


#: Each finished test's reading, as JSON, with what it was read from. Page loads are append-only,
#: so it holds until another load arrives for that test or its run is changed.
#: By run and whose loads: a trial night's run has the PC's and those of the device on trial.
_read: dict[tuple[int, bool], tuple[ReadingKey, str]] = {}


def once(rows: Iterable[Row]) -> Iterator[Row]:
    """``(sample, …)`` rows without a load that was stored twice, which `store_batch` did before it
    checked."""
    seen: set[tuple] = set()
    for row in rows:
        s = row[0]
        key = (s.run_id, s.device, s.seq, s.record.host, s.record.recorded_at)
        if key not in seen:
            seen.add(key)
            yield row


def window_readings(session: Session, fingerprints: set[str] | None, *, days: int = 0,
                    now: datetime | None = None, statuses: Collection[RunStatus] = JUDGED,
                    run_ids: Collection[int] | None = None, trial: bool = False) -> list[WindowReading]:
    """Each completed run's per-site medians, oldest first, for the head-to-heads: a forced
    test's loads count for its profile but never reach this. Only loads that count
    (`summary`'s rules) go into a median. ``days`` 0 reads all of them. Read from raw; nothing
    derived is stored that a later change could make stale. ``trial``: those of the device on trial
    instead."""
    return readings(session, reading_keys(session, fingerprints, days=days, now=now, statuses=statuses, run_ids=run_ids,
                                          trial=trial), trial=trial)


def reading_keys(session: Session, fingerprints: set[str] | None, *, days: int = 0, now: datetime | None = None,
                 statuses: Collection[RunStatus] = JUDGED, run_ids: Collection[int] | None = None,
                 trial: bool = False) -> Mapping[int, ReadingKey]:
    """`window_readings`' tests without reading a load: what each one's reading would be made from. While that
    stays the same, so does anything worked out from the reading."""
    fp = effective_fingerprint().label("fp")
    tests = (select(Run.id, Run.status, Run.finished_at, fp, func.count(LabSample.id), func.max(LabSample.id))
             .join(LabSample, LabSample.run_id == Run.id).where(Run.status.in_(statuses), LabSample.trial.is_(trial)).group_by(Run.id))
    if days:
        tests = tests.where(Run.started_at >= (now or datetime.now(timezone.utc)) - timedelta(days=days))
    if run_ids is not None:
        tests = tests.where(Run.id.in_(run_ids))
    unstamped = sites_before_stamps(session)
    return {row[0]: ReadingKey(row.fp, (*row[1:], *unstamped)) for row in session.execute(tests)
            if row.fp and (fingerprints is None or row.fp in fingerprints)}


def readings(session: Session, keys: Mapping[int, ReadingKey], *, trial: bool = False) -> list[WindowReading]:
    """The readings of these tests (`reading_keys`), oldest first."""
    unstamped = sites_before_stamps(session)
    new = [rid for rid, key in keys.items() if (rid, trial) not in _read or _read[rid, trial][0] != key]
    for i in range(0, len(new), 200):
        batch = new[i:i + 200]
        fresh = {w.window_id: w for w in _read_tests(session, batch, unstamped, trial)}
        for rid in batch:
            _read[rid, trial] = (keys[rid], fresh[rid].model_dump_json() if rid in fresh else "")
    out = [WindowReading.model_validate_json(_read[rid, trial][1]) for rid in keys if _read[rid, trial][1]]
    return sorted(out, key=lambda w: (w.started_at, w.window_id))


def _read_tests(session: Session, run_ids: Collection[int], unstamped: list[str], trial: bool) -> list[WindowReading]:
    """These runs' readings from their raw loads. A run with no load that counts has none."""
    rows = session.execute(
        select(LabSample, Run, effective_fingerprint().label("fp"))
        .join(Run, LabSample.run_id == Run.id).where(Run.id.in_(run_ids), LabSample.trial.is_(trial)).order_by(LabSample.id)
    ).all()
    runs: dict[int, tuple[Run, str, LabSample]] = {}
    values: dict[int, dict[str, dict[str, dict[int, float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(dict)))
    place: Counter[tuple[int, str]] = Counter()
    hiccups: dict[int, str] = {}
    for sample, run, fp in once(rows):
        rec = sample.record
        site = _site_of(rec.host, sample.sites or unstamped)
        nth = place[(run.id, site)]
        place[(run.id, site)] += 1  # a load that doesn't count still takes its place
        if (why := hiccup(rec, run, fp)) is not None:
            hiccups.setdefault(run.id, f"{site}: {why}")
        if why_not_counted(rec, run, fp):
            continue
        runs[run.id] = (run, fp, sample)
        for m, read in _FROM_RECORD.items():
            v = read(rec)
            if v is not None:
                values[run.id][site][m][nth] = float(v)
    out: list[WindowReading] = []
    for run_id, (run, fp, sample) in runs.items():
        probe = [ms for _t, ms in run.background_load.probe_ms] if run.background_load else []
        out.append(_with_loads(WindowReading(
            window_id=run_id, fingerprint=fp, condition=load_condition(run, sample),
            started_at=as_utc(run.started_at), device=sample.device, link=sample.link, way=sample.record.way,
            stamp=LoadStamp(extension_version=sample.extension_version, browser=sample.browser, sites=sample.sites),
            latency_under_load=median(probe) if probe else None,
            hiccup=hiccups[run_id] if run_id in hiccups else None), values[run_id]))
    return out


def comparable(x: WindowReading, y: WindowReading) -> tuple[WindowReading, WindowReading] | None:
    """Two tests cut to the loads both have, or None when their gap would not be the profiles'.
    Both must come from the same PC, connected the same way, under one condition, measured by the
    same extension, browser and site list, and every page must have loaded in both: when one
    failed or stalled (`hiccup`), the pair is out and is run again. A version nobody recorded is no known
    difference, so pairs from before the stamps count like any other."""
    if (x.device, x.link, x.way, x.condition) != (y.device, y.link, y.way, y.condition) or x.stamp.differs(y.stamp):
        return None
    if x.hiccup or y.hiccup:
        return None
    x, y = _matched(x, y)
    return (x, y) if set(x.sites) & set(y.sites) else None


# ── Judging one matchup ───────────────────────────────────────────────────────────────


def _gap_pct(a: float, b: float) -> float:
    """b minus a as a percent of their mean: positive means a was better. Symmetric, and it
    holds for a metric that can be 0 (layout shift, blocking time)."""
    return 200 * (b - a) / (a + b) if a + b > 0 else 0.0


def _paint_distance(a: Mapping[str, float], b: Mapping[str, float]) -> float | None:
    """How much further b sits from the best of both paints than a does, on one site: each
    side's percent behind the faster first and largest paint, combined as a distance."""
    if any(m not in a or m not in b or min(a[m], b[m]) <= 0 for m in PAINTS):
        return None
    best = {m: min(a[m], b[m]) for m in PAINTS}
    away = [sum(((side[m] - best[m]) / best[m] * 100) ** 2 for m in PAINTS) ** 0.5 for side in (a, b)]
    return away[1] - away[0]


def _over_sites(gaps: Collection[float]) -> float | None:
    """One pair's gap: the median over its sites. A site where both sides were equal (no
    layout shift on either) says nothing, so it does not drown the sites that differ."""
    if not gaps:
        return None
    return median([g for g in gaps if g] or [0.0])


def _judge(pairs: list[tuple[WindowReading, WindowReading]], a: str, b: str, *, days: int,
           condition: str | None, smoothness: str | None, rule: LabRule = "typical",
           grade: Sequence[RankMeasure] = ()) -> HeadToHead:
    """Judge a against b, each metric on its own.

    In every pair, each site is compared only with itself; the pair's gap is the median over
    its sites, and the paired test runs over the pairs. The crown's questions are first
    paint, largest paint and smoothness, never blended. Whoever is clearly better on one and
    clearly worse on none wins. When the two paints split, the one clearly nearer both bests
    wins; any other split is a trade-off with no winner.

    Under the "typical_and_slow" ``rule`` each paint's slowest load per site and round is one
    more question, and nobody wins while clearly worse on any one site. The site check reuses
    the limit of the whole-match questions: more sites can only refuse a win, never make one.

    A ``grade`` a person chose (`grade_rule`) replaces all of that with one question: who is
    clearly better on it."""
    from . import head_to_head_rank

    slow_too = rule == "typical_and_slow"
    judged_on = [*PAINTS, *(SLOW_PAINTS if slow_too else ()), *([smoothness] if smoothness else [])]
    pct: dict[str, list[float]] = defaultdict(list)
    raw: dict[str, list[float]] = defaultdict(list)
    by_site: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    distances: list[float] = []
    results: list[PairResult] = []
    for wa, wb in pairs:
        shared = sorted(set(wa.sites) & set(wb.sites))
        found: dict[str, float] = {}
        for m in (*_FROM_RECORD, *SLOW_PAINTS):
            of_a, of_b = (wa.slowest, wb.slowest) if m in SLOW_PAINTS else (wa.sites, wb.sites)
            both = [(s, of_a[s][m], of_b[s][m]) for s in shared
                    if s in of_a and s in of_b and m in of_a[s] and m in of_b[s]]
            gap = _over_sites([_gap_pct(va, vb) for _s, va, vb in both])
            if gap is None:
                continue
            found[m] = gap
            raw[m].append(_over_sites([vb - va for _s, va, vb in both]) or 0.0)
            for s, va, vb in both:
                by_site[m][s].append(_gap_pct(va, vb))
        if wa.latency_under_load is not None and wb.latency_under_load is not None:
            found["latency_under_load"] = _gap_pct(wa.latency_under_load, wb.latency_under_load)
            raw["latency_under_load"].append(wb.latency_under_load - wa.latency_under_load)
        for m, gap in found.items():
            pct[m].append(gap)
        apart = _over_sites([d for d in (_paint_distance(wa.sites[s], wb.sites[s]) for s in shared)
                             if d is not None])
        if apart is not None:
            distances.append(apart)
        results.append(PairResult(a_window=wa.window_id, b_window=wb.window_id, sites=shared,
                                  gaps_pct={m: round(g, 2) for m, g in found.items()}))
    metrics = [MetricMatch(
        metric=m, pairs=len(pct[m]), a_wins=sum(g > 0 for g in pct[m]), b_wins=sum(g < 0 for g in pct[m]),
        ties=sum(g == 0 for g in pct[m]),
        gap_pct=round(median(pct[m]), 2) if pct[m] else None,
        gap=round(median(raw[m]), 3) if raw[m] else None,
        sites={s: round(median(v), 2) for s, v in sorted(by_site[m].items())},
        call=_clear(pct[m], len(judged_on))) for m in (*LAB_METRICS, *SLOW_PAINTS)]
    site_calls = [SiteCall(site=s, metric=m, better=call, gap_pct=round(median(gaps), 2))
                  for m in judged_on for s, gaps in sorted(by_site[m].items())
                  if (call := _clear(gaps, len(judged_on))) != "unclear"]

    calls = {m.metric: m.call for m in metrics if m.metric in judged_on}
    better = {call for call in calls.values() if call != "unclear"}
    enough = _enough_pairs(len(judged_on))
    winner = better.pop() if len(better) == 1 else None
    if winner:
        outcome = "won"
    elif better:
        outcome = "trade_off"
        nearest = _clear(distances, len(judged_on))
        others = {call for m, call in calls.items() if m not in PAINTS}
        if nearest != "unclear" and calls["first_paint"] != calls["largest_paint"] \
                and "unclear" not in (calls["first_paint"], calls["largest_paint"]) \
                and others <= {"unclear", nearest}:
            outcome, winner = "won", nearest
    else:
        outcome = "unclear" if len(pairs) >= enough else "too_few_pairs"
    if slow_too and winner and any(c.better != winner for c in site_calls):
        outcome, winner = "trade_off", None
    if grade:
        by_grade = _graded(pairs, grade)
        metrics.append(by_grade)
        judged_on, site_calls, enough = [by_grade.metric], [], _enough_pairs(1)
        winner = by_grade.call if by_grade.call != "unclear" else None
        outcome = "won" if winner else "unclear" if by_grade.pairs >= enough else "too_few_pairs"
    ahead = median(head_to_head_rank.rule_match(pairs, grade or head_to_head_rank.DEFAULT_RULE).gaps or [0.0])
    return HeadToHead(
        a=a, b=b, days=days, condition=condition, rule=rule, grade=list(grade), judged_on=judged_on, pairs=len(pairs),
        enough_pairs=enough, outcome=outcome, winner=winner,
        leader="a" if ahead > 0 else "b" if ahead < 0 else None,
        paint_distance_pct=round(median(distances), 2) if distances else None,
        metrics=metrics, site_calls=site_calls, results=results)


def _graded(pairs: list[tuple[WindowReading, WindowReading]], grade: Sequence[RankMeasure]) -> MetricMatch:
    """One matchup on a chosen grading rule, as one more metric named after the rule."""
    from . import head_to_head_rank

    gaps = head_to_head_rank.rule_match(pairs, grade).gaps
    return MetricMatch(
        metric=head_to_head_rank.label(grade), pairs=len(gaps), a_wins=sum(g > 0 for g in gaps),
        b_wins=sum(g < 0 for g in gaps), ties=sum(g == 0 for g in gaps),
        gap_pct=round(median(gaps), 2) if gaps else None, call=_clear(gaps, 1))


class SmoothnessRefused(ValueError):
    """The smoothness measure asked for is not one the lab reads from a page."""


def _smoothness(session: Session, asked: str | None) -> str | None:
    """The smoothness measure: the one asked for ("none" leaves smoothness out), else the
    configured one."""
    from .config_store import get_config

    if asked is None:
        return lab_config(get_config(session)).smoothness_metric
    if asked == "none":
        return None
    if asked not in _FROM_RECORD or asked in PAINTS:
        raise SmoothnessRefused(f"the lab has no smoothness measure called {asked!r}")
    return asked


def _rule(session: Session) -> LabRule:
    from .config_store import get_config

    return lab_config(get_config(session)).rule


def head_to_head(session: Session, a: str, b: str, *, days: int | None = None, condition: str | None = CROWN_CONDITION,
                 smoothness: str | None = None, rule: LabRule | None = None,
                 now: datetime | None = None) -> HeadToHead:
    """Profile a against profile b over their stored pairs (`lab_pairs`) under one load
    ``condition`` (None: an ordinary link), judged by `_judge`. Judged from raw on every
    read, so another ``smoothness`` measure or ``rule`` (None: the configured one) re-judges
    all past testing. Asking for either sets a chosen grading rule (`grade_rule`) aside. ``days`` None: the look-back in force."""
    from . import grade_rule, lab_pairs

    days = grade_rule.look_back(session) if days is None else days
    grade = grade_rule.current(session) if smoothness is None and rule is None else ()
    found = lab_pairs.matches(session, days=days, condition=condition, profiles={a, b}, now=now)
    pairs = found[a, b] if (a, b) in found else [(y, x) for x, y in found[b, a]] if (b, a) in found else []
    return _judge(pairs, a, b, days=days, condition=condition,
                  smoothness=_smoothness(session, smoothness), rule=rule or _rule(session), grade=grade)


def matchups(session: Session, *, days: int | None = None, condition: str | None = CROWN_CONDITION,
             rule: LabRule | None = None, grade: Sequence[RankMeasure] | None = None,
             against: str | None = None, now: datetime | None = None) -> Matchups:
    """Every two profiles with stored pairs under ``condition``, each judged as in
    `head_to_head`; with ``against``, only that profile's. ``grade`` tries a grading rule (empty: the standard one); None takes the one
    in force, and the same goes for ``days`` (0: every pair)."""
    from . import grade_rule, lab_pairs

    days = grade_rule.look_back(session) if days is None else days
    if grade is None:
        grade = grade_rule.current(session) if rule is None else ()
    smoothness, rule = _smoothness(session, None), rule or _rule(session)
    out = Matchups(days=days, condition=condition, grade=list(grade))
    for (a, b), pairs in lab_pairs.matches(session, days=days, condition=condition, against=against, now=now).items():
        out.matchups.append(_judge(pairs, a, b, days=days, condition=condition, smoothness=smoothness,
                                   rule=rule, grade=grade))
    return out


def crown_matchups(session: Session) -> Matchups:
    """The matchups the crown is decided from: an ordinary link, by the rule in force."""
    return matchups(session)


# ── The crown ─────────────────────────────────────────────────────────────────────────

METRIC_WORDS = {"first_paint": "first paint", "largest_paint": "largest paint",
                "time_to_first_byte": "time to first byte", "layout_shift": "layout shift",
                "blocking_time": "blocking time", "long_task_time": "long task time",
                "long_task_count": "long tasks",
                "wait_after_first_paint": "wait after first paint", "longest_freeze": "longest freeze",
                "first_paint_slowest": "slowest first paint",
                "largest_paint_slowest": "slowest largest paint"}


def describe(h: HeadToHead, fp: str) -> str:
    """How ``fp`` did in this matchup, one measure at a time with its size, so a tie is
    never read as "no difference"."""
    sign = 1 if fp == h.a else -1
    parts = []
    for m in h.metrics:
        if m.metric not in h.judged_on or m.gap_pct is None:
            continue
        gap = m.gap_pct * sign
        wins = m.a_wins if fp == h.a else m.b_wins
        size = f"{abs(gap):.0f}% {'better' if gap > 0 else 'worse'}" if gap else "even"
        parts.append(f"{METRIC_WORDS[m.metric] if m.metric in METRIC_WORDS else m.metric} {size} ({wins} of {m.pairs}"
                     f"{'' if m.call != 'unclear' else ', not settled'})")
    if h.rule == "typical_and_slow" and not h.grade:
        worse = [c for c in h.site_calls if (c.better == "a") != (fp == h.a)]
        parts += [f"clearly worse on {c.site} ({METRIC_WORDS[c.metric]} {abs(c.gap_pct):.0f}%)" for c in worse]
    return ", ".join(parts)


def in_the_last(days: int) -> str:
    """" in the last 7 days", or nothing when every pair counts."""
    return f" in the last {days} days" if days else ""


def decide(placed: Sequence[Placed], met: Collection[tuple[str, str]], rule: Sequence[RankMeasure],
           names: Mapping[str, str], barred: Collection[str] = ()) -> LabDecision:
    """Who the winner is: whoever is in front, by any margin (Josh, 2026-12-27: "If a pair is 0.001%
    better, crown it. If that changes later, move it back").

    ``placed`` and ``met`` (the head-to-heads played) are `head_to_head_rank.scale`'s, where every
    profile the PC compared has a place. ``barred`` profiles are left out (SQM off, when the
    methodology keeps it from winning)."""
    from . import head_to_head_rank

    found = [p for p in placed if p.fingerprint not in barred]
    if not found:
        return LabDecision(detail="the PC hasn't compared two profiles yet")

    def name(fp: str) -> str:
        return names[fp] if fp in names else fp[:8]

    best = found[0]
    if len(found) == 1:
        return LabDecision(fingerprint=best.fingerprint, detail="the only profile that can win so far")
    second = found[1]
    played = {fp for two in met if best.fingerprint in two for fp in two}
    lead = Lead(runner_up=second.fingerprint, profiles=len(found), pairs=best.pairs,
                unmet=sum(p.fingerprint not in played for p in found[1:]),
                pct=round(head_to_head_rank.percent(second.behind_pct - best.behind_pct, rule), 6),
                behind={m: round(second.behind[m] - best.behind[m], 3) for m in rule})
    return LabDecision(fingerprint=best.fingerprint, lead=lead, detail=(
        f"in front of {len(found) - 1} other profile{'s' if len(found) > 2 else ''} on {head_to_head_rank.label(rule)}, "
        f"{lead.pct:.2g}% ahead of {name(second.fingerprint)}"))
