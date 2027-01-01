# Numbers Claude picked

Every threshold, count, wait or default that Josh did not choose, in one place, so they can be
reviewed in one sitting. A change that adds or alters one updates this list in the same PR.

- **Where** is the name in the code (under `backend/pathbrain/`). `backend/tests/test_numbers_doc.py`
  fails if a value here and in the code differ.
- Values are the shipped defaults. A setting saved on the Configuration page wins over one.
- When Josh decides a number, move its row to the last table.
- Old-engine numbers and plain network timeouts are not listed.

## What decides a win

| Number | Value | Where | What it does |
| --- | --- | --- | --- |
| Fewest pairs before testing treats a match as finished | 8 | `lab._enough_pairs(3)` | The winner doesn't wait for it: whoever is ahead wins. Not set directly. It follows from the next row and asking three questions (first paint, largest paint, smoothness). It takes a clean sweep; mixed results take more. A rule Josh chose asks one question, so it can settle at 7. Josh, 2026-12-27: "That seems arbitrary. A win is a win." |
| Chance of finishing a match by luck | 0.05 | `lab_stats.ALPHA` | As above. Shared between the questions asked, and tightened for looking again after every pair |
| Days of pairs the winner rests on | 0 | `domain.head_to_head_rank.GradeRule().days` | 0 means every pair, however old. It is part of the rule in force, so every view uses it. Pick 7 or 30 days in the ranking card on Profile standings; the winner follows only after a press |
| Profiles that get a shape on the FCP × LCP chart | 10 | `spread_of_tests.TOP` | "Perhaps the top 10", Josh, 2026-12-27. Only for looking, like the next three |
| Share of a profile's tests its shape covers | 0.8 | `spread_of_tests.KEPT_SHARE` | The rest, furthest from the dot, are left out as outliers |
| Fewest tests that make a shape | 5 | `spread_of_tests.MIN_TESTS` | |
| Standard errors a dot is given to move each way | 1.64 | `spread_of_tests.SURE_SIGMA` | About 9 in 10 stay inside. It gives "more tests could put it #1 to #6" |
| Longest a site may take to start answering before its head-to-head is run again, in ms | 2000 | `lab.STALLED_MS` | On JM-HPDT sites usually start after 60 to 400 ms. 1,000 would catch the same 7 of 1,203 pairs, 3,000 one fewer |
| Longest gap inside a pair, in minutes | 30 | `domain.lab.PAIR_GAP_MINUTES` | Two tests further apart than this are not a pair |

## Who is tested, and how much

