"""The desktop lab's shapes (`pathbrain.lab`): the test window PathBrain offers, one page
load the extension measured there, and the per-profile summary."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, NamedTuple, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.types import JSON, TypeDecorator


#: What can stand in for smoothness today. None of them is settled as THE smoothness measure,
#: so the choice is one setting (``lab.smoothness_metric``). A better one is one more reader
#: in `lab._FROM_RECORD`, one name in ``LAB_METRICS`` and one name here.
SmoothnessMetric = Literal["layout_shift", "blocking_time", "long_task_time", "long_task_count",
                           "wait_after_first_paint", "longest_freeze"]


#: How a matchup is won (`lab._judge`). "typical": clearly better on a typical load of
#: something, clearly worse on none. "typical_and_slow": the slowest loads are judged too, and
#: any site where a profile is clearly worse stops it from winning.
LabRule = Literal["typical", "typical_and_slow"]


#: Why two tests were run back to back (`lab_pairs`): the nightly race (or Run now), all-day
#: testing, the night's head-to-heads, or a chain of light tests (the first look, the night).
PairWhy = Literal["race", "all_day", "night", "sqm_off", "line_up", "first_look"]


#: Why the extension says a load is no fair measurement (``FLAGS`` in ``extension/lib/lab.js``),
#: and how PathBrain words it. Never "slow": a slow load is a result.
LoadFlag = Literal["asleep", "offline", "no_page", "site_error", "blocked", "sign_in", "timeout", "hidden",
                   "touched", "slow_drawing", "no_first_paint", "no_largest_paint", "busy_pc"]
FLAG_WORDS: dict[LoadFlag, str] = {
    "asleep": "the PC went to sleep during it",
    "offline": "the network dropped",
    "no_page": "the site's page never arrived",
    "site_error": "the site answered with an error",
    "blocked": "a bot check or block page",
    "sign_in": "a sign-in or consent page",
    "timeout": "the page never finished loading",
    "hidden": "the page was hidden while it drew",
    "touched": "someone typed, clicked or scrolled in it",
    "slow_drawing": "the screen was drawing too slowly",
    "no_first_paint": "no first paint was recorded",
    "no_largest_paint": "no largest paint was recorded",
    "busy_pc": "the PC was busy with other work",
}


class PageSettings(BaseModel):
    """How a PC loads pages: the ``lab.pages`` config, sent with every `LabWindow`, so changing a
    number needs no new extension version. What each one does is said at ``SETTINGS`` in
    ``extension/lib/lab.js``, which has the same values and limits."""

    idle_seconds: int = Field(default=300, ge=15, le=86400)
    away_seconds: int = Field(default=60, ge=15, le=3600)
    page_timeout_ms: int = Field(default=25000, ge=1000, le=28000)
    settle_ms: int = Field(default=3000, ge=0, le=20000)
    quiet_ms: int = Field(default=0, ge=0, le=20000)
    open_tab_ms: int = Field(default=15000, ge=1000, le=28000)
    answer_ms: int = Field(default=5000, ge=2000, le=20000)
    leave_page_ms: int = Field(default=5000, ge=500, le=20000)
    view_width: int = Field(default=1280, ge=320, le=3840)
    view_height: int = Field(default=800, ge=320, le=2160)
    max_frame_ms: int = Field(default=50, ge=17, le=1000)
    busy_cpu_pct: int = Field(default=60, ge=1, le=101)
    sleep_gap_ms: int = Field(default=10000, ge=3000, le=60000)
    ask_every_ms: int = Field(default=5000, ge=1000, le=25000)
    forced_ask_ms: int = Field(default=2000, ge=1000, le=20000)
    lock_wait_ms: int = Field(default=120000, ge=10000, le=600000)
    lock_second_pass_ms: int = Field(default=150000, ge=0, le=1800000)


class LabConfig(BaseModel):
    """The ``lab`` config section. ``sites`` must also be on the extension's site list on
    the desktop. A run past ``max_window_minutes`` opens no window."""

    enabled: bool = False
    sites: list[str] = Field(default_factory=lambda: [
        "wikipedia.org", "news.google.com", "reddit.com", "youtube.com", "slickdeals.net"])
    #: How often a test loads each site; the median of two is their average. Josh chose two over three:
    #: more back-to-backs an hour for nearly the same reliability. First looks and light tests use one.
    loads_per_site: int = 2
    max_window_minutes: float = 30
    #: The device name of the only PC that may measure. None means the best one that is free.
    device: Optional[str] = Field(default=None, max_length=64)
    #: When True, the lab's paired matches decide the Verdict (`lab.decide`), so Auto-apply
    #: follows them. Until they name a winner the sitting crown is held: no switch, no
    #: fallback to the ring.
    decides_crown: bool = False
    #: What smoothness is read from, judged beside first and largest paint. None means
    #: smoothness is not judged and the two paints decide alone.
    smoothness_metric: Optional[SmoothnessMetric] = "layout_shift"
    rule: LabRule = "typical"
    pages: PageSettings = Field(default_factory=PageSettings)


class LongTasks(BaseModel):
    """The extension's long-task summary for a page's first ``window_ms``."""

    model_config = ConfigDict(extra="forbid")
    count: int = 0
    total_ms: float = 0
    #: The extension sends ``blocking_ms``; ``tbt_ms`` is what this field was called before
    #: and still parses. (It was the only name accepted, so every real upload was refused.)
    blocking_ms: float = Field(default=0, validation_alias=AliasChoices("blocking_ms", "tbt_ms"))
    window_ms: float = 0


class ResourceEnds(BaseModel):
    """When each resource finished and its size: ``[end_ms, bytes]``, in time order. Bytes are
    0 where the other site doesn't share them. ``dropped`` counts ends past the record's cap."""

    model_config = ConfigDict(extra="forbid")
    items: list[tuple[float, int]] = Field(default_factory=list, max_length=400)
    dropped: int = 0


class VisualFill(BaseModel):
    """How the visible part of the page filled in (``extension/lib/fill.js``): ``[ms, share of
    the final view already in place]``, kept where the share changed, plus the last sample."""

    model_config = ConfigDict(extra="forbid")
    v: int
    cols: int
    rows: int
    points: int
    every_ms: float
    taken: int
    samples: list[tuple[float, float]] = Field(max_length=200)
    end_ms: float
    ended_by: Literal["window", "input", "left"]
    cost_ms: float = 0


class Fill(NamedTuple):
    """How one page's view filled in, in ms (`interpret.visual_fill`). ``wait``: how long after
    first paint the average part of the view waits (the area above the fill curve).
    ``freeze``: the longest stretch in which nothing more fell into place."""

    wait: float
    freeze: float


class LabRecord(BaseModel):
    """One page load, exactly the extension's record shape (``extension/lib/record.js``):
    hostname only, timings in ms. A timing is None when the page never produced it
    (unmeasurable is absent, never 0)."""

    model_config = ConfigDict(extra="forbid")
    v: int
    host: str = Field(max_length=253, pattern=r"^[a-z0-9.-]+$")
    recorded_at: str
    nav_type: Optional[str] = None
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    long_tasks: Optional[LongTasks] = None
    hidden_before_paint: bool = False
    #: Empty: nothing wrong with it (or an extension from before 0.8.0, which sent none).
    flags: list[LoadFlag] = Field(default_factory=list, max_length=20)
    #: How it was measured: a background tab kept drawing by the browser's inspect tools. None
    #: means a window of its own (extensions before 0.8.0). The two are never paired.
    #: ``staggered``: beside other pages, their starts a moment apart (an experiment).
    way: Optional[Literal["tab", "staggered"]] = None
    # Record version 2. None means the record is older, or was trimmed while it waited.
    started_at: Optional[str] = None
    response_end_ms: Optional[float] = None
    load_event_ms: Optional[float] = None
    resources: Optional[ResourceEnds] = None
    task_times: Optional[list[tuple[float, float]]] = Field(default=None, max_length=60)
    fill: Optional[VisualFill] = None


class LabWindow(BaseModel):
    """What the extension asks every minute: is a profile live for testing right now?

    ``open`` False means nothing to measure (lab off, or no PathBrain run in progress).
    When open, ``window_id`` is the PathBrain run whose profile is live; samples posted for
    it count only if that run completes with the same profile (the runner fails a run whose
    firewall moved)."""

    open: bool
    window_id: Optional[int] = None  # None means no window is open
    fingerprint: Optional[str] = None  # None means the run has not read the firewall yet
    sites: list[str] = Field(default_factory=list)
    loads_per_site: int = 0
    reason: str = ""
    #: None only while the lab is off.
    settings: Optional[PageSettings] = None
    #: A person pressed Force test now for this PC: measure at once, even while it is in use.
    forced: bool = False
    #: The firewall was only just changed: open the tab now, and load the first page after this long.
    wait_ms: int = 0
    #: Load the sites beside one another, each started this long after the one before. None: one at a time.
    stagger_ms: Optional[int] = None
    #: Nothing is being measured and this PC's specs are due (`pc_rank`): send a report now.
    report_due: bool = False
    #: This PathBrain takes each page load as it finishes (``POST /api/lab/load``).
    live: bool = True
    #: Only for a desktop in Run now: is there still a session for it to measure?
    run_now: Optional[Literal["running", "queued", "ended"]] = None
    #: Nothing is being measured and this PathBrain ships this later version of the extension.
    extension_update: Optional[str] = None


class ConnectAsk(BaseModel):
    """A browser's extension asking to become a test PC, after someone pressed Connect in it."""

    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=64)
    #: The name this same extension used until now. None: it was never connected.
    was: Optional[str] = Field(default=None, max_length=64)
    #: The person said the name belongs to this very PC, whose extension was installed anew.
    same_pc: bool = False
    #: A device being tried out: it measures only when a person asks, and its loads never count for a
    #: profile. An older PathBrain refuses the field, so a trial can never join its tests by mistake.
    trial: bool = False


