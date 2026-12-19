# Evidence index: one traced example per graded row

Each line names the file and the line (or field) where the fact can be checked. All files are in this repository.
The example product is Larkspur Pantry run 4: Sim Hours run `01a28ef2-9a1f-7076-9eb9-af9e81787909`, product id
`larkspur-pantry-af9e81787909` (RESULTS.md, row 4).

## Discovery and molds: one rule back to the conversation turn

| Step | Where | What it says |
|---|---|---|
| Conversation turn | `conversations/larkspur-pantry-af9e81787909.jsonl`, line 20 (`"n": 19`) | question 19 to Róisín on ticket statuses; her answer: "Customers often complain twice about the same box. Merge the second ticket into the first and act once." |
| Rule | `molds/larkspur-pantry-af9e81787909.json`, `rules[4]` | `id` R5, `source` "Q19", text: merge the later ticket into the earlier one with `helpdesk_merge` and act once; `reason` quotes Róisín's answer |
| Defaults | same file, every rule with `"source": "default"` (20 of 29 in this mold) | rules nobody answered; marked `DEFAULT (nobody answered this)` in the product repository's `MOLD.md` |

## Build and traceability: one release from issue to commit to run

| Step | Where |
|---|---|
| Repository and issue made by the harness's own account | `harness/repo.py` class `GitHub` (`ensure_repo`, `open_issue`), token `GITHUB_BOT_TOKEN` of the account **kharnessbot**; https://github.com/kharnessbot/larkspur-pantry/issues/2 |
| Commit | **`d3efc4d6d247a2c662ceda67eff63494769c7e21`**, author `delivery-harness[bot] <kharnessbot@users.noreply.github.com>`, message "1.2.0: first release (#2) / Issue: #2 / Run: 01a28ef2-9a1f-7076-9eb9-af9e81787909 / Order: larkspur-order-1 / Closes #2", tag v1.2.0 |
| Ledger | `ledger/larkspur-pantry-af9e81787909.jsonl` line 137: `type` release, version 1.2.0, commit d3efc4d…, issue 2, `stage_runs` (the 11 stage runs behind the commit) |
| Routing choice of the build stage | `config.toml` `[routes] build` = Codex CLI and NVIDIA Qwen racing; ledger line 114: `race`, released `codex/gpt-6.3-astra` |
| Gate pass that allowed it | ledger line 113: gate, builder Codex, attempt 3, 0 failed of 36, `pass`; after sharpening, line 135: attempt 2, 0 of 38, `pass` |
| Reported to Sim Hours | ledger lines 139-140: `reported`, `mark_build_complete`, version 1.2.0 |
| Listed | RELEASES.md, Larkspur row 1.2.0 |

## Checks and gate: one check, the rule it covers, and what it misses

| Step | Where |
|---|---|
| Where checks live | DESIGN.md "Where the checks live": a shelf outside every builder's box during the run, copied to `checks/<product>/` after it |
| Examiner configuration | `config.toml` `[routes] examine` (Nemotron 3.5 Super VL, never a builder), `money_check_repeats = 3`, `rules_without_check_allowed`; prompt `harness/prompts.py` `EXAMINE` |
| The check | `checks/larkspur-pantry-af9e81787909/checks-in-use-larkspur-order-1-codex-gpt-6-3-astra.json`, check `R5-duplicate-merged-into-earlier-act-once`, `rules: ["R5"]`, not a money check: a second ticket about the same box must end `handled` with `helpdesk_merge(T-2 into T-1)` and must not refund, credit or reply |
| Its results | `checks/larkspur-pantry-af9e81787909/gate.jsonl`: passed in every attempt (lines 1-6) |
| What it misses | it uses one customer and two tickets that name the same meal; it does not test two tickets about **different** boxes of the same customer (wrongly merged), a third duplicate, or a duplicate that arrives after the first ticket was solved |
| Release decision | the release needs every check passing (or `set_aside` / `operator_accept`, `harness/pipeline.py`); planted bugs before release (`sharpen`) and after release (`plant_bugs`) are two separate stages, below |

**Sharpen and planted bugs are two stages.** `sharpen` (`harness/pipeline.py`) runs **before** release: it plants bugs
in the gated app, and for every changed number no check noticed it has the examiner write new checks, which the app
must also pass (run 4: 6 of 17 caught, 6 new checks; ledger `sharpen`). `plant_bugs` runs **after** release on the
released version and only records which planted bugs the final checks catch (`checks/<product>/planted-bugs-1.2.0.json`,
ledger `planted_bugs`).

## Deployment and traffic: the change-over

| Step | Where |
|---|---|
| Switch | `harness/deploy.py` `Deployer.switch`: start the new version, wait until healthy, then set `products.live`; the old version stays up and finishes what it holds |
| A delivery during the switch | `Traffic.deliver` reads `products.live` when the request arrives: before the switch it goes to the old version, after it to the new one; the request id is stored once (`insert or ignore`), so a repeat gets the first answer; inside the app every side effect has its own key (`scaffold/runtime.py` `Ctx.act`) |
| Known limit | a delivery kept and retried later is retried by the version live at retry time, and recorded under it (CLAIMS.md) |
| Evidence | `deliveries/halden-trail-23e190811409.csv` (both versions in one run); `tests/run_fake_sim.py` "change accepted and reported live", "no delivery rejected or late" |
