"""Print the self-test (`pathbrain.lab_selftest`) as plain text. Reads only.

On the NAS:

    docker exec pathbrain python scripts/lab_self_test.py [--days 30] [--a FP --b FP]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _v(value: float | None, unit: str) -> str:
    return "unknown" if value is None else f"{value:g}{' ' + unit if unit else ''}"


def format_report(r) -> str:
    out = [f"Self-test, last {r.days} days, no background load, scored under {r.methodology_version}"]
    for m in r.metrics:
        out += ["", f"{m.label} ({'NAS browser' if m.instrument == 'nas' else 'desktop'})"]
        if m.typical is None:
            out.append("  never measured")
            continue
        out.append(f"  typical {_v(m.typical, m.unit)}; {m.pairs} same-profile rounds")
        if m.same_profile_gap_p95 is None:
            out.append("  too few same-profile rounds to state the noise (20 needed)")
        else:
            out.append(f"  one profile against itself: 19 of 20 rounds differ by under "
                       f"{_v(m.same_profile_gap_p95, m.unit)}")
        out.append(f"  one profile, day to day: up to {_v(m.day_to_day_p95, m.unit)}")
        out.append(f"  best to worst of {m.profiles} profiles: {_v(m.spread, m.unit)}")
        if m.spread_is_real is not None:
            out.append(f"  the same with profile names shuffled within each day: up to "
                       f"{_v(m.chance_spread_p95, m.unit)}, so the spread is "
                       + ("wider than days and luck explain" if m.spread_is_real
                          else "no wider than days and luck make it"))
        if m.detectable:
            out.append("  smallest gap a match reliably shows: " + ", ".join(
                f"{_v(d.detectable, m.unit)} in {d.rounds}" for d in m.detectable) + " rounds")
    if r.match is not None:
        out += ["", f"Match: a = {r.match.a}, b = {r.match.b} (gap is a minus b, lower is better)"]
        for m in r.match.metrics:
            if m.unpaired_gap is None and not m.pairs:
                continue
            call = {"a": "a is better", "b": "b is better", "within_noise": "inside the noise",
                    "unknown": "can't say yet"}[m.call]
            out.append(f"  {m.label} ({m.instrument}): {call}; paired {_v(m.paired_gap, m.unit)} over "
                       f"{m.pairs} rounds ({m.a_wins} to {m.b_wins}), needs {_v(m.needed_gap, m.unit)}; "
                       f"unpaired {_v(m.unpaired_gap, m.unit)}")
    d = r.dropped
    out += ["", f"Desktop page loads: {d.counted} of {d.planned} planned loads counted, "
                f"in the {d.windows - d.windows_with_no_loads} turns it measured"]
    for name in ("never_arrived", "after_run_ended", "before_run_started", "run_did_not_complete",
                 "profile_unknown", "hidden_before_paint", "unreadable_time",
                 "another_reason"):
        out.append(f"  {name.replace('_', ' ')}: {getattr(d, name)}")
    out.append(f"  runs the desktop sent nothing for (away, in use, or a failed round): "
               f"{d.windows_with_no_loads}; turns that lost some loads: {d.windows_short}")
    out.append(f"  typical turn that kept everything: {_v(d.full_window_minutes, 'min')}; "
               f"that lost some: {_v(d.short_window_minutes, 'min')}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--a", help="fingerprint of one profile to match")
    ap.add_argument("--b", help="fingerprint of the other")
    ap.add_argument("--db", help="database URL (default: the app's PATHBRAIN_DATABASE_URL)")
    args = ap.parse_args(argv)
    if bool(args.a) != bool(args.b):
        ap.error("name both profiles, or neither")
    if args.db:
        os.environ["PATHBRAIN_DATABASE_URL"] = args.db
    from pathbrain import lab_selftest
    from pathbrain.database import SessionLocal

    session = SessionLocal()
    try:
        print(format_report(lab_selftest.report(session, days=args.days, a=args.a, b=args.b)))
    finally:
        session.rollback()
        session.close()


if __name__ == "__main__":
    main()
