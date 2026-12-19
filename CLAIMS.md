# Claims

Each claim names the file that backs it. Figures come from the files named; none are estimated.
`[after the run]` marks the parts filled in once the Larkspur run of 19 Dec has closed.

## Claims

| # | Claim | Backed by |
|---|---|---|
| 1 | The harness takes an order from Sim Hours to a released, live app without a person writing the code (Friday scenario). | `[after the run]` ledger/, RELEASES.md, https://github.com/kharnessbot/larkspur-pantry |
| 2 | Every rule in a mold names where it came from (request, policy page, question `Q<n>`, or default) and why; defaults are marked. | each product's `mold.json` / `MOLD.md`; `conversations/` |
| 3 | The builders never see the checks: checks are written by a different model, kept outside the product and harness repositories, and builders are told only the rule and what their app did. | DESIGN.md; `harness/codex.py` (box); `harness/pipeline.py` `build`; `tests/run_fake_sim.py` check "builder prompts hold no check" |
| 4 | Money-moving checks are run 3 times before a release. | `config.toml` `money_check_repeats`; `harness/gate.py` |
| 5 | A record shows which planted bugs the checks caught. | `planted-bugs-<version>.json` in the checks repository; ledger entries `planted_bugs` |
| 6 | A repeated request id gets the first answer and does nothing again; a repeated event under a new id does nothing again. | `harness/deploy.py` `Traffic.deliver`; `scaffold/runtime.py` `run_once`; rehearsal check "same request_id five times at once, one answer" |
| 7 | A change goes live without stopping traffic, and every delivery records the version that served it. | `harness/deploy.py` `switch`; `deliveries/`; rehearsal check "no delivery rejected or late [162 deliveries, versions 1.0.0, 1.1.0]" |
| 8 | Product repositories, issues and commits are made by the harness's own GitHub account, and each commit names its issue and run. | `harness/repo.py`; `tests/test_github_repo.py` (11/11); the product repositories |
| 9 | When the world does not answer the app's token, the harness still goes live after 3 minutes and finishes kept deliveries once it answers, each side effect once. | `harness/deploy.py` `_spawn`, `retry_kept`; `tests/test_world_down_start.py` (6/6) |
| 10 | Cost and time per stage, per change and per delivery are computed from the ledger. | RESULTS.md, `ledger/` |

## Known gaps

**Runs**
- **Larkspur run of 18 Dec (run `01a28a70-97f2-7036-92cb-4b063245970a`) served nothing.** The app was built and passed
  the gate (release 1.0.0, commit `59a343b`), but from 19:07 UTC the run's app token got no answer from the world
  (tools/list and tools/call timed out for 20-60 s) while the factory token answered on the same address in 1.4 s.
  Another trainee reported the same on their run at the same time. To get past the harness waiting for a healthy
  app, the operator (with the trainee's approval) set the live version by hand and called `mark_build_complete` once
  with the factory token. 307 deliveries were answered `deferred`; none acted on the world. This run's product
  repository was never pushed (the push address was empty). It is not the submitted run.
- **Halden Trail's app was prepared in advance**, not written by the harness's builders, as the Wednesday interim
  allowed. The harness committed, released and ran it. Its issues are files in the repository (`issues/`), made by
  the harness on Wednesday; no GitHub issues were made for it afterwards.

**Checks**
- **The checks miss many planted bugs**: on Larkspur (18 Dec) the first checks caught 6 of 23 planted bugs; the
  `sharpen` stage then wrote more checks for the weak rules and the app was gated again (ledger entry `sharpen`,
  h6 ledger). After release the offline rehearsal caught 10 of 22 (1.0.0) and 12 of 24 (1.1.0). Flipped comparisons
  and changed thresholds are the usual misses.
- **Up to 15% of rules may have no check** (`rules_without_check_allowed`); they are named in the ledger.
- In the real-model rehearsal of 19 Dec on free routes only (`work/evidence-0905`, first run), the gate released
  apps that were wrong on three cases the checks did not catch: a gift (E7), one part of a kit (E9), and after the
  change a $172 refund paid without the new $150 approval. Three generic fixes followed (rule texts, not their reasons,
  must hold every number of a change order, and the change order wins over answers that only repeat the old rule;
  read fields must be fillable from the person's words alone; values no rule names are written in the ledger). A
  first try that made the rule writer add rules for unknown values made things worse (14 of 17: it chose "ask the
  customer") and was taken back. The rehearsal after the fixes passed 16 of 17: E7, E9 and the change were right.
- **When the first reader model fails, the fallback misreads.** In that rehearsal the free Gemini route refused 12
  reads during a burst; Nemotron read the same 12 "Unused, refund please." messages as "used", so 12 refunds were not
  paid. On paid routes Gemini comes first through OpenRouter; the fallback is not fixed.

**Security**
- **Apps run outside any sandbox**, as the same user as the harness, both at the gate and live. The code screen
  (allowed imports, no `open`/`eval`/`exec`) can be bypassed. A malicious app could read files of that user, including
  the key files. Mitigation today: the GitHub token is for a separate bot account with `public_repo` only.
- Codex's box has network access (needed for its model), and its login folder is writable inside the box.
- The local `/deliver` port of each app has no authentication (localhost only).
- An app can tell check mode from live mode.

**Change-over**
- Payments are held during a change only for apps that look at the hold note (the prepared Halden app did); apps
  written by the builders do not, so the old version may move money under the old rule until the switch.

**Cost**
- Codex is used through a ChatGPT subscription and has no price per token, so its share is not in the cost figures.
  Prices of other models are list prices in `config.toml` `[prices]`.

**Changes made after the 18 Dec run** (GitHub repositories and issues, going live during a world outage) are tested
offline and in one local rehearsal; `[after the run]`.

## Note to a client

`[after the run]`