class Connected(BaseModel):
    device: str
    token: str  # shown this once; PathBrain keeps only its hash


class ExtensionFile(BaseModel):
    path: str
    text: str


class ExtensionFiles(BaseModel):
    """The extension this build ships, for an installed copy to replace itself with."""

    version: str
    #: The published commit this build is from. The extension checks every file against it on GitHub.
    commit: str
    files: list[ExtensionFile]


#: Can an extension install new versions by itself: ``on``, ``ask`` (its browser wants a click) or
#: ``none`` (never set up).
SelfUpdate = Literal["on", "ask", "none"]


class LabCheckIn(BaseModel):
    """The desktop's latest ask for a window (`pathbrain.desktop`)."""

    at: datetime
    device: Optional[str] = None
    idle: Optional[str] = None  # chrome.idle: active, idle or locked; or run_now. None: an old extension
    version: Optional[str] = None
    clock_skew_s: Optional[float] = None  # desktop clock minus the NAS's. None: not sent
    #: Can this browser measure while its computer is locked? None: it hasn't found out yet.
    locked_ok: Optional[bool] = None
    can_force: bool = False  # does its extension know forced tests (0.7.1 and later)?
    can_wait: bool = False  # does its extension know `LabWindow.wait_ms` (0.9.0 and later)?
    updates: Optional[SelfUpdate] = None  # None: an extension from before 0.7.3
    trial: bool = False  # `ConnectAsk.trial`: only a forced test or a trial night may use it


