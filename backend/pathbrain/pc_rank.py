"""Which test PC is best, so PathBrain can pick one itself.

A PC reports about once a day, while nobody uses it and nothing is being measured
(:func:`due`): its processor, cores and memory, a fixed piece of work timed in its browser, and
a short burst of small requests plus one download from this server. That last part is the
connection PathBrain really has to the PC, wired or not.

The score multiplies what matters to loading pages, so one weak part can't hide behind the
others. Speed counts most of the specs (a page load is mostly one busy core); a jumpy or slow
connection takes away from it. Once every ranked PC has enough page loads, how much its loads
of one site differ within a round counts too, and squared: small differences between profiles
are found by a steady machine, not a fast one. A PC marked as on Wi-Fi comes after every other
one, whatever its score (`pc_links`).

Reports are kept as sent and the score is worked out on read, so a better formula re-ranks the
PCs from what they already said. `desktop` holds the resulting scores and gives out the turns.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median, quantiles

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import coordinator, desktop, job_queue, pc_links, testing_hours
from .domain.devices import MachineReport, PcRank
from .domain.lab import LabConfig
from .lab import as_utc
from .logging_config import get_logger
from .models import LabSample, PcReport, Run, RunStatus

log = get_logger("pc_rank")

#: The speed check this build's extension runs (``lib/machine.js``). Bump both together.
CHECK = 1
#: Work units a second on that check that count as 100, so scores are easy to read. A cloud
#: machine with a 2.1 GHz server processor does about 20,000. It moves no PC past another.
TYPICAL_SPEED = 25_000.0
#: Ask again after this long: a laptop on battery or a new cable changes the answer.
REPORT_EVERY = timedelta(hours=24)
#: Read this many of a PC's latest reports, so one taken at a bad moment can't move it.
RECENT = 5
#: Leave this long for one PC's report before asking another, so they don't share the line.
ONE_AT_A_TIME = timedelta(seconds=20)
#: The download a PC times.
DOWNLOAD_BYTES = 16 * 1024 * 1024
#: Rounds of one site a PC needs before its steadiness counts, and how many loads to read.
STEADY_GROUPS = 20
STEADY_LOADS = 600

_lock = threading.Lock()
_ranks: list[PcRank] | None = None  # None: not worked out since the start
_last_report: dict[str | None, datetime] = {}
_asked_at: datetime | None = None


def reset() -> None:
    """Forget what was worked out (tests)."""
    global _ranks, _asked_at
    with _lock:
        _ranks = _asked_at = None
        _last_report.clear()


def _spread(session: Session, device: str | None) -> float | None:
    """How far apart this PC's loads of one site are within a round, as a share of the median,
    typically. None until it has measured enough."""
    groups: dict[tuple[int, str], list[float]] = defaultdict(list)
    for run_id, rec in session.execute(
            select(LabSample.run_id, LabSample.record).join(Run, LabSample.run_id == Run.id)
            .where(LabSample.device == device, Run.status == RunStatus.COMPLETE)
            .order_by(LabSample.id.desc()).limit(STEADY_LOADS)):
        if rec.lcp_ms:
            groups[(run_id, rec.host)].append(rec.lcp_ms)
    shares = [(max(v) - min(v)) / median(v) for v in groups.values() if len(v) > 1]
    return median(shares) if len(shares) >= STEADY_GROUPS else None


def _middle(values: list[float]) -> float | None:
    return median(values) if values else None


def _jitter(reports: list[MachineReport]) -> float | None:
    """How far above their median a PC's slower requests to PathBrain usually are, in ms."""
    return _middle([quantiles(r.request_ms, n=10)[8] - median(r.request_ms)
                    for r in reports if len(r.request_ms) > 1])