| Number | Value | Where | What it does |
| --- | --- | --- | --- |
| Pairs before a trailing profile steps aside | 6 | `pc_order.BEHIND_PAIRS` | It goes to the back of the line, never out of it |
| Share of those pairs it must lose, on both paints | 0.8 | `pc_order.BEHIND_SHARE` | As above |
| Pairs after which a match is too close for now | 24 | `pc_order.CLOSE_PAIRS` | Testing moves on to another match |
| PC pairs that make a profile known good | 6 | `known_good.TRIED_PAIRS` | Only when the old race has the night: it hands these over to the day |
| Old favorites that count as known good at the start | 10 | `known_good.OLD_BEST` | As above. The best of the old night race |
| Profiles in a first look unless you type another number | 20 | `domain.first_look.FirstLookAsk().top` | |
| Days a first look shows and orders by | 30 | `first_look.DAYS` | |
| Failed tries before a first look skips a profile | 3 | `first_look.TRIES` | Also the most light tests one profile gets in a night |
| Same-profile pairs that open a NAS trial | 20 | `nas_trial.SAME_PAIRS` | How much the NAS and the PC each vary on their own |
| Matchups in a NAS trial | 5 | `nas_trial.MATCHUPS` | The fastest profiles on the PC against the slowest, so there is a winner to agree on |
| Pairs per matchup in a NAS trial | 20 | `nas_trial.MATCH_PAIRS` | Then the next matchup starts |
| Days a NAS trial's pairs count | 30 | `nas_trial.DAYS` | |
| Failed tries before a NAS trial leaves a matchup for the night | 3 | `nas_trial.TRIES` | |
| Time between page starts in the staggered loading test, in ms | 2000 | `stagger_trial.STAGGER_MS` | Josh: "maybe 2 seconds each" |
| Rounds in the staggered loading test | 12 | `stagger_trial.ROUNDS` | Every profile is measured both ways once a round |
| Profiles in front that SQM off meets in its match | 20 | `off_match.OPPONENTS` | Two pairs each, so 40. One pair is off by about 4.4% on FCP x LCP; 40 bring the average to about 0.7%. The 4 light comparisons so far had SQM off 35 ms (3%) behind on largest paint |
| Rounds in the line-up of very different profiles | 8 | `line_up.ROUNDS` | Everyone meets everyone once a round, so 112 head-to-heads per profile. In a simulation with the PC's noise, a true lead of 1% then finishes first 85% of the time, and 2% nearly always |
| Head-to-heads per matchup in a round | 2 | `line_up.PAIRS` | Each goes first once |
| Untried profiles in one turn of light tests | 10 | `night.CHAIN` | Then the shares are looked at again |
| Seconds one matchup follows another by day before your settings go back for a moment | 3600 | `allday.SESSION_S` | So monitoring and Auto-apply get their turn |
| Seconds after which the shares of testing time are counted afresh | 86400 | `matchmaking.COUNT_S` | |
| Pairs in the middle every profile starts with | 16 | `head_to_head_rank.PULL` | A profile with 4 pairs keeps about a fifth of the lead they show, one with 50 about three quarters. It keeps one lucky test from winning. Larger trusts results less. Tried from 0 to a million on 216 real pairs, 2026-12-27: none predicted a hidden pair better than another |
| What a light test's pair weighs against a head-to-head's | 0.5 | `head_to_head_rank.LIGHT_WEIGHT` | Each light test sits in two pairs, so at a half every test counts once |
| The most one pair can move a profile, in usual gaps | 4 | `head_to_head_rank.MOST` | The usual gap is the median of all pairs that differ. Every pair still counts, but a page that stalled for seconds counts as a big gap, not a huge one. Smaller also trims ordinary big gaps |
| Firewall errors in a row that end a night | 3 | `night.ERRORS` | |
| Nights between SQM off races | 3 | `config_store.DEFAULT_CONFIG.duel.sqm_off_every_nights` | |

## Which page loads and PCs are used

| Number | Value | Where | What it does |
| --- | --- | --- | --- |
| Seconds without input before a PC is idle | 300 | `config_store.DEFAULT_CONFIG.lab.pages.idle_seconds` | |
| Processor use that makes a PC busy, in percent | 60 | `config_store.DEFAULT_CONFIG.lab.pages.busy_cpu_pct` | A load measured while busy is left out |
| Slowest screen drawing allowed, in ms per frame | 50 | `config_store.DEFAULT_CONFIG.lab.pages.max_frame_ms` | A load drawn slower is left out |
| Longest a page may take, in ms | 25000 | `config_store.DEFAULT_CONFIG.lab.pages.page_timeout_ms` | Longer is left out as not finished |
| Wait after a page has loaded, for late paints, in ms | 3000 | `config_store.DEFAULT_CONFIG.lab.pages.settle_ms` | About half of a test's time |
| Leave a page sooner, once nothing on it changed for this long, in ms | 0 | `config_store.DEFAULT_CONFIG.lab.pages.quiet_ms` | 0 is off: every page gets the whole wait. Stays off until stored loads show it changes no result |
| Longest a loaded page may take to answer the extension, in ms | 5000 | `config_store.DEFAULT_CONFIG.lab.pages.answer_ms` | Longer is left out as not finished |
| Longest between two looks at a page, on average, for its smoothness to count, in ms | 500 | `interpret.visual_fill.MOST_BETWEEN_MS` | A heavy page is looked at less often, so a freeze can be off by about this much |
| Share of the view that counts as filled | 0.9 | `interpret.visual_fill.FILLED` | Wait after FCP and longest freeze stop here. People call a page loaded at about this much |
| How close to the best PC counts as equally good | 0.9 | `desktop.AS_GOOD` | Keeps two alike PCs from trading places |

## Around a firewall switch