class LabRunNow(BaseModel):
    """The answer to Run now or Stop, with the queue's standard placement block."""

    state: Literal["running", "queued", "joined", "refused", "ended"]
    message: str
    queued: bool = False
    ticket_id: Optional[int] = None
    queue_position: Optional[int] = None
    queue_ahead: int = 0
    blocked_by: Optional[str] = None


class LabTurn(BaseModel):
    """The desktop's turn in one run (`desktop.give_turn`)."""

    run_id: int
    device: Optional[str] = None  # None means the PC's extension was given no name
    forced: bool = False
    #: In hours that let the PC measure while someone uses it (`testing_hours`).
    any_time: bool = False
    loads_per_site: int = 0  # how often its round loads each site
    sites: list[str] = Field(default_factory=list)  # the site list in force
    version: Optional[str] = None  # the extension measuring it. None: it hasn't begun, or didn't say
    page: int = 0  # the page it is on, as the PC reports it
    pages: int = 0  # pages in the round. 0: not reported
    heard: float = 0.0  # when the PC last said so, on the monotonic clock
    ready_at: float = 0.0  # no page may load before this, on the monotonic clock
    stagger_ms: Optional[int] = None  # `LabWindow.stagger_ms`
    started: bool = False
    done: bool = False
    abandoned: bool = False


