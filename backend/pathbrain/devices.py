"""Every machine that can run tests, in one list: the PathBrain server and each PC.

PCs come to PathBrain (their extension asks for work every 30 seconds); nothing here reaches
out to or scans the network. A PC is listed if it checked in since PathBrain started
(`desktop.connected`) or ever sent page loads (``lab_samples``), so a restart or a PC that is
switched off does not drop it from the list. Read-only."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from . import desktop, device_times, extension_package, forced_test, pc_keys, pc_links, pc_rank, test_plans, testing_hours
from .domain.devices import DevicesView, RoundEstimate, TestDevice
from .domain.lab import LAB_METRICS, LabConfig
from .lab import METRIC_WORDS, as_utc
from .models import LabSample, Run, RunStatus
from .plugins import iter_plugins

#: Measured by the server's probe during a loaded test, not by the PC (`lab.window_readings`).
_NOT_FROM_A_PAGE = "latency_under_load"
#: What the server measures, by plugin, in words. ``portable`` is left out: it is the Away test's
#: pages in the same headless browser.
SERVER_MEASURES = {"browser": "page loads (headless browser)", "icmp": "ping", "dns": "DNS lookups",
                   "tcp": "TCP connect", "tls": "TLS handshake", "http": "downloads"}


def _server(session: Session, cfg: LabConfig) -> TestDevice:
    running = session.scalars(select(Run).where(Run.status == RunStatus.RUNNING)
                              .order_by(Run.started_at.desc()).limit(1)).first()
    # Both from the index on status and time: the latest finish over every run reads the whole table.
    tests = session.scalar(select(func.count()).select_from(Run).where(Run.status == RunStatus.COMPLETE)) or 0
    last = session.scalar(select(Run.finished_at).where(Run.status == RunStatus.COMPLETE)
                          .order_by(Run.created_at.desc()).limit(1))
    state = "idle"
    if running is not None:
        state = "waiting" if desktop.turn_run_id() == running.id else "measuring"
    return TestDevice(kind="server", name="NAS (PathBrain server)", state=state, joins_next_test=True,
                      seconds_left=device_times.run_seconds_left(session, running, cfg) if running is not None else None,
                      last_measured=as_utc(last), tests=tests, measures=[SERVER_MEASURES[p.name] for p in iter_plugins()
                                                                 if p.name in SERVER_MEASURES])


def view(session: Session, cfg: LabConfig, *, token_set: bool) -> DevicesView:
    measures = [METRIC_WORDS[m] for m in LAB_METRICS if m != _NOT_FROM_A_PAGE]
    pcs: dict[str | None, TestDevice] = {}
    for name, last, tests, pages in session.execute(
            select(LabSample.device, func.max(LabSample.received_at), func.count(distinct(LabSample.run_id)),
                   func.count(LabSample.id)).group_by(LabSample.device)):
        pcs[name] = TestDevice(kind="pc", name=name, state="gone", cannot_force=forced_test.OFFLINE, last_measured=as_utc(last),
                               tests=tests, pages=pages, measures=measures)
    ranks = {r.device: r for r in pc_rank.ranks(session)}
    up = desktop.next_up(cfg.device) if cfg.enabled and token_set else None
    for seen, state, _round, skewed in desktop.connected():
        known = pcs[seen.device] if seen.device in pcs else TestDevice(
            kind="pc", name=seen.device, state=state, pages=0, measures=measures)
        pcs[seen.device] = known.model_copy(update={
            "state": state, "last_seen": seen.at, "extension_version": seen.version, "updates": seen.updates,
            "locked_ok": seen.locked_ok,
            "clock_skew_s": seen.clock_skew_s if skewed else None,
            "cannot_force": forced_test.refusal(seen.device, cfg),
            "joins_next_test": up is not None and up.device == seen.device})
    keyed, trials = pc_keys.devices(session), pc_keys.trials(session)
    for name in keyed - pcs.keys():  # connected, and not heard from since PathBrain started
        pcs[name] = TestDevice(kind="pc", name=name, state="gone", cannot_force=forced_test.OFFLINE, pages=0, measures=measures)
    links = pc_links.current(session)
    hours, now = testing_hours.current(session), datetime.now(timezone.utc)
    turn = desktop.turn()
    for name, pc in pcs.items():
        pc.has_key, pc.trial = name in keyed, name in trials
        pc.link = links[name] if name in links else None
        pc.hours = hours[name] if name in hours else None
        if pc.hours is not None and testing_hours.open_window(pc.hours, now) is None:
            pc.opens_at = testing_hours.next_open(pc.hours, now)
        pc.rank = ranks[name] if name in ranks else None
        took = device_times.times(session, name)
        pc.round = RoundEstimate(seconds=took.round_s(device_times.pages(cfg)), rounds=took.rounds, basis=took.basis)
        pc.forced_seconds = forced_test.about_seconds(session, name, None, cfg)
        pc.seconds_left = device_times.left_in_turn(session) if turn is not None and turn.device == name and pc.state == "measuring" else None
        pc.last_forced = forced_test.latest_result(session, name, cfg)
    listed = sorted(pcs.values(), key=lambda d: (d.state == "gone", d.rank.place if d.rank else len(pcs) + 1, d.name or ""))
    return DevicesView(
        devices=[_server(session, cfg), *listed], plans=test_plans.plans(session, listed, cfg, token_set=token_set),
        pc_testing_on=cfg.enabled, token_set=token_set, chosen=cfg.device, sites=cfg.sites, decides_crown=cfg.decides_crown,
        extension_version=extension_package.version(), forced=forced_test.current())
