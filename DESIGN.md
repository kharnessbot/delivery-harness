# Design

One Python process (`harness/server.py`) holds the front door, the stage loop, the deployer and the traffic channel.
State is one SQLite database (`data/harness.db`): orders, products, versions, deliveries.

## Front door

An MCP server (streamable HTTP, JSON answers) implementing Factory contract v1: `describe`, `submit_order`,
`order_status`, `deliver` (`harness/server.py`, `TOOLS`). Sim Hours reaches it through the Sim Hours relay
(`harness/relay.py`: long-polls with `SIMHOURS_RELAY_KEY`), so no public https address is needed; the same handler
also answers on `127.0.0.1:$PORT`. Calls carry the registration secret and a signed timestamp; a wrong secret or an
old signature is refused. `submit_order` with an order id it has seen returns the same order (exactly once).

## Discovery and the mold

`Pipeline.run` (`harness/pipeline.py`) first reads the world: its tools, `view` (the brief and the people) and the
policy pages. Discovery then asks the client's people questions with `ask_person` (38 of the 60 allowed for a new
product, 4 for a change; the rest is kept for gaps found while writing the rules). Every question and answer is
logged to `conversations/<product>.jsonl`. A probe reads a few real records from the practice copy to learn the data
shapes.

The mold (`make_mold`) is the product's rules. Each rule carries `source` (the request, a policy page, `Q<n>` = the
question that produced it, or `default`) and a `reason`. `check_problem` refuses a mold whose rule names a question
that was never asked. Where nobody answered, the rule is a default, marked `**DEFAULT (nobody answered this)**` in
`MOLD.md` in the product repository.

## Stages and routing

| Stage | Routed to (in order, 19 Dec evening) | Why |
|---|---|---|
| read (live) | Gemini Flash Lite (OpenRouter, then Google), Nemotron | answers in about 3 s while a delivery waits; NVIDIA with thinking took more than 14 s |
| discover, shapes | Qwen4 35B-A3B on NVIDIA (free), Gemini, Qwen4 on OpenRouter | good question writer; free since the OpenRouter credit was nearly spent |
| mold | Qwen4 on OpenRouter, then NVIDIA, then Gemini | run 5 used Gemini first: 23 s instead of 971-1316 s, but 6 rules instead of 24-29 and unsafe refunds followed, so the rule writer is Qwen again (RESULTS.md) |
| build | Codex CLI and Qwen4 on NVIDIA, at the same time | two different builders fail on different rules; the first app to pass the gate is released. Codex won every race on 19 Dec |
| examine | Nemotron 3.5 Super VL (NVIDIA, then OpenRouter) | never one of the builders, so the checks are not written by the code's author |
| second | Gemini Flash Lite | a different family again, to judge app-vs-check disputes |

Each stage falls to the next route on an error, a timeout (`first_answer_seconds`, `answer_seconds`) or a broken
answer. Every model call is counted per order against `usd_per_order` and `model_calls_per_order`. Each stage run
is written to `ledger/<product>.jsonl` with stage, harness, model, tokens, cost, time and outcome; a release lists
the stage runs that led to its commit.

## Where the checks live, and how builders are kept from them

The examiner writes checks from the mold alone, in parallel with the builders. The checks are saved on a shelf
outside the harness repository (`../trp2-week2-checks/<product>/`, `paths.checks`), never in the product repository.
After each run is over, the shelf of that run is copied into this repository under **`checks/<product>/`** (the
checks as judged at each gate attempt, `gate.jsonl`, reviews, second opinions, corrected checks, set-aside records
and planted bugs), so the checks live in this repository for grading but were never reachable by a builder during
a run. Each check lists the rules it covers in its `rules` field.

Builders see the mold, the tool list and the data shapes. Codex runs in a bubblewrap box (`harness/codex.py`):
cleared environment, own user/process namespaces, only its work folder and its login folder mounted; the harness
folder, the checks shelf and every key are outside the box. When an app fails checks, the builder is told only the
rule and what its app did (`symptoms`), never the check or the expected answer. The offline rehearsal asserts that
no builder prompt holds any check (`tests/run_fake_sim.py`, "builder prompts hold no check").

