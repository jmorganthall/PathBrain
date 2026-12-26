"""Challenger race: adaptively test promising profiles one iteration at a time.

The adaptive, multi-profile sibling of ``profile_test`` ("Test to minimum"). Instead
of topping a single profile all the way up to ``correlation.min_iterations`` (often
wasted on a fluke), this races every *limited-data* profile against the confident
"best":

1. Snapshot the live firewall settings (the baseline to restore).
2. Loop, time-boxed, while there's a challenger that could still win:
   - rank under-minimum profiles by an **optimistic Overall** (the field-normalized crown
     corner over each crown metric's best-case raw estimate; precomputed per profile as
     ``optimistic`` by ``compute_profiles``),
   - **eliminate** any whose optimistic best-case can't beat the best's Overall,
   - if the crowned incumbent's newest run is **stale** (older than
     ``challenger.incumbent_refresh_minutes``), re-measure IT first so challengers race
     a *contemporaneous* bar (removes time-of-day drift; keeps the crown's band tight),
   - else apply the top challenger (only when it isn't already live), run **one**
     benchmark iteration, and re-rank. A challenger that reaches the minimum and beats
     the best becomes the new bar the rest race against.
3. At the end, **restore the baseline**, always. With ``auto_promote`` set and a
   challenger that confirmed it beats the best, the winner is **nominated for the ring**
   (`nominations`) instead of left applied: only Auto-apply writes the crown, and only a
   ring win moves it (the one chain).

It runs in its own thread and holds the coordination lock for the whole session, so it
never overlaps a sweep, an experiment, or a monitoring/manual run (the scheduler yields
while ``coordinator.busy()``). Each iteration's benchmark adds the read-before/after
fingerprint integrity guarantee (see ``runner``). A crash mid-race is recovered by
``reconcile_interrupted_challenges`` on startup (baseline restored, best-effort).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from . import coordinator, frozen
from .config_store import get_config
from .database import session_scope
from .logging_config import get_logger
from .session_runtime import describe_failure
from .models import ChallengerRace, ChallengerRaceStatus
from .profile_test import _apply_all
from .providers import get_provider
from .runner import create_run, execute_run
from .settings_profile import (
    describe_unreachable,
    environment_signature,
    fingerprint,
    normalize,
    plan_apply,
    unreachable_fields,
)

log = get_logger("challenger")

# One race at a time. Module state coordinates with the driver thread and carries the
# cooperative cancel flag (checked at the top of each step).
_state: dict = {"active": False, "id": None, "thread": None, "cancel": False}


def active() -> bool:
    return bool(_state.get("active"))


def cancel() -> bool:
    """Request the running race stop after its current iteration. Returns False if none."""
    if not active():
        return False
    _state["cancel"] = True
    log.info("Challenger race %s: cancel requested", _state.get("id"))
    return True


def _min_iterations(session) -> int:
    return int((get_config(session).get("correlation", {}) or {}).get("min_iterations", 15) or 15)


def _incumbent_refresh_minutes(session) -> int:
    """How stale (minutes) the crowned incumbent's newest run may be before the race
    re-measures it. 0 disables the refresh."""
    cfg = get_config(session).get("challenger") or {}
    val = cfg.get("incumbent_refresh_minutes", 60)
    return int(val) if val is not None else 60


def _incumbent_stale(last_seen_iso: str | None, refresh_minutes: int, now: datetime) -> bool:
    """True when the crowned incumbent should be re-run before sampling a challenger.

    The bar challengers race against is the incumbent's Overall — but it's measured from
    its *historical* runs, which may be hours old and from a different network window.
    Re-running the incumbent when its newest run ages past ``refresh_minutes`` keeps the
    comparison contemporaneous (and tightens/validates the crown). Disabled when
    ``refresh_minutes`` ≤ 0; never fires when we can't tell the age (missing or
    unparseable ``last_seen``) so we don't churn the firewall on a degenerate field."""
    if refresh_minutes <= 0 or not last_seen_iso:
        return False
    try:
        ts = datetime.fromisoformat(last_seen_iso)
    except ValueError:
        return False
    if ts.tzinfo is not None:  # compare in naive UTC (last_seen is stored naive UTC)
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return (now - ts) > timedelta(minutes=refresh_minutes)


