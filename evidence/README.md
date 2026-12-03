# Evidence index and interpretation

Use QA_REPORT.md and results/test_coverage.md as the curated evidence index. The cumulative execution log is the authoritative action chronology. Timestamps are UTC; add seven hours for Bangkok local time.

The collection contains 107 screenshots. Some filenames record the intended action rather than a successful observation. Specifically, `rules/paytable-02.png` contains the unplanned round after a harness restart, and `rules/wilds-on-the-way-detail.png` contains a later game screen after menu input during an active cascade was ignored. Neither supports rules extraction. Use `verified-wilds-detail.png` and `verified-wilds-detail-lower.png` instead. Early `min-bet*` captures include a settings menu; the verified minimum is `minimum-bet-boundary-repeat.png`. Early `max-bet*` captures include active cascades; the verified maximum is `verified-max-bet-boundary.png`.

Similarly, filenames containing `settled` or `idle` indicate an intended observation. `double-spin-settled.png` still shows a Big Win presentation; the subsequent viewport screenshots show its settled total of 4.52. `game-heap-recovery-idle.json` was captured before a long cascade sequence had ended. The verified final idle sample is `verified-idle-heap.json`, paired with `final-round-idle-check.png` and the following maximum-bet screenshot.

Raw performance snapshots contain resource timing arrays, cumulative long tasks, and rAF intervals. Early intervals cap at 10,000; use the final reset windows for scenario-specific measurements. `game_cdp` in final snapshots identifies the dedicated game-frame heap/DOM measurement. Earlier top-level CDP counters must not be interpreted as the game's isolated heap.

`commands/*.done` are archived action inputs. A timestamped suffix preserves a duplicate numeric name after a harness collision. `.cancelled` files were not executed. The script expects newly numbered JSON command files while running; archived inputs are an audit trail, not a promise that arbitrary replay is safe without inspecting current screenshots.

URLs are sanitized, credential query strings are removed/redacted, and no cookies, authorization headers, request/response payloads, or unredacted session tokens were intentionally collected. Network byte counts describe sizes only.