#: How a test PC is connected, set by a person (`pc_links`).
PcLink = Literal["wired", "wifi"]


class LabRound(BaseModel):
    """The latest round the desktop posted."""

    at: datetime
    window_id: int
    loads: int
    expected: int
    device: Optional[str] = None
    link: Optional[PcLink] = None  # None means nobody has set how the PC is connected


#: The guess before anything was measured: a page's load, the settle time and the blank page after.
PAGE_GUESS_S = 6.0
#: Half of the 30 seconds between two asks, plus opening the tab.
HANDOVER_GUESS_S = 20.0


class RoundTimes(BaseModel):
    """What one round on a PC takes, from past rounds (`pathbrain.device_times`)."""

    page_s: float = PAGE_GUESS_S
    handover_s: float = HANDOVER_GUESS_S
    rounds: int = 0  # how many past rounds this rests on
    #: ``own``: this PC's rounds. ``others``: with other PCs' rounds. ``guess``: too few anywhere.
    basis: Literal["own", "others", "guess"] = "guess"

    def loading_s(self, pages: int) -> float:
        """From the first page to the last."""
        return self.page_s * pages

    def round_s(self, pages: int) -> float:
        """The PC's whole turn."""
        return self.handover_s + self.loading_s(pages)


class LiveRound(BaseModel):
    """The round being measured now, load by load. For showing only: what counts is the
    finished round, stored whole, so one that stops part-way leaves nothing behind."""

    run_id: int
    device: Optional[str] = None  # None means the PC's extension was given no name
    expected: int  # pages in the round
    records: list[LabRecord] = Field(default_factory=list)


class LabStatus(BaseModel):
    """What the test desktop is doing right now."""

    state: Literal["no_token", "off", "never_seen", "gone", "in_use", "off_hours", "ready", "measuring"]
    enabled: bool
    check_in: Optional[LabCheckIn] = None  # None: nothing heard since PathBrain started
    last_round: Optional[LabRound] = None  # None: no round since PathBrain started
    clock_skewed: bool = False
    #: Do lab results pick the crown (``lab.decides_crown``)? Auto-apply writes that profile.
    decides_crown: bool = False
    #: The sites each round loads (``lab.sites``).
    sites: list[str] = Field(default_factory=list)
    #: The extension this build ships. None: it isn't in this install.
    extension_version: Optional[str] = None


class LabBatch(BaseModel):
    """One round from the desktop: the window it measured and its page loads, in order."""

    model_config = ConfigDict(extra="forbid")
    window_id: int
    device: Optional[str] = Field(default=None, max_length=64)  # None means unnamed
    records: list[LabRecord] = Field(max_length=500)


class LoadStamp(BaseModel):
    """What measured a load. A part that isn't known is None, and is never guessed: every load
    from before stamps were kept has none."""

    extension_version: Optional[str] = None
    browser: Optional[str] = None  # "Edge 143": browsers tell a website their main version only
    sites: Optional[list[str]] = None  # the site list in force

    def differs(self, other: LoadStamp) -> bool:
        """Is it known that these are two different instruments?"""
        return any(a is not None and b is not None and a != b for a, b in (
            (self.extension_version, other.extension_version), (self.browser, other.browser),
            (self.sites, other.sites)))


class LabStored(BaseModel):
    stored: int  # 0 when this very round was stored before
    window_id: int


class LabSummaryRow(BaseModel):
    """Median paint timings per profile and load condition, from completed runs only."""

    fingerprint: str
    condition: Optional[str] = None  # None means idle (no background load)
    windows: int
    loads: int
    fcp_ms_median: Optional[float] = None  # None means no load produced the metric
    lcp_ms_median: Optional[float] = None