def _contender_stale_minutes(session) -> int:
    """How stale (minutes) a *confident* profile's newest run may be before the race
    re-measures it (ordered closest-to-winner first). 0 disables stale re-racing."""
    cfg = get_config(session).get("challenger") or {}
    val = cfg.get("contender_stale_minutes", 180)
    return int(val) if val is not None else 180


def _field(session) -> dict:
    """The current profile field (ranked, with the crowned best), via the shared
    ``compute_profiles`` so the race ranks exactly like the Settings-Impact UI — then
    **augmented** with *no-data* profiles: every stored profile with zero comparable
    current-methodology runs (invisible to ``compute_profiles``, which drops them). These
    are the "no data on the latest methodology" contenders the race exists to measure.

    Imported lazily to avoid a core↔api import cycle."""
    from .api.routes_settings import compute_profiles
    from .refresh import list_profiles, seed_field_from_prior

    field = compute_profiles(session, complete_only=True, include_weather=False)
    # Seed the order from the prior version's standings for every profile the current one
    # has no data on (right after a publish that is nearly all of them), so the no-data
    # profiles it ranked highest are measured first instead of in table order. Not gated
    # on the crown: a current crown is kept, the rest of the field is still seeded. A
    # copy — the memo must never carry the seed.
    try:
        field = seed_field_from_prior(session, field, field.get("min_iterations"))
    except Exception:  # noqa: BLE001 — a seed orders the race; it must never stop it
        log.warning("Race: could not seed the field from the prior methodology", exc_info=True)
    known = {p["fingerprint"] for p in field["profiles"]}
    no_data = [
        {
            "fingerprint": p["fingerprint"], "settings": p["settings"], "label": p["label"],
            "name": p.get("name"), "confident": False, "overall": None, "crown_spreads": {},
            "last_seen": None, "no_data": True,
        }
        for p in list_profiles(session)
        if p["fingerprint"] not in known
    ]
    field["profiles"] = list(field["profiles"]) + no_data
    return field


