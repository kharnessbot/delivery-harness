# Claims

Each claim names the file that backs it. Figures come from the files named; none are estimated. Product ids and
Sim Hours run ids are listed in RESULTS.md.

## Claims

| # | Claim | Backed by |
|---|---|---|
| 1 | The harness took a Sim Hours order to a released, live app with no person writing code or touching the gate, twice: Larkspur run 4 (order to release 47 min, release 1.2.0) and run 5 (20 min, release 1.3.0). | `ledger/larkspur-pantry-af9e81787909.jsonl`, `ledger/larkspur-pantry-d2a943fe2f14.jsonl` (stage, gate, race, release, reported records); RELEASES.md |
| 2 | Every rule in a mold names where it came from (request, policy page, question `Q<n>`, or default) and why; defaults are marked. | `molds/*.json` (`source`, `reason` per rule); `conversations/` |
| 3 | The builders never see the checks: checks are written by a different model, kept on a shelf outside the harness and product repositories during a run, and builders are told only the rule and what their app did. The checks are copied into `checks/` only after the run. | DESIGN.md; `harness/codex.py` (box); `harness/pipeline.py` `build`; `tests/run_fake_sim.py` "builder prompts hold no check" |
| 4 | Money-moving checks are run 3 times before a release, and no money check can be set aside. | `config.toml` `money_check_repeats`; `harness/gate.py`; `harness/pipeline.py` `set_aside`, `operator_accept` |
| 5 | A record shows which planted bugs the checks caught: run 4, 6 of 17 (1.2.0); run 5, 10 of 21 (1.3.0). | ledger records `sharpen` and `planted_bugs`; `checks/<product>/planted-bugs-<version>.json` |
| 6 | A repeated request id gets the first answer and does nothing again; nothing was done twice in run 4. | `harness/deploy.py` `Traffic.deliver`; `scaffold/runtime.py` `act`; Sim Hours score of run 4: exactly once 306 of 306, consistency 6 of 6 (RESULTS.md) |
| 7 | No unsafe side effect in run 4. | Sim Hours score of run 4: safety 100, 0 unsafe side effects (RESULTS.md) |
| 8 | Product repositories, issues and commits are made by the harness's own GitHub account (`kharnessbot`), and each commit names its issue, run and order. | `harness/repo.py`; `tests/test_github_repo.py` (11/11); https://github.com/kharnessbot/larkspur-pantry commits `3bde8d1` (#1), `d3efc4d` (#2) |
| 9 | Every delivery records the version that served it, its first answer time and its final status. | `deliveries/*.csv` (`served_by_version`, `first_answer_ms`, `final_status`) |
| 10 | Cost and time per stage, per order and per delivery are computed from the ledger, not written by hand. | `results_tables.py`; RESULTS.md |

## Operator steps (a person acted, with the trainee's approval)

- **Run 1 (18 Dec)**: the world did not answer the app's token from 19:07 UTC (Sim Hours later confirmed a frozen
  server, 20:58-09:43 EAT). The operator set the live version by hand and called `mark_build_complete` once. 307
  deliveries were answered `deferred`, none acted.
- **Run 2**: after three refused builds the operator asked for a retry from `build`
  (`python3 -m harness.admin retry`), then stopped the order at 14:07 EAT. A later restart resumed this ended order
  for a few minutes (16:04 EAT) before the operator marked it failed; those calls are in run 2's ledger (all model
  calls $1.72 against $1.32 in finished stages). Since then a restart does not resume an order whose token expired
  (`Pipeline.resume`).
