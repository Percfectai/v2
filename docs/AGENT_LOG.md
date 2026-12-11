# Agent log

One line per action an AI agent takes on this repo. Newest first. Add the line in the same PR as the change.

Format: `YYYY-MM-DD HH:MM (TZ) | agent | action | commit or PR | approved by`

- `approved by` is the person who said yes to the action. Write `none` only for read-only checks.
- Code changes go into `docs/AI_LOGBOOK.md` as well. This file records every action, including ones that changed nothing.

## Log

2026-12-09 | agent | Created this log and backfilled the reverts below | PR (branch claude/agent-log) | Nick

2026-12-09 | agent | Restored P-Video 2 Pro to Spicy videos (undid revert of #62) | 04ff9c9 on main | Nick

2026-12-09 | agent | Reverted "Add last-10 recent strip to Photos and Videos pages" | 6576845 on main | Nick

2026-12-09 | agent | Reverted "Add P-Video 2 Pro to Spicy videos (#62)" | e031f99 on main | Nick

2026-12-09 | agent | Reverted "fix: pre-charge credits before image generation (#54)" | 7ce36a7 on main | Nick

2026-12-09 | agent | Reverted "feat: CI pipeline, deploy trigger, workflow hardening (#65)" | 6730d28 on main | Nick

2026-12-09 | agent | Reverted credit_wallet.py to restore site stability (earlier revert, pre-dates this log) | a818c60 on main | Nick

2026-12-09 | agent | Opened PR #68: SpicyAPI request timeout 30s to 90s | PR #68 (claude/spicy-timeout-and-kinds) | Nick

2026-12-09 | agent | Opened PR #69: hid dollar costs from customer-facing price text | PR #69 (claude/hide-provider-costs) | Nick

2026-12-09 | agent | Opened PR #70: video length slider replaces presets | PR #70 (claude/video-length-slider) | Nick

2026-12-09 | agent | Opened PR #71: memory fit for free plan (1 worker, 4 concurrent jobs) | PR #71 (claude/fit-free-plan-memory) | Nick

2026-12-09 | agent | Closed PR #67 (service-role library insert); not to be redone | PR #67 closed | Nick

2026-12-09 | agent | Wiped private_library_items.prompt back to NULL (undid an earlier backfill) | live DB | Nick

2026-12-09 | agent | Applied DB constraint change: widened generation_jobs_kind_check to include character and motion kinds | live DB migration | Nick

2026-12-09 | agent | Stashed unpushed error-code work (PF-101 to PF-999) and did not deploy it | stash@{0} | Nick

2026-12-09 | agent | Read-only: checked git history for a protected-files guard; none exists on main | none | none

2026-12-09 | agent | Read-only: checked API key pool and concurrency limits in code | none | none