def rank_challengers(
    field: dict,
    already_eliminated: dict | set | None = None,
    now: datetime | None = None,
    stale_minutes: int = 0,
    reachable_env: str | None = None,
) -> tuple:
    """Pure ranking step over an (augmented) ``compute_profiles`` field. Returns
    ``(best_fingerprint, bar, leader, contenders, newly_eliminated)`` — the next profile
    to sample plus the eliminations. Each elimination is tagged ``structural`` (True →
    permanent for the race, e.g. *unreachable*: the live environment's non-writable fields
    can't change mid-race) or provisional (False → the driver must re-evaluate it every loop:
    the optimistic-ceiling and corner-coverage tests are **field-relative** — ``optimistic``
    and ``bar`` are percentile ranks within the *current* field, which re-normalizes as
    iterations accrue, so a profile ruled out early can re-qualify once the scale shifts).
    Contenders span, in priority order — defend the crown by confronting the biggest known
    threat first, not by gambling on the unknowns:

    1. **under-minimum** comparable profiles whose *optimistic* Overall ≥ ``bar`` (the
       confident best's Overall, or None in bootstrap) — **highest optimistic first**, so
       the profile most likely to dethrone the crown is confirmed or refuted first;
       eliminated when optimistic < bar or a required crown metric is missing;
    2. **stale confident** profiles (not the crowned best) whose newest run is older than
       ``stale_minutes`` — re-measured (in case anything has changed) to verify they still
       hold, **ordered by closeness to the winner** (smallest |Overall − bar| first).
       Never eliminated;
    3. **no-data** profiles (``no_data``) — zero current-methodology data; always raced
       (can't be eliminated until they have data) but sampled **last**, only once the
       known threats and nearby incumbents have had the window's time.

    Bootstrap: with no confident best, ``bar`` is None → under-min + no-data all race.
    Factored out of the driver so the selection logic is unit-testable."""
    already = already_eliminated or {}
    profiles = {p["fingerprint"]: p for p in field["profiles"]}
    best_fp = field.get("best_fingerprint")
    bar = profiles[best_fp]["overall"] if best_fp else None
    # Each profile's ``optimistic`` ceiling is precomputed by ``compute_profiles`` in the same
    # field-normalized raw space as ``overall`` (the bar), so the race can't drift from the
    # crown's Overall logic.
    newly: dict[str, dict] = {}
    scored: list[tuple[tuple, dict, float | None]] = []  # (priority_key, profile, value)
    for fp, p in profiles.items():
        if fp in already:
            continue
        # Skip profiles we physically can't reach from the current environment: their
        # non-writable fields (scheduler/queue count/upload bandwidth) differ from the live
        # config and apply() can't change them, so racing them would only re-measure the
        # live profile. Eliminate with a clear reason rather than failing the whole race.
        if reachable_env is not None and environment_signature(
            p.get("settings") or []
        ) != reachable_env:
            # Structural: the live environment's non-writable fields can't change mid-race, so
            # an unreachable profile stays unreachable — safe for the driver to persist.
            newly[fp] = {
                "label": p["label"],
                "reason": "unreachable: scheduler/queues/upload bandwidth differ from the current environment",
                "structural": True,
            }
            continue
        if p.get("no_data"):
            # Lowest priority — fill in the unknowns last. Among them, the prior
            # methodology's Overall (a seeded field) decides the order: the profile that
            # won under the last rubric is the first unknown worth a fresh measurement.
            prior = p.get("prior_overall")
            scored.append(((2, -prior if prior is not None else 1e9), p, None))
        elif not p["confident"]:
            opt = p.get("optimistic")  # field-normalized ceiling from compute_profiles
            # Provisional (``structural=False``): both tests are field-relative — ``optimistic``
            # and ``bar`` are percentile ranks within the *current* field, which re-normalizes as
            # iterations accrue, and a missing corner metric can fill in once the field has it. So
            # the driver must NOT freeze these; it recomputes them fresh each loop.
            if opt is None:
                newly[fp] = {
                    "label": p["label"], "reason": "incomplete corner coverage", "structural": False,
                }
            elif bar is not None and opt < bar:
                newly[fp] = {
                    "label": p["label"],
                    "reason": f"best-case Overall {opt} < best {bar}",
                    "structural": False,
                }
            else:
                scored.append(((0, -opt), p, opt))  # biggest threat to the crown first
        elif fp != best_fp and stale_minutes and now is not None and _incumbent_stale(
            p.get("last_seen"), stale_minutes, now
        ):
            closeness = abs((p.get("overall") or 0.0) - (bar if bar is not None else 0.0))
            scored.append(((1, closeness), p, p.get("overall")))  # closest-to-winner next
    scored.sort(key=lambda t: t[0])
    contenders = [(p, v) for _, p, v in scored]
    leader = contenders[0][0] if contenders else None
    return best_fp, bar, leader, contenders, newly


def start(time_budget_s: int, auto_promote: bool = False) -> int:
    """Launch a challenger race. Returns the ``ChallengerRace`` id.

    Raises ``RuntimeError`` if a race is already running. The baseline is snapshotted
    inside the driver (under the lock) so it reflects the true pre-race state.
    """
    frozen.refuse("race")
    if active():
        raise RuntimeError("A challenger race is already running.")
    time_budget_s = max(int(time_budget_s), 30)
    with session_scope() as session:
        race = ChallengerRace(
            status=ChallengerRaceStatus.PENDING,
            time_budget_s=time_budget_s,
            auto_promote=bool(auto_promote),
            eliminated=[],
        )
        session.add(race)
        session.flush()
        race_id = race.id

    _state.update({"active": True, "id": race_id, "cancel": False})
    thread = threading.Thread(target=_drive, args=(race_id,), name="pathbrain-challenger", daemon=True)
    _state["thread"] = thread
    thread.start()
    log.info(
        "Challenger race %s started: %ss budget, auto_promote=%s", race_id, time_budget_s, auto_promote
    )
    return race_id


