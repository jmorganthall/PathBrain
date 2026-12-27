"""The Verdict's shape: which profile is the crown, who named it, and why (`pathbrain.verdict`)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any, Mapping

from .lab import Lead

#: The other judges' crowns a Verdict may carry as evidence (shown beside it, never acted
#: on; `crowning.evidence`): the pooled crown, the fused ranking's crown, the math crown,
#: the two leg-first crowns.
EVIDENCE_KEYS = ("pooled", "fused", "math", "lcp_first", "fcp_first")


@dataclass(frozen=True)
class Verdict:
    """Which profile is the crown, who named it, and why.

    * ``fingerprint`` — the crown; ``None`` when nothing can be named yet. When the PC decides, that
      is until it has compared two profiles: no older pick stands in.
    * ``source`` — what named it: ``ring``, or ``pooled`` on a fresh install before the ring
      has decided anything; ``lab``, or ``lab_hold`` for nobody, when the desktop lab decides
      (`verdict._lab`; older rows also ``lab_tie``). Older Verdict rows name the crowning policies that decided them
      then (``fused``, ``duel``, ``math``, ``lcp_first``, ``fcp_first``).
    * ``policy`` — ``ring`` (`crowning.RING_POLICY`) or ``lab``; older rows name the crowning policy
      that was in force.
    * ``detail`` — one human sentence on why this profile, in the words the UI shows.
    * ``duel_champion`` — the ring's latest fresh champion, or ``None``.
    * ``speed_budget`` — the budget check as decided (``checked``, ``within``, ``over``,
      ``replaced``).
    * ``evidence`` — the other judges' crowns, when read (`EVIDENCE_KEYS`,
      `verdict.with_evidence`); empty otherwise.
    * ``lead`` — how far it is in front of the next one, when the desktop lab decides.
    """

    fingerprint: str | None
    source: str
    policy: str
    detail: str
    duel_champion: Mapping[str, Any] | None = None
    speed_budget: Mapping[str, Any] = field(default_factory=dict)
    evidence: Mapping[str, Any] = field(default_factory=dict)
    lead: Lead | None = None

    @classmethod
    def from_resolution(cls, resolved: Mapping[str, Any]) -> "Verdict":
        """The typed form of a `crowning.resolve` answer. Raises on a missing core key,
        so a resolver that stops saying who decided is caught here, not on a screen."""
        return cls(
            fingerprint=resolved.get("fingerprint"),
            source=str(resolved["source"]),
            policy=str(resolved["policy"]),
            detail=str(resolved["detail"]),
            duel_champion=resolved.get("duel_champion"),
            speed_budget=MappingProxyType(dict(resolved.get("speed_budget") or {})),
            evidence=MappingProxyType({k: resolved[k] for k in EVIDENCE_KEYS if k in resolved}),
        )

    def fallen_back(self, fingerprint: str | None, source: str, detail: str) -> "Verdict":
        """This verdict, overruled to another profile with the reason (Auto-apply's
        "the crown has no stored settings" case). Keeps the policy and the evidence."""
        return replace(self, fingerprint=fingerprint, source=source, detail=detail)

    def as_dict(self) -> dict[str, Any]:
        """The JSON shape the API has always served for a resolution."""
        return {
            "policy": self.policy,
            "fingerprint": self.fingerprint,
            "source": self.source,
            "detail": self.detail,
            "duel_champion": dict(self.duel_champion) if self.duel_champion else None,
            "speed_budget": dict(self.speed_budget) or None,
            **({"lead": self.lead.model_dump()} if self.lead else {}),
            **{k: v for k, v in self.evidence.items()},
        }


@dataclass(frozen=True)
class CrownRead:
    """The sitting crown as last decided, for a reader that needs only who it is.

    * ``fingerprint`` — the crown; ``None`` when the newest answer named nobody.
    * ``label`` — its settings label as the crown ledger last wrote it; ``None`` when the
      ledger never named it.
    * ``since`` — when that answer was decided (ISO 8601, UTC); ``None`` when unknown.
    * ``basis`` — ``"verdict"`` when read from the Verdict's history, ``"pooled"`` while
      that history is still empty and the older pooled ledger stands in.
    """

    fingerprint: str | None
    label: str | None
    since: str | None
    basis: str


@dataclass(frozen=True)
class OpenNomination:
    """A profile an engine put forward for the ring that the ring has not yet answered.

    * ``fingerprint`` — the nominee.
    * ``source`` — what nominated it: an engine (``"challenger"``, ``"experiment"``) or
      the ring's own cadence (``"schedule"``, the regular SQM off check).
    * ``reason`` — what it won, in words, shown as why the ring seats it.
    * ``made`` — when it was nominated (UTC).
    """

    fingerprint: str
    source: str
    reason: str
    made: datetime