| Number | Value | Where | What it does |
| --- | --- | --- | --- |
| Pause after a switch at night, in seconds | 3 | `config_store.DEFAULT_CONFIG.duel.settle_seconds` | Before pages are loaded |
| Pause after a switch, in seconds | 10 | `test_queue.SETTLE_S` | Before pages are loaded, in every test but the night race's. The PC opens its test tab meanwhile |
| Testing hours a test needs left to start, in minutes | 8 | `test_queue.PAIR_MINUTES` | A pair takes about 4 |
| Minutes kept clear before the night race | 10 | `test_queue.NIGHT_MARGIN_MINUTES` | |
| Wait after a PC goes quiet mid-test, in minutes | 5 | `test_queue.RETRY_MINUTES` | For every kind of test |
| Wait for the test before to leave, in seconds | 10 | `test_queue.LEAVE_S` | Only Force test now; then it says so and gives up |
| Time a PC gets to update its extension, in seconds | 180 | `test_queue.UPDATE_WAIT_S` | Once per version, with no test running, on PCs with automatic updates on |
| Wait after somebody closes the test tab, in minutes | 60 | `test_queue.SHOOED_MINUTES` | Closing it means "not now" |
| How often the PC whose turn is next asks for work during a session, in ms | 1000 | `desktop.ASK_SOON_MS` | So it starts within a second of the firewall being ready. The extension allows no less |
| How often a PC asks for work otherwise, in ms | 5000 | `config_store.DEFAULT_CONFIG.lab.pages.ask_every_ms` | |
| Clean watched writes before a setting may change by day | 3 | `known_good.PROOF_WRITES` | |
| Break in the connection that counts as an outage, in ms | 1000 | `known_good.OUTAGE_MS` | |

## What the Profiles table calls better or worse

It never picks the winner.

| Number | Value | Where | What it does |
| --- | --- | --- | --- |
| Standard errors a gap must clear | 3 | `results_table.CLEAR_SIGMA` | Against SQM off |
| Tests needed on each side | 8 | `results_table.MIN_TESTS` | |
| Rankings whose worked-out pairs are kept in memory | 8 | `lab_pairs.QUESTIONS_KEPT` | One per combination of measures. A ninth drops the one used longest ago, which is then worked out again when asked for. Changes only how fast a page is |
| Tests read from their page loads before what was read is written to the file a restart starts from | 50 | `kept_reads.SAVE_EVERY` | A restart reads at most this many tests again, well under a second. The file is about 20 MB and takes 0.2 s to write. Changes only how fast the first page after a restart is |
| Loads before one can be marked an outlier | 8 | `lab_loads.MIN_FOR_SPREAD` | Marked, and still counted |

## Decided by Josh

| Number | Value | Where | What Josh said |
| --- | --- | --- | --- |
| Page loads per site in a back-to-back, day and night | 2 | `config_store.DEFAULT_CONFIG.lab.loads_per_site` | "Do it", 2026-12-27, to two instead of three: about 15 matchups an hour instead of 11, each nearly as reliable. Before that at least 3, 2026-12-26 |
| Page loads per site in a first look | 1 | `domain.first_look.FirstLookAsk().loads` | "1-2 iterations per profile", 2026-12-26 |
| Hours before the same two profiles meet again | 8 | `domain.matchmaking.TestingTime().rest_hours` | "don't rerun the same back to back more than once in 8 hours", 2026-12-27 |
| Profiles in the top group | 12 | `domain.matchmaking.TestingTime().top` | Our proposal; "Perfect! Carry on", 2026-12-27. So are the next five |
| Percent of the day for the top | 40 | `domain.matchmaking.TestingTime().day.top` | |
| Percent of the day for challengers | 60 | `domain.matchmaking.TestingTime().day.challengers` | |
| Percent of the night for the top | 30 | `domain.matchmaking.TestingTime().night.top` | |
| Percent of the night for challengers | 30 | `domain.matchmaking.TestingTime().night.challengers` | |
| Percent of the night for untested profiles | 40 | `domain.matchmaking.TestingTime().night.untested` | |

The six profiles written for the line-up (`line_up.MADE`: 300 to 880 Mbit, quantum 300 or 9000, target 2 to
20 ms, interval 20 or 100 ms, limit 1024 or 10000) were our proposal too. "Yes, build and race all eight",
2026-12-31. The other two are SQM off and number one.
