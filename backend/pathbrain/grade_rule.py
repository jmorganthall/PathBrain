"""The grading rule a person chose to decide the winner by, from the PC's stored pairs.

Any ranking can be looked at (`head_to_head_rank`); a rule decides the crown only once a person
presses for it, after being shown who wins under it (:func:`preview`). Choosing a rule is
therefore also the yes to the profile it puts on the firewall when Auto-apply is on, so:

- a rule that names no winner yet can't be chosen, or its first winner would arrive unasked;
- if the winner changed between showing and pressing, nothing is saved.

It lives in a row of its own, not in the config, so saving any settings page can't change it.
Nothing here writes the firewall: Auto-apply reads the Verdict, as always.
"""
from __future__ import annotations

from collections.abc import Collection, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import head_to_head_rank, profile_names, verdict
from .config_store import get_config
from .domain.head_to_head_rank import GradeChoice, GradePreview, GradeProfile, GradeRule, RankMeasure
from .logging_config import get_logger
from .models import AppConfig

log = get_logger("grade_rule")

KEY = "lab_grade_rule"
STANDARD = "the standard rule (FCP × LCP)"


class NotUsable(ValueError):
    """This rule can't decide the winner now, in words for the person who pressed."""


def _row(session: Session) -> AppConfig | None:
    return session.scalar(select(AppConfig).where(AppConfig.key == KEY))


def in_force(session: Session) -> GradeRule:
    """The rule in force. None chosen yet: the standard one, over every pair."""
    row = _row(session)
    return GradeRule() if row is None else GradeRule.model_validate(row.value)


def current(session: Session) -> Sequence[RankMeasure]:
    """The measures in force; empty means the standard rule."""
    return tuple(in_force(session).measures)


def look_back(session: Session) -> int:
    """How many days of pairs count, for the winner and for every view of it. 0: all of them."""
    return in_force(session).days


def preview(session: Session, measures: Collection[RankMeasure], days: int = 0) -> GradePreview:
    """Who would win if ``measures`` over ``days`` decided (none: the standard rule), and whether
    they can."""
    from .lab import in_the_last, lab_config

    rule = head_to_head_rank.checked(measures) if measures else []
    config = get_config(session)
    cfg = lab_config(config)
    found = verdict.under_grade(session, rule, days)
    now = verdict.crown_fingerprint(session)
    names = profile_names.names_for(session, {fp for fp in (found.fingerprint, now) if fp})

    def profile(fp: str | None) -> GradeProfile | None:
        return GradeProfile(fingerprint=fp, name=names[fp] if fp in names else fp[:8]) if fp else None

    refused = None
    if not cfg.decides_crown:
        refused = "Your PCs' results don't decide the winner yet, so there is nothing for a rule to change."
    elif rule and found.source == "lab_hold":
        refused = f"No two profiles were tested back to back{in_the_last(days)} on this measure, so this rule has no winner."
    return GradePreview(
        measures=rule, label=head_to_head_rank.label(rule) if rule else STANDARD,
        in_use=in_force(session) == GradeRule(measures=rule, days=days), winner=profile(found.fingerprint), now=profile(now),
        detail=found.detail or "", days=days, auto_apply=bool(config["crown_follow"]["enabled"]),
        refused=refused)


def use(session: Session, choice: GradeChoice) -> GradePreview:
    """Make the rule decide, if its winner is still the one the person was shown."""
    from . import crown_follower

    seen = preview(session, choice.measures, choice.days)
    if seen.refused:
        raise NotUsable(seen.refused)
    if (seen.winner.fingerprint if seen.winner else None) != choice.winner:
        raise NotUsable("New results changed the winner since you opened this. Nothing was saved. Look again, then press.")
    value = GradeRule(measures=seen.measures, days=choice.days).model_dump(mode="json")
    row = _row(session)
    if row is None:
        session.add(AppConfig(key=KEY, value=value))
    else:
        row.value = value
    session.commit()
    log.info("The winner is now decided by %s: %s", seen.label, choice.winner)
    crown_follower.poke("grading rule changed")
    return preview(session, choice.measures, choice.days)


__all__ = ["NotUsable", "current", "in_force", "look_back", "preview", "use"]