The gate (`harness/gate.py`) runs the app in check mode against a stand-in world. Money-moving checks run
`money_check_repeats = 3` times. A dispute (the app says the check is wrong) goes to the `second` model, which sees the
rule and both behaviours but not the expected answer. Missing fields in a check's stand-in records are filled from the real records the probe read, only where the shapes
match (`Build.fill_from_samples`, added 19 Dec after checks with orders without lines refused good apps twice).

When no app passes every check, `set_aside` may release the best one if what it still fails is at most
`gate_set_aside_max = 2` checks (and no more than 15% of the rules), none of them a money check, each failed in at
least 3 attempts; the checks set aside and the reason go to the ledger and `set-aside.jsonl`. An operator can also
accept a builder's last app with `operator-accept.json` (`Build.operator_accept`): the gate still runs every check on
that code and refuses if anything outside the accepted ids fails or a money check fails. Used once, in run 3
(CLAIMS.md).

Before release the app also runs on the practice copy with the
factory token. After release, `plant_bugs` changes numbers and comparisons in the released app and records which
planted bugs the checks caught (`planted-bugs-<version>.json` on the shelf, and the ledger).

## Release, deployment and the traffic channel

`release` opens an issue, commits the app, `mold.json` and `MOLD.md` with a message naming the issue, the Sim Hours
run and the order, tags the version and pushes (`harness/repo.py`). With `GITHUB_BOT_TOKEN`, the repository and
the issues are made on the harness's own GitHub account; the token reaches only the GitHub API and git, never an app
or a builder.

The deployer (`harness/deploy.py`) runs each released version as its own process on a free localhost port, with a
clean environment holding only the app token, the world address and its own state file. A version is healthy when
it answers and reaches the world. The `products.live` column says which version serves.

`deliver` (`Traffic.deliver`) stores each request id once (`insert or ignore`); a repeat of the same id gets the
first answer. It passes the request to the live version and answers within `deliver_seconds = 20` (`deferred` if the
app needs longer; the work goes on and the final result is stored). It was 45 until run 4, whose score showed 187 of
306 deliveries answered in time: relay delays used up the rest of Sim Hours' 60 s. Inside the app, `run_once` keys every event and every side effect, so the same
event under a new id, a retry or a later version does nothing twice. Every delivery is stored with the version that
served it, its status and times (`deliveries/`).

## How a change goes live

A change order runs the same stages, shorter: a few questions, the mold patched (old rules kept), checks for the
changed rules, the builders race again, the gate, a release. `switch` starts the new version and waits until it is
healthy, then moves `products.live`. Deliveries keep flowing the whole time: requests that arrive before the switch go
to the old version, later ones to the new one, and the old process keeps finishing what it holds. Then the harness
calls `report_change_live`.

If the world does not answer the app's token when a version starts, the harness starts it anyway after
`world_wait_seconds` and retries kept deliveries every `retry_kept_seconds` (added after the 18 Dec outage; see
RESULTS.md and CLAIMS.md).

Kept deliveries are retried at most `retry_kept_at_once = 10` at a time, so an overloaded world is not flooded, and
never after the run's token has ended (`expires_at` passed, HTTP 401, `run_ended`): Sim Hours asked harnesses to stop
calling for finished runs. The app's world client waits 45 s per call and retries with growing waits and jitter; the
relay waits 1, 2, 4 ... 30 s between errors and respects Retry-After. A chat post to a channel the client does not
have goes to the last channel that worked instead of failing the ticket (`scaffold/runtime.py`, `Ctx.act`).

An operator can stop all side effects with `python3 -m harness.admin kill` (the apps refuse every action; requests
are still answered `deferred` in time) or hold one product with `data/hold-<product>` (requests answered `deferred`,
the app not called, kept requests retried when the hold is lifted). Both were used in run 5 (CLAIMS.md).