def _apply_profile(provider, target_settings: list[dict], target_fp: str) -> None:
    """Apply a stored profile and confirm the firewall is now **on that profile**.

    Two checks, and the second used to be a log line. The writable params must take (no
    planned change remains) — a real apply failure. And the profile the firewall settled on
    must be the one asked for, because a leg measures whatever the firewall *is*, and its
    run is filed under the fingerprint read off the firewall while it runs: if those differ,
    the ring records a margin against a profile that never entered it.

    That second check was written as a warning on the reasoning that a fingerprint mismatch
    means only non-writable fields differ, "which the reachability filter should have
    excluded already". The premise was true while the non-writable set was
    scheduler/queues/upload bandwidth — structural fields that never differ between stored
    profiles on one firewall, so the branch was effectively dead. It stopped being true when
    ``flows`` joined that set: flows genuinely differs across a hand-built field, and the
    pooled crown is deliberately **exempt** from the reachability filter (racing it is the
    most informative bout there is), so exactly one profile per session could reach here
    unreachable — seated first, every session. A wrong verdict recorded confidently is worse
    than a failed leg, and a failed leg is a case the ring already handles in words: it is
    recorded on the tape, the seat counts it unusable, and three in a row end the session.
    So this raises."""
    changes, _warnings = plan_apply(target_settings, provider.discover())
    _apply_all(provider, changes)
    live = provider.discover()
    remaining, _w = plan_apply(target_settings, live)
    if remaining:
        fields = ", ".join(sorted({c["field"] for c in remaining}))
        raise RuntimeError(
            f"Could not apply challenger profile {target_fp}: {fields} did not take."
        )
    reached = fingerprint(normalize(live))
    if reached != target_fp:
        blocked = unreachable_fields(target_settings, live)
        detail = describe_unreachable(blocked) if blocked else f"the firewall settled on {reached}"
        raise RuntimeError(
            f"Could not apply profile {target_fp}: {detail}. Every writable field took, so "
            f"the firewall is on a different profile ({reached}) and measuring it here would "
            f"record the result against {target_fp}, which never ran."
        )