class LabSummary(BaseModel):
    days: int
    status: Literal["ok"] = "ok"
    rows: list[LabSummaryRow] = Field(default_factory=list)


#: Every metric the lab measures, each judged separately (lower is better for all). Adding one
#: here re-judges every past pair with it, because pairs are read from raw.
LAB_METRICS = ("largest_paint", "first_paint", "latency_under_load", "time_to_first_byte",
               "layout_shift", "blocking_time", "long_task_time", "long_task_count",
               "wait_after_first_paint", "longest_freeze")
PAINTS = ("first_paint", "largest_paint")
#: Two rounds further apart than this are not a pair.
PAIR_GAP_MINUTES = 30
#: Each paint's slowest load of a site in a round, beside its median above.
SLOW_PAINTS = ("first_paint_slowest", "largest_paint_slowest")


class WindowReading(BaseModel):
    """One completed run: each site's median for every lab metric it measured there (a metric
    never measured is absent, never 0). Sites are never pooled into one number."""

    window_id: int
    fingerprint: str
    condition: Optional[str] = None  # `lab.load_condition`. None means an idle PC on an ordinary link
    started_at: datetime
    device: Optional[str] = None  # the PC that measured it. None means it had no name
    way: Optional[Literal["tab"]] = None  # `LabRecord.way`, the same for a whole round
    link: Optional[PcLink] = None  # how that PC was connected. None means nobody had set it
    stamp: LoadStamp = Field(default_factory=LoadStamp)
    sites: dict[str, dict[str, float]] = Field(default_factory=dict)
    #: Per site, `SLOW_PAINTS`. A site loaded once has none: one load has no slow side.
    slowest: dict[str, dict[str, float]] = Field(default_factory=dict)
    #: Per site and metric, each counted load by its place in the round (0 is the site's
    #: first), so a pair can leave out both halves of a bad load (`lab._matched`).
    passes: dict[str, dict[str, dict[int, float]]] = Field(default_factory=dict)
    latency_under_load: Optional[float] = None  # None means no latency probe ran
    hiccup: Optional[str] = None  # the first page that failed or stalled. None: all went well


class ReadingKey(NamedTuple):
    """A test's profile, and everything else its `WindowReading` is made from."""

    fingerprint: str
    made_from: tuple


class LabLoad(BaseModel):
    """One page load for one metric, as measured."""

    run_id: int
    at: datetime
    value: float
    device: Optional[str] = None  # None means the PC's extension was given no name
    link: Optional[PcLink] = None  # None means nobody had set how the PC was connected
    forced: bool = False  # from a forced test or quick check, so in no head-to-head
    any_time: bool = False  # someone may have been using the PC
    outlier: bool = False  # far from this profile's other loads of the site; it still counts


class LabArrival(BaseModel):
    """One page load as the PC sent it, newest first in `LabArrivals`."""

    id: int
    at: datetime
    device: Optional[str] = None  # None means the PC's extension was given no name
    run_id: int
    site: str
    fingerprint: Optional[str] = None  # None means the test never read the firewall
    profile: Optional[str] = None
    sqm_off: bool = False
    first_paint: Optional[float] = None  # None means the page never reported it
    largest_paint: Optional[float] = None
    smoothness: Optional[float] = None
    #: ``waiting``: its test is still running, so whether it counts isn't known yet.
    state: Literal["counted", "waiting", "left_out"]
    reason: Optional[str] = None  # why it was left out
    forced: bool = False  # from a forced test or quick check, so in no head-to-head
    under_load: bool = False  # measured with the line kept busy, so judged separately
    any_time: bool = False  # someone may have been using the PC, so judged separately
    live: bool = False  # its round is still going: shown, not stored yet


class LabArrivals(BaseModel):
    """What the PC is doing and the page loads it sent last."""

    status: LabStatus
    testing: bool  # a test is running, on the NAS or the PC
    testing_profile: Optional[str] = None
    #: Pages in one round. They are stored together when it is finished; an up-to-date
    #: extension also shows each one as it finishes (``live``).
    round_loads: int
    loads_today: int  # in the last 24 hours, counted or not
    smoothness_metric: Optional[SmoothnessMetric] = None
    smoothness_unit: Literal["ms", "score", "count"] = "ms"
    arrivals: list[LabArrival] = Field(default_factory=list)