def _score(reports: list[MachineReport], spread: float | None) -> tuple[float, list[str]]:
    """One PC's score and what it rests on. A part it couldn't report counts as typical, and
    is named, so a missing number never reads as a bad one."""
    latest = reports[0]
    speed = _middle([max(r.speed) for r in reports if r.speed])
    typical_ms = _middle([median(r.request_ms) for r in reports if r.request_ms])
    jitter = _jitter(reports)
    mbps = _middle([r.download_bytes * 8 / 1000 / r.download_ms for r in reports
                    if r.download_bytes and r.download_ms])
    gb = latest.memory_bytes / 1024 ** 3 if latest.memory_bytes else None
    score = 100.0
    why: list[str] = [latest.cpu] if latest.cpu else []
    score *= ((speed or TYPICAL_SPEED) / TYPICAL_SPEED) ** 0.5
    score *= ((latest.cores or 8) / 8) ** 0.25 * ((gb or 16) / 16) ** 0.25
    why.append(f"{latest.cores} cores" if latest.cores else "cores unknown")
    why.append(f"{gb:.0f} GB memory" if gb else "memory unknown")
    why.append(f"speed check {100 * speed / TYPICAL_SPEED:,.0f}" if speed else "no speed check")
    if typical_ms is not None and jitter is not None:
        score /= 1 + max(0.0, jitter) / 10
        why.append(f"{typical_ms:.1f} ms to PathBrain, usually within {max(0.0, jitter):.1f} ms of that")
    if mbps is not None:
        score *= min(1.0, mbps / 1000) ** 0.5
        why.append(f"{mbps:,.0f} Mbps to PathBrain")
    if spread is not None:
        score /= (1 + spread) ** 2
        why.append(f"loads of one site differ by about {spread:.0%}")
    return score, why


def refresh(session: Session) -> list[PcRank]:
    """Work the ranking out again, best first, and hand the scores to `desktop`."""
    global _ranks
    reports: dict[str | None, list[MachineReport]] = {}
    seen: dict[str | None, datetime] = {}
    for device in session.scalars(select(PcReport.device).distinct()):
        rows = session.scalars(select(PcReport).where(PcReport.device == device)
                               .order_by(PcReport.id.desc()).limit(RECENT)).all()
        seen[device] = as_utc(rows[0].at)
        same = [r.report for r in rows if r.report.check == CHECK]
        if same:
            reports[device] = same
    spreads = {d: _spread(session, d) for d in reports} if len(reports) > 1 else {}
    # Only when every one has it: otherwise the PC that measures would be marked down for it.
    fair = bool(spreads) and all(v is not None for v in spreads.values())
    scored = {d: _score(rs, spreads[d] if fair else None) for d, rs in reports.items()}
    links = pc_links.current(session)
    order = sorted(scored, key=lambda d: (d in links and links[d] == "wifi", -scored[d][0], d or ""))
    ranks = [PcRank(device=d, place=i, of=len(order), score=round(scored[d][0]), why=scored[d][1],
                    looks=pc_links.guess(_jitter(reports[d][:1])))
             for i, d in enumerate(order, 1)]
    with _lock:
        _ranks = ranks
        _last_report.clear()
        _last_report.update(seen)
    desktop.set_scores({d: s for d, (s, _why) in scored.items()})
    pc_links.load(session)
    testing_hours.load(session)
    return ranks


def ranks(session: Session) -> list[PcRank]:
    """Every PC that has reported, best first. Worked out once per start and on each report."""
    with _lock:
        known = _ranks
    return known if known is not None else refresh(session)


def store(session: Session, report: MachineReport) -> None:
    """Keep a report and rank again."""
    session.add(PcReport(at=datetime.now(timezone.utc), device=report.device, report=report))
    session.commit()
    mine = next((r for r in refresh(session) if r.device == report.device), None)
    log.info("PC report from %s: %s", report.device or "an unnamed device",
             f"place {mine.place} of {mine.of}, score {mine.score}" if mine else "an older speed check, not ranked")


def due(device: str | None, idle: str | None, can_report: bool, cfg: LabConfig, now: datetime | None = None) -> bool:
    """Should this PC report now? Never while anything is measured or about to be, nor while
    someone uses the PC: either would spoil the report, and the report a measurement.
    ``can_report``: its extension knows how."""
    global _asked_at
    now = now or datetime.now(timezone.utc)
    if not can_report or not cfg.enabled or idle not in ("idle", "locked") or coordinator.busy() or job_queue.pending():
        return False
    with _lock:
        if device in _last_report and now - _last_report[device] < REPORT_EVERY:
            return False
        if _asked_at is not None and now - _asked_at < ONE_AT_A_TIME:
            return False
        _asked_at = now
        return True