def _drive(race_id: int) -> None:  # noqa: C901 — linear session lifecycle, kept in one place
    provider = get_provider()
    final_status = ChallengerRaceStatus.COMPLETE
    err: str | None = None
    winner_fp: str | None = None
    promoted = False
    baseline: list[dict] = []
    winner_settings: list[dict] | None = None
    try:
        # Hold the coordination lock for the whole session (apply → benchmark → …).
        with coordinator.hold(f"challenger#{race_id}"):
            baseline = normalize(provider.discover())
            with session_scope() as session:
                race = session.get(ChallengerRace, race_id)
                race.status = ChallengerRaceStatus.RUNNING
                race.started_at = datetime.now(timezone.utc)
                race.baseline = baseline
                budget_s = race.time_budget_s
                auto_promote = race.auto_promote
                min_iters = _min_iterations(session)
                refresh_min = _incumbent_refresh_minutes(session)
                stale_min = _contender_stale_minutes(session)

            deadline = time.monotonic() + budget_s
            applied_fp: str | None = None  # baseline is live to start
            # Two elimination sets. ``structural_elim`` persists across loops — the environment's
            # non-writable fields can't change mid-race, so an unreachable profile stays out (fed
            # back as ``already_eliminated`` so we don't re-check it). ``eliminated`` is the full
            # *current* set (structural + this loop's provisional) for display/persistence; the
            # provisional half (optimistic-ceiling < bar / incomplete corner coverage) is
            # field-relative and recomputed fresh each loop, so a profile isn't frozen out by a
            # transient percentile verdict from before the field re-normalized.
            structural_elim: dict[str, dict] = {}
            eliminated: dict[str, dict] = {}  # fingerprint -> {label, reason, structural}
            iterations_run = 0
            incumbent_refreshes = 0
            initial_confident: set[str] = set()
            seeded_initial = False

            while time.monotonic() < deadline and not _state.get("cancel"):
                with session_scope() as session:
                    field = _field(session)
                profiles = {p["fingerprint"]: p for p in field["profiles"]}
                if not seeded_initial:
                    initial_confident = {fp for fp, p in profiles.items() if p["confident"]}
                    seeded_initial = True

                now = datetime.now(timezone.utc).replace(tzinfo=None)
                # Only race profiles reachable from the live environment — apply() can't
                # change scheduler/queues/upload bandwidth, so a profile differing there is
                # unreachable (and would otherwise abort the race when we fail to reach it).
                reachable_env = environment_signature(baseline)
                best_fp, _bar, leader, _contenders, newly_elim = rank_challengers(
                    field, structural_elim, now=now, stale_minutes=stale_min, reachable_env=reachable_env
                )

                # A challenger that became the crowned best (wasn't confident at start)
                # is a confirmed winner; the bar simply rises and the field races on.
                if best_fp and best_fp not in initial_confident and profiles[best_fp]["confident"]:
                    winner_fp = best_fp
                    winner_settings = profiles[best_fp].get("settings")

                # Persist only structural eliminations (unreachable); provisional ones are
                # field-relative and reconsidered next loop, so a re-normalized field can bring
                # a contender back. The displayed set is structural + this loop's provisional.
                structural_elim.update(
                    {fp: info for fp, info in newly_elim.items() if info.get("structural")}
                )
                eliminated = {**structural_elim, **newly_elim}
                if leader is None:
                    log.info("Challenger race %s: no challenger can still beat the best", race_id)
                    break

                # Keep the bar honest: if the crowned incumbent's newest run is stale,
                # re-measure IT first so challengers race a *contemporaneous* bar (removes
                # time-of-day drift) and the crown's own band stays tight + validated.
                # The fresh run updates its last_seen, so next loop it won't be stale.
                incumbent = profiles.get(best_fp) if best_fp else None
                if incumbent is not None and _incumbent_stale(
                    incumbent.get("last_seen"), refresh_min, now
                ):
                    if best_fp != applied_fp:
                        _apply_profile(provider, incumbent["settings"], best_fp)
                        applied_fp = best_fp
                    run_id = create_run(
                        label=f"race · incumbent {incumbent.get('name') or incumbent['label']}",
                        notes=f"Challenger race #{race_id}: refresh stale incumbent {best_fp}",
                        iterations=1,
                    )
                    execute_run(run_id)
                    iterations_run += 1
                    incumbent_refreshes += 1
                    log.info(
                        "Challenger race %s: refreshed stale incumbent %s (bar now contemporaneous)",
                        race_id, best_fp,
                    )
                    with session_scope() as session:
                        race = session.get(ChallengerRace, race_id)
                        race.iterations_run = iterations_run
                        race.incumbent_refreshes = incumbent_refreshes
                    continue  # re-rank against the fresh bar before touching a challenger

                leader_fp = leader["fingerprint"]

                # Apply the leader only when it isn't already the live profile.
                if leader_fp != applied_fp:
                    _apply_profile(provider, leader["settings"], leader_fp)
                    applied_fp = leader_fp

                run_id = create_run(
                    label=f"race · {leader.get('name') or leader['label']}",
                    notes=f"Challenger race #{race_id}: one iteration of {leader_fp}",
                    iterations=1,
                )
                execute_run(run_id)  # blocking; its own read-before/after integrity applies
                iterations_run += 1

                with session_scope() as session:
                    race = session.get(ChallengerRace, race_id)
                    race.iterations_run = iterations_run
                    race.incumbent_refreshes = incumbent_refreshes
                    race.leader_fingerprint = leader_fp
                    race.leader_label = leader["label"]
                    race.eliminated = list(
                        {"fingerprint": fp, **info} for fp, info in eliminated.items()
                    )

            if _state.get("cancel"):
                final_status = ChallengerRaceStatus.CANCELLED

            # Finalize the firewall: restore the baseline, always. A winner is put forward
            # for the ring (the crown moves only on a ring win), never left applied.
            try:
                restore, _ = plan_apply(baseline, provider.discover())
                _apply_all(provider, restore)
                log.info("Challenger race %s: restored baseline", race_id)
            except Exception:  # noqa: BLE001 — never raise out of cleanup
                log.exception("Challenger race %s: final firewall step failed", race_id)
            if auto_promote and winner_fp:
                try:
                    from .nominations import nominate

                    with session_scope() as session:
                        nominate(session, winner_fp, "challenger",
                                 f"won challenger race #{race_id} against the best measured profile")
                    promoted = True
                except Exception:  # noqa: BLE001 — a lost nomination never fails the race
                    log.exception("Challenger race %s: could not nominate %s", race_id, winner_fp)
    except Exception as exc:  # noqa: BLE001 — record + (best-effort) restore, never crash the thread
        log.exception("Challenger race %s failed", race_id)
        final_status = ChallengerRaceStatus.FAILED
        err = describe_failure(exc)
        try:
            if baseline:
                restore, _ = plan_apply(baseline, get_provider().discover())
                _apply_all(get_provider(), restore)
        except Exception:  # noqa: BLE001
            log.exception("Challenger race %s: restore after failure failed", race_id)
    finally:
        with session_scope() as session:
            race = session.get(ChallengerRace, race_id)
            if race is not None:
                race.status = final_status
                race.error = err
                race.winner_fingerprint = winner_fp
                race.promoted = promoted
                race.finished_at = datetime.now(timezone.utc)
        _state.update({"active": False, "id": None, "cancel": False})
        log.info("Challenger race %s finished: %s", race_id, final_status.value)