class LeftOut(BaseModel):
    """Loads kept in the raw record but left out of every result, and why."""

    reason: str
    loads: int


class SiteSpread(BaseModel):
    """Every load of one site under one profile, for one metric. The summary numbers are None
    when no load measured the metric; the quartiles also need `lab_loads.MIN_FOR_SPREAD`."""

    site: str
    fingerprint: str
    name: str
    loads: list[LabLoad] = Field(default_factory=list)  # oldest first
    median: Optional[float] = None
    fastest: Optional[float] = None
    slowest: Optional[float] = None
    quarter: Optional[float] = None  # a quarter of loads were at or under this
    three_quarters: Optional[float] = None  # three quarters were at or under this
    outliers: int = 0
    unmeasured: int = 0  # usable loads where the page never produced this metric
    left_out: list[LeftOut] = Field(default_factory=list)


class ProfileLoads(BaseModel):
    """How often loads failed under one profile. A profile that causes failures is a finding."""

    fingerprint: str
    name: str
    loads: int  # stored, counted or not
    left_out: list[LeftOut] = Field(default_factory=list)  # most common first


class RawLoad(BaseModel):
    """One stored page load exactly as the PC sent it, with what PathBrain stamped on it."""

    id: int
    run_id: int
    seq: int
    device: Optional[str] = None  # None means the PC's extension was given no name
    link: Optional[PcLink] = None  # None means nobody had set how the PC was connected
    trial: bool = False
    extension_version: Optional[str] = None  # None means it is not known
    browser: Optional[str] = None  # None means it is not known
    record: LabRecord


class RawLoads(BaseModel):
    """Stored page loads in the order they came. ``more_after`` asks for the next ones."""

    loads: list[RawLoad]
    more_after: Optional[int] = None  # None means these were the last


class LabLoads(BaseModel):
    """Every stored load behind the lab's results, one metric at a time."""

    days: int
    metric: str
    unit: Literal["ms", "score", "count"]
    metrics: list[str]
    condition: Optional[str] = None  # None means an ordinary (unloaded) link
    rows: list[SiteSpread] = Field(default_factory=list)
    profiles: list[ProfileLoads] = Field(default_factory=list)  # most often left out first


class MetricMatch(BaseModel):
    """One metric of one matchup, judged over its back-to-back pairs.

    ``call`` says who is clearly better; "unclear" means the pairs do not settle it, which is
    not a claim that the profiles are the same: ``gap_pct`` and ``gap`` carry the size.
    Gaps are b minus a, so positive means a was better."""

    metric: str
    pairs: int = 0
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    gap_pct: Optional[float] = None  # None means no pair measured it
    gap: Optional[float] = None  # in the metric's own unit; None means no pair measured it
    sites: dict[str, float] = Field(default_factory=dict)  # median gap_pct per site
    call: Literal["a", "b", "unclear"] = "unclear"


class PairResult(BaseModel):
    """One back-to-back pair: the two windows and each metric's gap in percent (b minus a),
    the median over the sites both sides loaded."""

    a_window: int
    b_window: int
    sites: list[str]
    gaps_pct: dict[str, float] = Field(default_factory=dict)


class SiteCall(BaseModel):
    """One site where one side is clearly better on one judged measure."""

    site: str
    metric: str
    better: Literal["a", "b"]
    gap_pct: float  # median over the pairs, b minus a: positive means a was better