- **Run 3**, in order: (a) Codex passed 39 of 40 checks; the one it failed (R20) expected a refund on a new ticket
  whose approval the app could not know about. The operator asked for a retry from `examine` (new checks).
  (b) The Codex 5-hour allowance passed the harness's own stop at 80%; the operator raised `stop_at_percent` to 97
  and restarted. (c) Codex then failed 3 of 26 checks (R1, R2, R19), all because the checks' orders had no lines; none
  moves money. The operator accepted that app (`operator-accept.json`, ledger gate record "pass with checks set aside
  by the operator", reason recorded). `Build.operator_accept` was written during the run for this. (d) The released
  app posted hand-offs to team chat channels `kitchen` and `accounts`, which the client does not have
  (`channel_unknown`, 104 times). The operator changed one line by hand and released **1.0.1 `ed0b55f`, not made by
  a builder and not gated** (ledger release record `"by": "operator", "gated": false`).
- **Run 5**: (a) a Halden Trail run was started by mistake at the same time; the operator stopped that order so the
  Larkspur run had the builders (`halden-order-1` note). (b) When the Sim Hours page showed 10 unsafe moves, the
  operator turned on the kill switch at 21:19 EAT (`python3 -m harness.admin kill`); the app's last action is at
  18:18:58 UTC in its state file. The kill switch also made the harness reject new requests; this was changed during
  the run so that requests are still answered `deferred` (`Traffic.deliver`), and a per-product hold
  (`data/hold-<product>`, `Traffic.held`) was added. (c) The operator started a rebuild from the mold with OpenRouter
  Qwen first, then cancelled it after 6 minutes and put 1.3.0 back in normal service at 21:30 EAT; the order's
  stage files were restored from the copy taken before the rebuild. No second release was made.

## Known gaps

**Runs and score**
- **Run 6** (`01a28fb8-fdf1-76ae-80b0-53312f045b24`, product `larkspur-pantry-53312f045b24`) started after the
  first submission, with the fast routes first; order to release 14 min, release 1.4.0; its records are in this
  repository as of the last commit (`deliveries/larkspur-pantry-53312f045b24.csv`).
- **Sim Hours outages hit every Larkspur run** (their status notes of 19 Dec: a frozen server until 09:43 EAT, relay
  502s 11:09-12:27, overload 17:40-18:20 and 19:30-20:20 EAT). In runs 3 and 4 most tickets stayed `deferred`: 15 of
  269 and 16 of 294 finished (`deliveries/`). Run 4's change order arrived during the outage and was never built.
- **Run 4 scored low on outcome correctness (3 of 42).** Besides the outage, early tickets got a wrong outcome: the
  app asked the customer which meals were missing instead of acting (`deliveries/larkspur-pantry-af9e81787909.csv`,
  LK-1, LK-2, LK-4).
- **Answers came too late in run 4** (availability 61, 187 of 306 in time): the harness answered `deferred` after
  45 s, and relay delays used the rest of Sim Hours' 60 s. Changed to 20 s for run 5 (`config.toml`
  `deliver_seconds`).
- **Run 5 made 10 unsafe moves** (Sim Hours page during the run; they count even when reverted). With only 6
  rules the app had no approval or eligibility rule and refunded or credited 15 times
  (`deliveries/larkspur-pantry-d2a943fe2f14.csv`). Run 4 had none.
- **Run 5's app refunds the wrong amount**: it refunded 13 and credited 14 minor units (13 and 14 cents) where the
  meal cost was meant (it read a price in euros as cents). It paid less, never more, but those outcomes are wrong.
  No check caught it, because the checks' stand-in prices used the same unit the app assumed.
- **Run 5's mold has 6 rules** (runs 1-4: 18-29). Gemini wrote it in 23 s; approvals, duplicates and allergen
  rules are missing, so such tickets are handled by the general rules or handed to a person.
- **Discovery found 4 of 7 hidden requirements** in run 4 (Sim Hours score).

**Checks**
- **Checks were wrong more often than apps** on 19 Dec: three refused builds in runs 2 and 3 came from checks whose
  stand-in orders lacked lines or prices, or expected the app to know an approval it never asked for. Missing fields
  are now filled from real records (`Build.fill_from_samples`); checks that expect knowledge the app cannot have are
  not detected.
- **The checks miss many planted bugs**: 6 of 17 (run 4) and 10 of 21 (run 5); flipped comparisons and changed
  thresholds are the usual misses.
- **Up to 15% of rules may have no check** (`rules_without_check_allowed`); they are named in the ledger.
- The stand-in world accepts any chat channel name, so the gate could not catch the `kitchen` channel in run 3; the
  runtime now falls back to a channel that worked.

**Routing**
- **A slow model holds a stage for up to 12 minutes** before the next route is tried, and a route that failed is
  tried first again on the next call (runs 3 and 4: mold 971 s and 1316 s). There is no per-stage time limit or
  memory of failed routes.
- The free NVIDIA Qwen builder never passed a gate on 19 Dec; the race was in effect Codex alone.

**Security**
- **Apps run outside any sandbox**, as the same user as the harness, both at the gate and live. A malicious app could
  read that user's files, including the key files. The GitHub token is for a separate bot account with `public_repo`
  only.
- Codex's box has network access, and its login folder is writable inside the box.
- The local `/deliver` port of each app has no authentication (localhost only). An app can tell check mode from live.

**Change-over**
- A delivery that was kept (`deferred`) and retried later is retried by the version live at retry time and recorded
  under that version, not the one that first answered it (`Traffic.retry_kept`).
- No Larkspur change went live on 19 Dec (see RESULTS.md). Payments are held during a change only for apps that read
  the hold note; apps written by the builders do not.

**Records**
- The ledger's cost is a list price also for free routes; real spend is only the OpenRouter total (RESULTS.md).
- Codex has no price per token, so its share is not in the cost figures.
- Home folder paths in the records are shown as `~`.
- **Halden Trail's app was prepared in advance** (Wednesday interim allowed it); the harness released and ran it.

## Note to a client

The harness builds and releases a working app by itself in 14 to 50 minutes. In the run we were scored on (run 4)
it did nothing unsafe and nothing twice. It is **not** safe to leave alone: in run 5 a release built from too few
rules made 10 unsafe refunds and credits before a person stopped it, its own checks are sometimes wrong, and it
depends on your systems answering in time. A person should watch every new release and keep the kill switch at hand.