def _serialize(race: ChallengerRace) -> dict:
    return {
        "id": race.id,
        "status": race.status.value if hasattr(race.status, "value") else str(race.status),
        "time_budget_s": race.time_budget_s,
        "auto_promote": race.auto_promote,
        "iterations_run": race.iterations_run or 0,
        "incumbent_refreshes": race.incumbent_refreshes or 0,
        "leader_fingerprint": race.leader_fingerprint,
        "leader_label": race.leader_label,
        "winner_fingerprint": race.winner_fingerprint,
        "promoted": race.promoted,
        "eliminated": race.eliminated or [],
        "error": race.error,
        "created_at": race.created_at.isoformat() if race.created_at else None,
        "started_at": race.started_at.isoformat() if race.started_at else None,
        "finished_at": race.finished_at.isoformat() if race.finished_at else None,
        # Best-effort label of whatever currently holds the lock (for a queued race).
        "lock_owner": coordinator.owner(),
    }


def current() -> dict | None:
    """The most recent challenger race (for status polling), or None."""
    with session_scope() as session:
        race = session.scalars(select(ChallengerRace).order_by(ChallengerRace.id.desc())).first()
        return _serialize(race) if race else None


def reconcile_interrupted_challenges() -> int:
    """Restore the baseline for any race left RUNNING by a previous process.

    Called once at startup, like ``profile_test.reconcile_interrupted_profile_tests``.
    The driving thread is gone, so the firewall may be stranded on a challenger profile
    — set it back to the snapshotted baseline.
    """
    provider = None
    restored = 0
    with session_scope() as session:
        races = session.scalars(
            select(ChallengerRace).where(
                ChallengerRace.status.in_(
                    [ChallengerRaceStatus.RUNNING, ChallengerRaceStatus.PENDING]
                )
            )
        ).all()
        for race in races:
            baseline = race.baseline or []
            if baseline:
                try:
                    provider = provider or get_provider()
                    changes, _ = plan_apply(baseline, provider.discover())
                    _apply_all(provider, changes)
                except Exception:  # noqa: BLE001
                    log.exception("Challenger race %s: restore on reconcile failed", race.id)
            race.status = ChallengerRaceStatus.FAILED
            race.error = "Interrupted — service restarted mid-race; baseline restored (best-effort)."
            race.finished_at = datetime.now(timezone.utc)
            restored += 1
    if restored:
        log.warning("Reconciled %s interrupted challenger race(s); baseline restored", restored)
    return restored


__all__ = ["start", "active", "cancel", "current", "reconcile_interrupted_challenges"]