class HeadToHead(BaseModel):
    """Profile a against profile b under one load condition.

    ``outcome``: ``won`` (``winner`` is clearly better on something and clearly worse on
    nothing, or the paints split and it is clearly nearer both bests); ``trade_off`` (each is
    clearly better on something, no winner); ``unclear`` (enough pairs, nothing settled);
    ``too_few_pairs``. Under the "typical_and_slow" rule a win is also refused, as a
    ``trade_off``, when ``site_calls`` holds a site the winner is clearly worse on."""

    a: str
    b: str
    days: int  # how far back its pairs go. 0 means all of them
    condition: Optional[str] = None  # None means an ordinary (unloaded) link
    rule: LabRule = "typical"
    #: The grading rule in force (`grade_rule`), when a person chose one: the measures multiplied
    #: together, and the only thing judged. Empty: each measure is judged by itself, by ``rule``.
    grade: list[str] = Field(default_factory=list)
    judged_on: list[str]
    pairs: int
    enough_pairs: int  # the fewest that could settle it, and only if they all go one way
    outcome: Literal["won", "trade_off", "unclear", "too_few_pairs"]
    winner: Optional[Literal["a", "b"]] = None  # None: not clear beyond the noise. Steers testing only
    #: Who is ahead, by any margin, on the grading rule (the standard one: FCP x LCP). This is what a
    #: person is shown. None: exactly level, or no pair measured the rule.
    leader: Optional[Literal["a", "b"]] = None
    #: How much nearer the winner of a paint split sits to the best of both, in percent
    #: (positive favours a). None means no pair measured both paints.
    paint_distance_pct: Optional[float] = None
    metrics: list[MetricMatch]
    site_calls: list[SiteCall] = Field(default_factory=list)
    results: list[PairResult] = Field(default_factory=list)


class Matchups(BaseModel):
    """Every pair of profiles that met back to back under one load condition."""

    days: int  # how far back the pairs go. 0 means all of them
    condition: Optional[str] = None  # None means an ordinary (unloaded) link
    grade: list[str] = Field(default_factory=list)  # `HeadToHead.grade`, the same for all
    matchups: list[HeadToHead] = Field(default_factory=list)
    names: dict[str, str] = Field(default_factory=dict)  # each profile that met, by fingerprint


class Lead(BaseModel):
    """How far the winner is in front of the next profile."""

    runner_up: str
    pct: float  # on the rule in force
    #: The next one minus the winner, by measure, in its own unit (ms for the paints). Below 0: the
    #: next one is better on this measure, although not on the whole rule.
    behind: dict[str, float] = Field(default_factory=dict)
    profiles: int  # how many were in the running, the winner included
    pairs: int  # back-to-back comparisons the winner's place rests on, light tests too
    unmet: int  # how many of the others it hasn't played a head-to-head with yet


class LabDecision(BaseModel):
    """Who the PC's pairs put in front (`lab.decide`)."""

    fingerprint: Optional[str] = None  # None: the PC hasn't compared two profiles yet
    lead: Optional[Lead] = None  # None: there is no other to lead
    detail: str


#: Where a challenger stands against the crown on the PC's evidence (`pc_order.standing`).
#: ``open``: still worth pairs. ``behind``: trailing on both paints, set aside early. ``close``:
#: many pairs and no winner. ``lost`` and ``won``: the crown's own test settled it.
PcResult = Literal["open", "behind", "close", "lost", "won"]


class PcStanding(BaseModel):
    result: PcResult
    pairs: int  # back-to-back PC pairs behind it
    detail: str
    #: The grading rule it was judged by (`HeadToHead.grade`). Another rule may say otherwise.
    grade: list[str] = Field(default_factory=list)
    days: int = 0  # the look-back it was judged by (`HeadToHead.days`)


class NextTest(BaseModel):
    """One profile in the order the PC should test them (`pc_order.line_up`)."""

    fingerprint: str
    tier: int  # a lower tier always goes first
    tier_name: str
    why: str
    result: Optional[PcResult] = None  # None means the PC has not tested it


class SiteListJSON(TypeDecorator):
    """Stores a list of site names as JSON, and checks it on every write and read."""

    impl = JSON(none_as_null=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else _SITE_LIST.validate_python(value)

    def process_result_value(self, value, dialect):
        return None if value is None else _SITE_LIST.validate_python(value)


_SITE_LIST = TypeAdapter(list[str])


class SiteList(BaseModel):
    sites: list[str]


class LabRecordJSON(TypeDecorator):
    """Stores a ``LabRecord`` as JSON and parses it back on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, LabRecord):
            value = LabRecord.model_validate(value)
        return value.model_dump(mode="json")

    def process_result_value(self, value, dialect):
        return None if value is None else LabRecord.model_validate(value)
