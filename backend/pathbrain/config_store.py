"""Persisted runtime benchmark configuration.

This is the user-editable configuration that drives benchmarks and scoring:
ICMP/DNS/TCP/TLS/HTTP targets, the SOPS weights, and the normalization
thresholds. It lives in the database (``AppConfig`` row, key ``"benchmark"``)
so it can be edited at runtime via the API/UI, with sensible defaults seeded on
first use.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from .domain.frozen import FrozenTools
from .metrics import COMPLETION, SOPS, default_thresholds, default_weights
from .logging_config import get_logger
from .models import AppConfig

log = get_logger("config_store")

CONFIG_KEY = "benchmark"

# Scoring rubric defaults are derived from the single metric registry
# (``pathbrain.metrics``) — weights, thresholds, axis membership and calibration
# all live there, so a new metric is a one-place change. These names are kept for
# back-compat with existing importers.
DEFAULT_WEIGHTS: dict[str, float] = default_weights(SOPS)
DEFAULT_COMPLETION_WEIGHTS: dict[str, float] = default_weights(COMPLETION)
DEFAULT_THRESHOLDS: dict[str, dict[str, float]] = default_thresholds(SOPS)
DEFAULT_COMPLETION_THRESHOLDS: dict[str, dict[str, float]] = default_thresholds(COMPLETION)

# Identifier for the active scoring rubric (curve + thresholds). Bump when the
# calibration changes so historical scores can be tracked/re-graded.
DEFAULT_RUBRIC_VERSION = "perceptual-v5"

DEFAULT_CONFIG: dict = {
    "icmp": {
        # Two representative anycast resolvers (was three); 10 pings × 0.25s interval each
        # is the bulk of ICMP wall-clock, so each dropped target saves ~2.5s/iteration.
        "targets": ["1.1.1.1", "8.8.8.8"],
        "count": 10,
        "interval_s": 0.25,
        "timeout_s": 2.0,
    },
    "dns": {
        # Each provider: a label and the resolver IP. "local" uses system DNS.
        "providers": [
            {"name": "Cloudflare", "server": "1.1.1.1"},
            {"name": "Google", "server": "8.8.8.8"},
            {"name": "Quad9", "server": "9.9.9.9"},
            {"name": "Local", "server": "local"},
        ],
        # Two hostnames (was three) — enough to exercise each resolver without tripling
        # the lookup count.
        "hostnames": ["google.com", "cloudflare.com"],
        "timeout_s": 3.0,
    },
    "tcp": {
        # host:port pairs to measure connection establishment against (was three).
        "targets": [
            {"host": "1.1.1.1", "port": 443},
            {"host": "google.com", "port": 443},
        ],
        "timeout_s": 5.0,
    },
    "tls": {
        "targets": [
            {"host": "google.com", "port": 443},
            {"host": "github.com", "port": 443},
        ],
        "timeout_s": 5.0,
    },
    "http": {
        # Two full-page downloads (was three) — each is a real byte transfer.
        "urls": [
            "https://www.google.com/",
            "https://github.com/",
        ],
        "timeout_s": 15.0,
    },
    "browser": {
        # Headless-Chromium page loads (Playwright). Emits `total_render_ms`,
        # which activates the `render` SOPS weight automatically. Requires
        # Playwright + Chromium (bundled in the Docker image); degrades
        # gracefully where unavailable.
        "urls": [
            "https://www.google.com/",
            "https://github.com/",
        ],
        "timeout_s": 30.0,
        # Cap the `networkidle` settle so a never-idle page (trackers/long-poll) doesn't
        # pay up to the full 30s nav timeout every URL. The wait still lets late resources
        # land for the smoothness metrics, just bounded.
        "networkidle_timeout_s": 5.0,
        # The browser is the heaviest probe. It runs at most this many of the run's
        # iterations (the cheap network probes still run the full `iterations`), since
        # paint/page-load metrics are stable enough that fewer browser samples suffice —
        # a big wall-clock cut. Its Chromium is reused across these iterations.
        "iterations": 2,
        "wait_until": "load",
        "headless": True,
        # ── Look like a normal browser ────────────────────────────────────────────
        # Sites serve headless/automated clients a different page — or a challenge
        # page — and a measurement of that is a measurement of nothing a person sees.
        # These are the three cheap, legitimate tells, all recorded in `config_used`
        # so every run says what client it measured as. Deliberately NOT a stealth
        # arms race: a site that still challenges after this doesn't want automated
        # loads, and the right answer is a different site.
        # "new" = Chromium's new headless mode (the real browser, not the legacy
        # headless shell — `--headless=new`); "legacy" = the old mode.
        "headless_mode": "new",
        # Clears `navigator.webdriver` (`--disable-blink-features=AutomationControlled`).
        "hide_automation": True,
        # "auto" = a current desktop-Chrome string matching the bundled Chromium's major
        # version (the legacy default announces itself as "HeadlessChrome"); "" keeps
        # Playwright's default; any other string is used verbatim.
        "user_agent": "auto",
        # Playwright's default context is 800×600 — a phone-sized desktop nobody has.
        "viewport": {"width": 1920, "height": 1080},
        "locale": "en-US",
        # IANA zone for the page's clock; "" = the container's.
        "timezone_id": "",
        # After the cold (first-visit) load of each page, load it once more in the SAME
        # context with the HTTP cache disabled: warm sockets and TLS/QUIC sessions, every
        # byte still fetched. Most of a person's clicks are warm — a site's next page reuses
        # its connections — and the crown is graded on cold loads only, so this records the
        # repeat-visit reading beside it (`warm_*` metrics, display-only) and the Methodology
        # page's "Cold vs warm crown" card says whether the two rank the profiles alike. A
        # warm load doubles that iteration's page loads, so it runs on a run's FIRST
        # iteration only (the audit needs a per-profile median across runs, not a reading
        # on every page of every iteration): True = first iteration, "every" = every
        # iteration (twice the browser time), False = off.
        "warm_loads": True,
        # Chromium is reused across a run's iterations — and across a whole duel window —
        # and a browser process that lives for hours bloats: context setup and close grew
        # 5–9× over a day in the drift audit while the network phases stayed flat. So the
        # plugin RECYCLES it (close + relaunch, ~1 s) after this many page loads or this
        # many minutes since launch, whichever comes first, at the next seam between runs.
        # 0 disables either bound.
        "recycle_after_pages": 60,
        "recycle_after_minutes": 30,
        # Screenshot + HAR feed only the artifacts UI (no scored metric), so they're off by
        # default now — set true to capture them for debugging a specific run.
        "screenshot": False,
        "har": False,
        # CPU-intensive CDP screencast that captures a per-frame JPEG filmstrip,
        # used only to derive the *pixel-based* Speed Index / paint-cadence
        # diagnostics. Off by default: the scored SOPS smoothness now comes from
        # the byte-arrival metrics (byte_earliness/longest_stall/perceived_time),
        # which isolate the network layer without the screencast cost. Enable to
        # also capture the visual filmstrip + Speed Index.
        "filmstrip": False,
        # HTTP/3 (QUIC) testing. Off by default (Chromium negotiates HTTP/2 over
        # TCP). When enabled, QUIC is turned on and *forced* onto the target
        # origins so loads actually use HTTP/3 — without forcing, the per-URL
        # context teardown means Alt-Svc discovery never carries to a second
        # connection and every load stays on HTTP/2. `force_quic_origins` is an
        # optional list of `host:port`; when empty it's derived from `urls`.
        "http3": False,
        "force_quic_origins": [],
    },
    # What a run measures. `methodology_only` (default): only the plugins whose metrics the
    # current methodology REQUIRES — the browser, since the crown is FCP × LCP ×
    # network_stall_all — plus the `always` list. The five probes (ICMP/DNS/TCP/TLS/HTTP)
    # never fed the crown and cost about half of every run, so they are skipped; the
    # browser's per-plugin iteration cap is lifted so every iteration measures the crown.
    # Set false to run the full suite as before (Completion axis, probe weather covariates).
    "measurement": {
        "methodology_only": True,
        # Plugins measured on every run regardless: the Away test's home reference.
        "always": ["portable"],
    },
    # Default number of full-suite iterations to run and average per benchmark.
    # Averaging across iterations reduces per-run variability. Editable per run.
    "iterations": 3,
    # Continuous monitoring: when enabled, the scheduler runs the suite on an
    # interval so a stable windowed "rolling" score can be computed over time.
    "monitoring": {
        "enabled": False,
        "interval_minutes": 15,
        # Watchdog: fail any run still in progress after this many minutes.
        "run_timeout_minutes": 30,
        # Probe watchdog: abandon a single plugin call that hasn't returned in this many
        # minutes (see ``probes``). Far above any legitimate probe, far below "all
        # night" — it is what stops one unanswered browser call from parking the whole
        # pipeline. Must stay below ``coordinator.STALE_HOLDER_S`` so a stalled probe
        # recovers as a failed measurement before the session itself is evicted.
        "probe_timeout_minutes": 10,
    },
    # Settings-vs-responsiveness correlation: flag a settings change as
    # significant when the median SOPS moves by at least this percent.
    # Was the MACHINE healthy while a run measured? A degraded host makes the browser
    # itself slower, and that lands inside FCP and LCP through the render phase — so the
    # run's graded numbers are the machine, not the link, and the profile that happened to
    # be live wears it in its pooled median forever. Each run's host-side readings (the
    # browser's own context setup/close and timing reads, plus render-to-first-paint — all
    # shaping-immune) are read as a ratio against what this machine does when it is well
    # (the 25th percentile of recent history, robust to a contaminated stretch). Past
    # `degraded_ratio` the run is quarantined by the comparability gate; past
    # `strained_ratio` it is flagged and still counts. See `instrument_health`.
    # The write path (``firewall_guard.py`` + ``link_watch.py``): every write is on a
    # ledger and every write's window is pinged. Deliberately **no rate settings**: this
    # section carried a minimum reconfigure gap, an hourly reconfigure budget, a
    # post-outage cooldown and a deploy gate, all on the theory that how *often* PathBrain
    # wrote was the hazard. The ledger disproved it — the cost was one field (``flows``,
    # now non-writable), not the rate — so the throttles are gone and what remains only
    # measures. If a write rate ever needs limiting again, the evidence for it should come
    # from the ledger first, as this did.
    "firewall": {
        # Link watch (``link_watch.py``): a continuous ping beside every write, so each
        # ledger row says what it cost — and, crucially, so the gaps with NO write in
        # flight are on the same record. Read-only ICMP; it never touches the firewall.
        #
        # **Default OFF, deliberately.** It was built to answer "which of the writes
        # PathBrain already makes is the one that hurts?", and it answered: the ones
        # carrying `flows`, which is now not writable at all. Left on it costs 10 ICMP
        # packets a second forever — 864,000 a day — plus three permanent threads and a
        # growing `link_gaps` table, and it feeds one page: no score, no gate, no decision.
        # Turn it on from the Firewall page when a write path is actually under suspicion.
        "watch_enabled": False,
        # Sends per second per target. 5 Hz resolves a 250 ms gap while costing ten packets
        # a second across both targets.
        "watch_hz": 5,
        # The address pinged *through* the firewall. The firewall's own address is read from
        # the configured provider — nobody should have to retype what PathBrain already knows.
        "watch_through_target": "1.1.1.1",
    },
    "instrument": {
        "enabled": True,
        "strained_ratio": 1.8,
        "degraded_ratio": 3.0,
        # Host readings a run needs before it can be judged at all — one slow phase is
        # not a sick machine, and no opinion never quarantines.
        "min_quantities": 2,
        # Recent runs the healthy baseline is built from: bounded by the question ("what
        # does this machine do lately?"), never by all of time.
        "baseline_runs": 400,
    },
    # Host-quiet gate (`host_pressure.measured_quiet`): a round counts only when at most
    # `max_host_share` of its legs ran while the NAS was busy with something other than
    # PathBrain. Off by default. When on, the duel records a failing round but does not
    # count it, so the match runs a replacement round — at most `max_replacement_rounds`
    # per match, after which rounds count as before, so a busy night cannot loop.
    "host_quiet": {
        "enabled": False,
        "max_host_share": 0.0,
        "max_replacement_rounds": 10,
    },
    # What a publish does by itself once history is re-graded (`publish_followthrough`): the
    # prior methodology's top `reseed_top` winners (confident under it) that have fewer than
    # `reseed_iterations` comparable iterations under the new version are queued for exactly
    # that many, as a winner-first refresh. A re-weighting publish re-grades history whole and
    # queues nothing; an instrument publish (sites, client, a new metric) quarantines the old
    # runs and this is what gives the new field its first data without a button. 0 = off.
    "publish": {
        "reseed_top": 10,
        "reseed_iterations": 5,
    },
    "correlation": {
        "significant_change_pct": 5,

        # A profile needs at least this many runs before it's treated as
        # confident (legacy; superseded by min_iterations below).
        "min_runs": 5,
        # A profile needs at least this many *total iterations* (summed across its
        # runs) before it's treated as confident. Iterations — not run count — are
        # the unit of signal: a 15-iteration run carries far more than a 1-iteration
        # one. Eligible for a "best" badge / significance calls once met.
        "min_iterations": 15,
        # Crown tie-awareness (informational co-leader labelling; the crown itself is
        # the highest-median argmax, no hysteresis). Two profiles are a statistical tie
        # unless the median gap exceeds BOTH an absolute floor (guards against splitting
        # on rounding) AND ``crown_tie_sigma`` standard errors of the median difference.
        # The SE is IQR/√n, so — unlike the old raw-IQR fraction — the bar *tightens as
        # runs accrue*: collecting data can break a tie two heavily-sampled profiles
        # would otherwise be stuck in. σ=2 ≈ a ~2-SE (roughly 95%) separation.
        "crown_tie_sigma": 2.0,
        # Recent-evidence window for the informational "Overall (recent)" column
        # (`overall_recent`): each profile's crown grade recomputed over only its most
        # recent N iterations — the drift lens showing what its Overall would be on current
        # evidence. The VERDICT deliberately pools all time (a ~100-iteration window spans
        # only a few days ≈ one weather regime per profile, so ranking on it compared
        # different profiles' different weather head-on and thrashed). 0 disables the column.
        "crown_window_iterations": 100,
        "crown_tie_min_margin": 0.5,
    },
    # Baseline "SQM off" test: occasionally disable shaping on every pipe and benchmark the
    # unshaped link, to see what SQM is actually buying. When `enabled`, the scheduler kicks
    # one nightly at the configured local (container TZ) `hour`:`minute`; it disables SQM on
    # all pipes, waits `settle_seconds` for the link to stabilize, benchmarks `iterations`
    # iterations, then restores each pipe's prior state. All quantities are also overridable
    # per on-demand ("run now") request.
    # Portable (away) test: what a plain browser tab on any device measures — a synthetic
    # CDN resource waterfall, a streamed download and warm round trips — so a hotel or
    # client-site network can be read "vs home" from the same device. The resource list,
    # stream object and round-trip probe are the RECIPE; changing any of them changes the
    # instrument version, and older home runs stop being admitted as a reference (the
    # portable analogue of a site publish). Defaults live in ``portable.DEFAULT_CONFIG``
    # (every default URL verified to send Timing-Allow-Origin + CORS ``*``); override
    # here to add origins or change sizes.
    "portable": {
        # This section is ALSO the `portable` plugin's config: the runner reads `enabled`
        # and `iterations` (how many of a run's iterations the plugin runs, one portable
        # pass each). One per run: the home baseline accrues a sample from every run
        # anyway, and each pass is the phone's whole recipe (warm-up + waterfalls + a
        # streamed download), so a second one bought little and cost every run.
        "enabled": True,
        "iterations": 1,
        "min_home_runs": 5,
        # Where the plugin finds its own app (the Away page it drives + the recipe API).
        "self_url": "http://127.0.0.1:8000",
    },
    # Background load (`background_load`): a fixed household mix (a paced video-like stream
    # plus full-speed download and upload bursts) that runs while a benchmark measures, so
    # the shaper has a queue to act on. Off by default; the recipe defaults live in
    # ``background_load.DEFAULT_SPEC``. Override a component here to change the mix (that
    # changes the recipe id, so old and new runs are never pooled).
    "background_load": {
        "enabled": False,
    },
    # The night's tests on a PC (`night`), in the ``duel`` section's hours. `light_first` False gives the
    # night back to the old race. `stopped_until` is set by the Stop button.
    "night": {"light_first": True, "stopped_until": None},
    # How testing time on a PC is shared out (`matchmaking`). Its defaults are `domain.matchmaking.TestingTime`'s.
    "testing_time": {},
    # All-day testing (`allday`): the live settings against good profiles, a pair at a time, in the
    # testing hours set on a PC. It switches the live firewall profile, so it ships off.
    "allday": {
        "enabled": False,
        "profiles": [],
        "paused_until": None,
        "paused_because": None,
    },
    # Desktop lab (`lab`): the field recorder extension in lab mode, on a wired desktop,
    # measures real page loads while a PathBrain run holds a profile live. Off by default.
    # ``sites`` must also be on the extension's site list there.
    "lab": {
        "enabled": False,
        "sites": ["wikipedia.org", "news.google.com", "reddit.com", "youtube.com", "slickdeals.net"],
        "loads_per_site": 2,
        "max_window_minutes": 30,
        # The device name of the only PC that may measure; null lets any ready PC (`desktop`).
        "device": None,
        # When true, the lab's back-to-back matches decide the crown Auto-apply follows
        # (`verdict._lab`); until one is won, there is no crown and nothing is applied.
        "decides_crown": False,
        # What stands in for smoothness (`domain.lab.SmoothnessMetric`); null judges paints only.
        "smoothness_metric": "layout_shift",
        # How a match is won (`domain.lab.LabRule`): "typical", or "typical_and_slow" to judge
        # the slowest loads too and refuse a win to a profile clearly worse on any site.
        "rule": "typical",
        # How the PC loads pages (`domain.lab.PageSettings`); it picks a change up at its next ask.
        "pages": {
            "idle_seconds": 300,
            "away_seconds": 60,
            "page_timeout_ms": 25000,
            "settle_ms": 3000,
            "quiet_ms": 0,
            "open_tab_ms": 15000,
            "answer_ms": 5000,
            "leave_page_ms": 5000,
            "view_width": 1280,
            "view_height": 800,
            "max_frame_ms": 50,
            "busy_cpu_pct": 60,
            "sleep_gap_ms": 10000,
            "ask_every_ms": 5000,
            "forced_ask_ms": 2000,
            "lock_wait_ms": 120000,
            "lock_second_pass_ms": 150000,
        },
    },
    "baseline_test": {
        "enabled": False,
        "hour": 1,
        "minute": 0,
        "iterations": 10,
        "settle_seconds": 30,
    },
    # Crown follower: keep the firewall on the crowned "best" profile as the crown moves.
    # Event-driven — each completed run triggers a cheap single-profile filter, and the full
    # standings recompute runs only when that run could actually have moved the crown. Every
    # full check *records* any crown change (the churn ledger behind the "how often does the
    # best change?" stat — tracking is always on and read-only). Only when `enabled` does it
    # also *write*: if the firewall isn't on the crown, it applies the crown's writable
    # fields via provider.apply() (one-way, like "Apply this profile"; never applies the
    # SQM-off profile or one unreachable from the live environment). `interval_minutes` is
    # the slow *backstop* full check (default 6h) that catches what run-completion events
    # can't see — re-grades, external firewall edits between runs, config changes.
    "crown_follow": {
        "enabled": False,
        "interval_minutes": 360,
        # No crowning policy: the Verdict decides (`verdict.current`): the PC's pairs with
        # ``lab.decides_crown`` on, else the night race. A stored legacy ``policy`` value is ignored; nothing reads it.
        # The LCP-first crown's band (`pooled_field.lcp_first_crown`, shown as evidence beside
        # the Verdict): a profile qualifies when its median LCP is within this many percent
        # of the best, and the fastest FCP among the qualifiers is named. The owner's stated
        # trade: ~10% of LCP for FCP.
        "lcp_band_pct": 10.0,
        # The FCP-first crown's band (`pooled_field.fcp_first_crown`), the mirror trade: a
        # profile qualifies when its median FCP is within this many percent of the best, and
        # the fastest LCP among the qualifiers is crowned.
        "fcp_band_pct": 10.0,
        # The speed budget (`crowning.speed_budget`) for a methodology with no judgement block
        # (v20 and earlier; v21 on states its own): the crown may not be clearly slower than
        # the fastest LCP by more than lcp_pct, or the fastest FCP by more than fcp_pct.
        "speed_budget": {"enabled": True, "lcp_pct": 20.0, "fcp_pct": 25.0},
        # Which verdict ORDERS the field: "ring" (default) or "pooled" (the old behaviour).
        #
        # A duel round is a paired, interleaved comparison under shared weather — a
        # controlled experiment. The pooled Overall averages runs taken at different times
        # under conditions never held equal. On the same question the controlled comparison
        # wins, so where the ring has real head-to-head evidence for a profile it orders it,
        # and pooled orders only the profiles the ring has never produced a round for —
        # seeding which of the unraced to race first, which is what a macro map is good at.
        #
        # This is display + standings ordering. It deliberately does NOT feed the duel's own
        # matchmaking (that would make the ladder circular) or Explore (whose model is
        # fitted in pooled-Overall space) — see `crowning.rank_field`.
        "ranking": "fused",
    },
    # The fused ranking (the Overall page) has NO config block on purpose: its one
    # parameter, the pooled slack τ, is measured from the ledger (`overall_ranking`), and a
    # setting for it would be a human weight on the evidence — the thing the fit replaces.
    # Interleaved head-to-head duel ladder (the adjudication engine): strict A/B/A/B
    # alternation, paired verdicts via a sequential test that stops the moment a matchup is
    # decided — then the winner stays on and the next challenger steps up.
    "duel": {
        # Nightly schedule (like baseline_test): armed/off + the time to run, expressed in
        # `timezone` (IANA; "" = container-local), running for `duration_minutes`.
        "enabled": False,
        "hour": 3,
        "minute": 0,
        "timezone": "",
        "duration_minutes": 120,
        # Blackout hours (`schedule.in_blackout`): local [start_hour, end_hour) ranges in
        # `timezone`, e.g. [{"start_hour": 7, "end_hour": 12}] or [{"start_hour": 23,
        # "end_hour": 2}] across midnight. A scheduled or continuous session does not start
        # inside one, and one that is running closes at its edge (open matches carried, like
        # a window close); its Explore share goes with it. Empty = no blackout.
        "blackout": [],
        # Sequential stopping rule (Wald SPRT on the pair-win rate): H0 p=0.5 vs H1 p=`p1`
        # at ~95% confidence (`alpha` two error rates), with a minimum of `min_pairs` before
        # any verdict, a futility cap of `max_pairs`, and a practical-significance floor —
        # a statistical winner whose median pair delta is under `min_margin` Overall points
        # is recorded as a draw (real but meaningless differences don't reshuffle anything).
        # How a bout is judged. "margins" (default) tests the paired Overall differences
        # with a Wilcoxon signed-rank test — it uses HOW MUCH each pair was won by, which
        # is where the evidence lives; measured against a true 1-point edge it decides
        # ~2.4x as often as the sign test it replaced. "pair_wins" is that legacy sign
        # test (counts winners, ignores margins) and is kept for comparison.
        "method": "margins",
        # An explicit "N wins in a row ends the bout" rule. 0 = derive it from the
        # statistical threshold (8 in a row under the default settings). Set it to 3 for a
        # snap verdict: on a nightly ladder a wrong call is cheap and self-correcting, and
        # at a true 1-point edge 3-in-a-row still names the better profile ~91% of the time.
        "streak_wins": 0,
        # Who the champion fights.
        #
        # "ring" (default) is the operating model: always be running the bout most likely to
        # unseat whoever holds the belt. Challengers are ordered by the RING'S OWN findings —
        # each one's optimistic ceiling on the fitted head-to-head rating (`duel.contender_order`)
        # — so a strong or an unknown profile gets the ring and one the ladder has already
        # beaten waits its turn. This replaced ordering by the pooled Overall, which made the
        # ladder circular: the duel exists to check the pooled verdict, so the pooled verdict
        # must not decide who gets checked. Pooled keeps one job — seeding profiles that have
        # never been in the ring and so have no other signal.
        #
        # "leaders" is that former behaviour (reachable profiles closest to the pooled crown,
        # limited-data heirs first), kept for comparison. "heirs" is the oldest, exploring
        # order, which samples untested profiles harder (better for a fresh field).
        # Keep the ladder running instead of once a night: a perpetual race that keeps
        # accruing head-to-head evidence, so a better profile can surface at any hour.
        # Sessions still hold the coordinator lock and still restore the baseline; the gap
        # leaves the pipeline free for monitoring and manual runs in between.
        "continuous": False,
        "continuous_gap_minutes": 5,
        # The exploration share: this fraction of every session's window is spent measuring
        # Explore's top bet (the candidate we would back, ranked on the pessimistic end of
        # its measured band), `explore_iterations` each, so the field the ring fights over
        # keeps growing with the smartest untried profiles — which the ring then duels.
        # A share of the window, so it scales with it: ~1-2 bets in two hours, ~6 a night.
        # 0 turns it off. See `explore_share`.
        "explore_share": 0.05,
        "explore_iterations": 5,
        # The share's turns alternate: a new bet, then a top-up of the thinnest live threat
        # (the under-sampled heir with the highest posterior ceiling) for `explore_iterations`
        # more — so the thin profiles the bets mint get settled, not only added to.
        "explore_mature": True,
        # The prospect seat: with two or more seats, one is kept for a thin profile whose
        # pooled ceiling still reaches the crown (`LIVE_THREAT_TIER`), so promising
        # under-sampled profiles are raced every night instead of waiting behind the Overall's
        # tied rivals. A prospect match is capped at `prospect_max_pairs` rounds — enough to
        # mature it past the confidence bar and earn a ring rating, or to say it won't
        # deliver — and the ordinary tiers take it from there.
        "prospect_seat": True,
        "prospect_max_pairs": 12,
        # SQM off is raced against the crown every this many nights (0 = never), in the
        # prospect seat: what shaping buys, measured back to back (`duel.sqm_off_due`).
        "sqm_off_every_nights": 3,
        "contenders": "ring",
        "contender_top_n": 8,
        "p1": 0.70,
        "alpha": 0.05,
        # Defaults are the "balanced" preset (duel.PRESETS) so a fresh install reads back
        # as a named choice rather than as "custom".
        "min_pairs": 8,
        "max_pairs": 30,
        # 0 = a consistent win counts, however small — matching the pooled crown, which
        # likewise has no margin floor ("the profile that wins wins"). Raise it only to
        # ignore differences too small to care about.
        "min_margin": 0.0,
        # A decided matchup isn't re-fought for this many HOURS (the ladder moves on).
        #
        # Hours, not days, and short: the cooldown exists so a settled question doesn't eat
        # the window, not to retire a pairing. A week is most of a continuous ladder's
        # useful life — the leaders are the first pairs fought, so they are the first
        # cooled, and the ring is left to profiles nobody has raced. Six hours lets the
        # top of the table be re-examined the same night while still moving on within a
        # session. (Legacy configs storing `rematch_days` are read for CHAMPION FRESHNESS
        # below, which is what that field also governed — see `rematch_hours`.)
        "rematch_hours": 6,
        # How stale the duel champion may be before the crowning policy stops acting on it
        # and falls back to the pooled crown. A SEPARATE question from the cooldown, and it
        # used to share `rematch_days` with it: dropping the cooldown to hours would
        # otherwise have made automation abandon the champion every time the ladder paused
        # for an afternoon.
        "champion_freshness_days": 7,
        # How many standard errors to subtract from the fitted rating when ORDERING the
        # standings. 0 (default) ranks on the rating itself — the ring's own finding about
        # who beat whom. Raise it to rank on a conservative floor instead, which demands a
        # record be *measured* before it can lead.
        #
        # It was 1.0, and on a real ledger that overturned head-to-head results: a
        # challenger with rating 1687 ±146 (floor 1541) ranked below a leader on 1563 ±17
        # (floor 1546) — five points of floor, on a bar eight times wider than the gap,
        # putting the profile that won the match underneath the one that lost it. Whoever
        # wins the duel wins the duel; the floor stays as the sortable "Proven" column for
        # anyone asking the other question.
        #
        # The trade is real and worth stating: at 0 a single lucky 3-0 outranks a deep
        # winning record (measured: 1696 vs 1581). The lever for THAT is the rating prior
        # below, which shrinks a thin record toward the field instead of letting an error
        # bar overturn a result.
        "rank_sigma": 0.0,
        # Standard errors of the difference a lead must clear before the standings call
        # it real. Matches the pooled crown's `correlation.crown_tie_sigma`, so the two
        # verdicts mean the same thing by "tied". Flags only — it never reorders.
        "tie_sigma": 2.0,
        # Virtual pairs against a phantom average opponent, added to every profile's record
        # before fitting. Keeps unbeaten records finite and shrinks thin ones toward the
        # field. Measured against a 3-0 snap versus a deep winning record: 4 → the snap
        # rates 1696 vs 1581; 8 → 1621 vs 1583; 16 → 1569 vs 1584 (the snap finally ranks
        # below). Raise it if single-match records keep topping the table.
        "rating_prior_pairs": 4.0,
        # Which rule names the champion — the WINNER the ring reports, what the crowning
        # policy applies. Who DEFENDS is the lineal belt-holder under every rule with a
        # title (`duel.defender_reference`); the two are separate questions.
        #
        # "rating" (default) — the ring's #1 on the standings' own order: the fitted
        #   Bradley-Terry rating with `rank_sigma` standard errors subtracted (0 below).
        #   Measured over 30 simulated nights on the live ring's noise, the rating names the
        #   true best profile 7-11 points more often than the belt at every horizon past
        #   night 3 (see the note above `duel.RATING_RULE`): the belt is a chain of
        #   custody, blind to every bout its holder didn't fight, while the rating reads
        #   the whole ledger.
        #
        # "lineal" — the title itself: you take the belt by beating the profile that holds
        #   it, provided your whole shared record with it then favours you on BOTH counts
        #   (more matches won and more rounds won). The aggregate gate is vacuous on a
        #   first meeting, so what decides whether the belt churns is `min_margin`: at 0 a
        #   win by 0.01 Overall points is a win. Still what governs who defends, and still
        #   shown beside the champion.
        #
        # "rating_floor" — the oldest rule: the #1 by the conservative floor
        #   (`rating - RANK_SIGMA*se`). It made the title unwinnable in practice — the
        #   holder defends every bout, so no challenger ever accumulates the second
        #   opponent its error bar needs to shrink enough to overtake.
        "crown_rule": "rating",
        # Seconds to wait after writing a profile to the firewall before measuring it.
        # Each run is preceded by a setPipe + reconfigure, which rebuilds the queues; the
        # baseline test has always waited for the link to settle before believing a
        # measurement and the duel should too. Symmetric across both sides, so it never
        # biased a verdict — it just put reconfiguration noise into every pair, and noise
        # costs pairs. 0 restores the old measure-immediately behaviour.
        "settle_seconds": 3,
        # Adjust each round's margin for the measuring machine's own speed (``host_adjust``):
        # the change in the host's context-setup / close / timing-read / render readings
        # between a challenger leg and its belt legs, priced by a regression fitted on the
        # ledger's same-profile leg pairs. Measured on the live ledger it removes ~36% of
        # held-out leg noise, so a match needs roughly a third fewer rounds. It switches
        # itself off (and says so on the record) when the fit doesn't earn its place.
        "host_adjust": True,
        # Benchmark iterations per LEG of a round — one profile's side of one head-to-head
        # comparison. This is the lever that decides whether the ring can resolve your
        # field at all, and it is not a preference: it is set by the measurement noise.
        #
        # Measured on a real link: per-run Overall noise is ~2.3 points, so a round's margin
        # (a difference of two runs) carries ~3.3 points of noise — while the observed
        # long-run edges between top profiles are 0.17-0.30 points. At one iteration a leg
        # that is a 3.3-point ruler measuring 0.3-point differences, and no stopping rule
        # can rescue it; the recorded margin of a 3-round match is ~1.3 whether the true
        # edge is 0.3 or exactly zero.
        #
        # Taking the median of k iterations divides that noise by sqrt(k), and rounds needed
        # for a confident call fall in proportion: at a 0.3-point edge, 468 rounds at 1
        # iteration, 156 at 3, 94 at 5. It is a win on EQUAL wall clock, not just per
        # round — measured on a simulated field at the live ring's noise (rating #1 on the
        # true best, balanced rule, the same window): 3 iterations at 6 bouts a night
        # reached 62% by night 10 and 86% by night 30; 5 iterations at 4 bouts 78% and 94%;
        # 5 at only 3 bouts (17% LESS wall clock) 78% and 92%. Fewer, cleaner rounds beat
        # more, noisier ones, so the default is 5 (`duel.DEFAULT_ITERATIONS_PER_ROUND`).
        "iterations_per_round": 5,
        # The same, for a leg the PC is free to measure when the PC decides the crown
        # (`duel.pc_leg_iterations`): the NAS's scores decide nothing then, and the PC waits
        # for them. 0: no NAS pass, the PC measures alone (`pc_leg`), a third less time per leg.
        # With no PC free, a leg runs `iterations_per_round`.
        "nas_iterations_with_pc": 0,
        # The ring's shape (see `duel._run_ring`). `belt_every`: the belt's reference leg
        # recurs every N legs — 3 (the default, `duel.DEFAULT_BELT_EVERY`) is B C D B C D,
        # a third more challenger legs per hour at up to two legs' distance from the belt;
        # 2 is strict alternation (B C B D…, every challenger leg has a belt leg on both
        # sides, the strongest shared-weather guarantee). It was 2, and at 2 a default
        # two-hour window gave each seat about seven rounds against a `min_pairs` of eight,
        # so no match could reach a verdict inside one night and carried matches were the
        # norm. `weather_by_distance` prices the trade from this link's own history; an
        # install still on 2 is moved by `upgrade_config`, one that chose it keeps it.
        # `seats`: challengers in the ring at once, sharing the same belt legs and weather
        # window; a seat refills the moment its match decides.
        "belt_every": 3,
        "seats": 2,
        # Run duel legs with the browser plugin alone. Every crown metric is browser-derived
        # and the weather stamp still has the browser's own nav_dns/nav_tcp/nav_tls/
        # nav_request phases to read, so a browser-only leg scores and stamps as before;
        # what it drops is the probes' share of every leg. Off by default so the duel runs'
        # pooled contribution keeps carrying the Completion metrics.
        "browser_only": False,
    },
    # Historical trends: baseline a metric over this many days of history, judge a
    # run against the median over the last `window_hours`, and require at least
    # `min_samples` runs in a (weekday, hour) bucket before trusting its baseline
    # (otherwise the relative reading widens to a coarser time context).
    "trends": {
        "lookback_days": 90,
        "window_hours": 2,
        "min_samples": 3,
    },
    "rubric_version": DEFAULT_RUBRIC_VERSION,
    # Challenger race tuning.
    "challenger": {
        # During a race, re-run the crowned incumbent whenever its newest run is older
        # than this many minutes, so challengers are judged against a *contemporaneous*
        # bar (removes time-of-day drift) and the crown's own confidence band stays
        # tight + re-validated. 0 disables incumbent refresh.
        "incumbent_refresh_minutes": 60,
        # A confident profile whose newest run is older than this many minutes is re-raced
        # (ordered closest-to-winner first), so the race verifies stale standings — not
        # just under-min profiles. 0 disables stale-confident re-racing.
        "contender_stale_minutes": 180,
    },
    # Tools that overlap the head-to-head duels and may not start a session (`frozen`).
    # True = frozen; set one to False to turn that tool back on.
    "frozen_tools": FrozenTools().model_dump(),
    # Autonomous experiment engine. Disarmed by default; it never writes to the
    # firewall unless `enabled` is true, and `dry_run` logs intended changes
    # without applying. Window hours use the container's local time (set TZ).
    "experiment": {
        "enabled": False,       # master arm switch
        "dry_run": True,        # log intended changes, do not apply
        "auto_promote": False,  # keep the winner at window close (else restore baseline)
        "window": {
            "days": [1, 3],     # weekdays allowed: 0=Mon … 6=Sun
            "start_hour": 2,    # local hour (inclusive)
            "end_hour": 5,      # local hour (exclusive); start>end means overnight
        },
        "pipe_uuid": "",        # target shaper pipe (blank = first discovered)
        "param": "quantum",     # which FQ-CoDel param to sweep
        "candidates": [],       # values to try, e.g. [1514, 2000, 3000]
        "dwell_minutes": 10,    # hold each value this long before benchmarking it
        "min_trials_per_value": 3,
        "improve_pct": 5,       # winner must beat baseline by this % to auto-promote
    },
    "weights": DEFAULT_WEIGHTS,
    "thresholds": DEFAULT_THRESHOLDS,
    # Completion rubric — the secondary infra axis, separate from SOPS.
    "completion_weights": DEFAULT_COMPLETION_WEIGHTS,
    "completion_thresholds": DEFAULT_COMPLETION_THRESHOLDS,
}


def default_rubric() -> dict:
    """The scoring rubric portion of the defaults (weights + thresholds + version)."""
    return {
        "rubric_version": DEFAULT_RUBRIC_VERSION,
        "weights": copy.deepcopy(DEFAULT_WEIGHTS),
        "thresholds": copy.deepcopy(DEFAULT_THRESHOLDS),
        "completion_weights": copy.deepcopy(DEFAULT_COMPLETION_WEIGHTS),
        "completion_thresholds": copy.deepcopy(DEFAULT_COMPLETION_THRESHOLDS),
    }


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` onto a copy of ``base``."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def get_config(session: Session) -> dict:
    """Return the effective benchmark config (defaults merged with stored)."""
    row = session.get(AppConfig, CONFIG_KEY)
    if row is None:
        return copy.deepcopy(DEFAULT_CONFIG)
    return _deep_merge(DEFAULT_CONFIG, row.value or {})


def save_config(session: Session, new_config: dict) -> dict:
    """Persist a (partial) config, merged over defaults. Returns effective config."""
    row = session.get(AppConfig, CONFIG_KEY)
    merged_stored = _deep_merge(row.value or {}, new_config) if row else new_config
    if row is None:
        row = AppConfig(key=CONFIG_KEY, value=merged_stored)
        session.add(row)
    else:
        row.value = merged_stored
    session.commit()
    return _deep_merge(DEFAULT_CONFIG, merged_stored)


# ── One-time config upgrades ──────────────────────────────────────────────────────────
#
# A default is only a default until a value is stored, and the Duels page stores the whole
# statistical block the moment a preset is chosen — so a better default that lands in a
# release never reaches an install that has ever touched the page. When a measurement
# changes what the right value IS (not a taste, a number), the change has to be carried
# onto stored config, once, and it has to leave a deliberate custom value alone. Each
# upgrade is named, applied exactly once (the names are recorded on their own row, never
# in the effective config), and moves a value only from the OLD default it replaces: an
# install on 4 iterations a round, or on the "quick" preset, or on the floor rule, chose
# that and keeps it.

UPGRADES_KEY = "config_upgrades"


def _upgrade_rounds_of_five(stored: dict) -> dict | None:
    from .duel import DEFAULT_ITERATIONS_PER_ROUND, PRIOR_ITERATIONS_PER_ROUND

    d = stored.get("duel") or {}
    if d.get("iterations_per_round") == PRIOR_ITERATIONS_PER_ROUND:
        return {"duel": {"iterations_per_round": DEFAULT_ITERATIONS_PER_ROUND}}
    return None


def _upgrade_balanced_stopping_rule(stored: dict) -> dict | None:
    """The snap preset (3 in a row ends it) measured worst of the four on a month of
    nights: at five iterations a round, rating #1 on the true best by night 10 / 30 was
    snap 77 / 90 %, quick 80 / 96, balanced 91 / 96, strict 92 / 99 — and snap moved the
    belt 0.15 times a night against balanced's 0.01. Balanced is the shipped default; an
    install that chose snap is moved onto it, and any other choice is kept."""
    from .duel import preset_config, preset_for

    d = stored.get("duel") or {}
    if any(k in d for k in ("alpha", "min_pairs", "max_pairs", "streak_wins")):
        effective = _deep_merge(DEFAULT_CONFIG["duel"], d)
        if preset_for(effective) == "snap":
            return {"duel": preset_config("balanced")}
    return None


def _upgrade_winner_by_rating(stored: dict) -> dict | None:
    d = stored.get("duel") or {}
    if d.get("crown_rule") == "lineal":
        return {"duel": {"crown_rule": "rating"}}
    return None


def _upgrade_fused_field_order(stored: dict) -> dict | None:
    """The field's primary order used to be a partition — ring-rated profiles by Elo first,
    everyone else by raw pooled Overall — which put a five-iteration 95 above the
    3000-iteration crown and compared two scales that were never calibrated to each other.
    The shipped default is now the fused Overall on one scale. An install still on the old
    default ("ring") is moved onto it; one that chose "pooled" chose that and keeps it."""
    c = stored.get("crown_follow") or {}
    if c.get("ranking") == "ring":
        return {"crown_follow": {"ranking": "fused"}}
    return None


def _upgrade_belt_every_three(stored: dict) -> dict | None:
    """The belt leg used to recur every second leg (strict alternation), which gave each
    seat about seven rounds in a default two-hour window against a ``min_pairs`` of eight
    — no verdict inside one night. The shipped default is now every third leg, a third
    more challenger legs per hour. An install still on the old default is moved; one on
    any other cadence chose it and keeps it. (An install that chose 2 while 2 was the
    default is indistinguishable from an untouched one, the same accepted trade as every
    upgrade here; the page's own field puts it back in one edit.)"""
    from .duel import DEFAULT_BELT_EVERY, PRIOR_BELT_EVERY

    d = stored.get("duel") or {}
    if d.get("belt_every") == PRIOR_BELT_EVERY:
        return {"duel": {"belt_every": DEFAULT_BELT_EVERY}}
    return None


def _upgrade_two_loads_per_site(stored: dict) -> Mapping[str, Mapping[str, int]] | None:
    """Josh chose two page loads per site over three (2026-12-27): about a third more back-to-backs an
    hour, each nearly as reliable. An install that saved the old default is moved; any other number
    was chosen and is kept. Pairs already measured with three loads keep counting."""
    match stored:
        case {"lab": {"loads_per_site": 3}}:
            return {"lab": {"loads_per_site": 2}}
    return None


CONFIG_UPGRADES: list[tuple[str, Callable[[dict], dict | None]]] = [
    ("duel-rounds-of-five", _upgrade_rounds_of_five),
    ("duel-balanced-stopping-rule", _upgrade_balanced_stopping_rule),
    ("duel-winner-by-rating", _upgrade_winner_by_rating),
    ("field-order-fused", _upgrade_fused_field_order),
    ("duel-belt-every-three", _upgrade_belt_every_three),
    ("lab-two-loads-per-site", _upgrade_two_loads_per_site),
]


def applied_upgrades(session: Session) -> dict[str, str]:
    row = session.get(AppConfig, UPGRADES_KEY)
    return dict((row.value or {}).get("applied") or {}) if row is not None else {}


def upgrade_config(session: Session) -> list[str]:
    """Apply every config upgrade not yet recorded; returns the names applied this call.

    An upgrade whose condition doesn't hold is still recorded as applied — it was
    considered and had nothing to move — so a value the person later sets by hand is never
    revisited on the next restart.
    """
    done = applied_upgrades(session)
    applied: list[str] = []
    stamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    for name, step in CONFIG_UPGRADES:
        if name in done:
            continue
        row = session.get(AppConfig, CONFIG_KEY)
        stored = copy.deepcopy(row.value or {}) if row is not None else {}
        update = step(stored)
        if update:
            merged = _deep_merge(stored, update)
            if row is None:
                session.add(AppConfig(key=CONFIG_KEY, value=merged))
            else:
                row.value = merged
            log.info("Config upgrade %s applied: %s", name, update)
            applied.append(name)
        done[name] = stamp
    urow = session.get(AppConfig, UPGRADES_KEY)
    if urow is None:
        session.add(AppConfig(key=UPGRADES_KEY, value={"applied": done}))
    else:
        urow.value = {"applied": done}
    session.commit()
    return applied


def reset_config(session: Session) -> dict:
    row = session.get(AppConfig, CONFIG_KEY)
    if row is not None:
        session.delete(row)
        session.commit()
    return copy.deepcopy(DEFAULT_CONFIG)
