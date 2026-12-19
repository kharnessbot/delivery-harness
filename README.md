# Verified delivery harness

A harness that takes a client's order for an app from a conversation to a running, checked app, and then serves the
app's live traffic. It was built for TRP2 Week 2 (Sim Hours plays the client). Python standard library only; no
framework, no package install.

What it does, in order (see DESIGN.md):
front door (MCP, Factory contract v1) -> discovery (questions to the client's people) -> mold (the rules, each with its
source and reason) -> examiner writes checks while builders write code, apart -> gate (the app plays the checks in a
stand-in world) -> practice copy -> planted-bug sharpening -> release (git commit + issue on the harness's own GitHub
account) -> deploy and switch -> live traffic through the front door -> change orders the same way, with no stop.

## Start it

Needs: Linux, Python 3.11+ (tested on 3.14.4), git, bubblewrap (`bwrap`, tested 0.11.1) and the Codex CLI
(tested `codex-cli 0.178.0`) signed in with a ChatGPT account.

Keys live outside the repository and are only read from the environment:

| File (not in any repository) | Variables |
|---|---|
| `~/.config/copperline/keys.env` | `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY` |
| `~/.config/copperline/simhours.env` | `SIMHOURS_RELAY_KEY` (the Sim Hours relay; no public https address is needed) |
| `~/.config/copperline/github.env` | `GITHUB_BOT_TOKEN` (the harness's own GitHub account, scope `public_repo` only) |

```
cd <this repository>
set -a; . ~/.config/copperline/keys.env; . ~/.config/copperline/simhours.env; . ~/.config/copperline/github.env; set +a
python3 -m harness.server            # front door on 127.0.0.1:$PORT (8080) and the Sim Hours relay
```

Settings are in `config.toml` (routes, prices, limits, the GitHub account). Run data goes to `data/` (not committed);
records go to `ledger/`, `conversations/` and `deliveries/`; the examiner's checks go to `../trp2-week2-checks/`,
outside this repository and outside every builder's box during a run, and are copied to `checks/` after it. Each
product's mold is in `molds/`. RESULTS.md is rebuilt from the ledger by `results_tables.py`.

Tests (no keys, no network except where said):

```
python3 -m tests.run_fake_sim                 # a fake Sim Hours plays a whole Halden shift; scripted model (20 checks)
python3 -m tests.run_fake_sim --real          # the same with the real models of config.toml (needs the keys)
python3 tests/test_github_repo.py             # repository, issue and push path against a fake GitHub (11 checks)
python3 tests/test_world_down_start.py        # going live while the world does not answer the app's token (6 checks)
```

`bench_*.py` and `try_*.py` are the measuring scripts behind the routing choices in RESULTS.md.

## Coding harnesses and models registered

Routes are per stage in `config.toml` `[routes]`; each list is tried in order, and a stage falls to the next entry on
an error, a timeout or a broken answer. Stages `build` run all their entries at the same time and release the first
app that passes the gate.

| Stage | What it does | Routed to (in order), as used in the Larkspur runs of 19 Dec |
|---|---|---|
| read | reads one customer message during live traffic | Gemini 3.5 Flash Lite (OpenRouter, then Google free tier), Nemotron 3.5 Super VL, Nemotron 3.5 Lightning (NVIDIA, free) |
| discover, shapes, mold | questions to people, data shapes, writing the rules | Qwen4 35B-A3B (NVIDIA, free), Gemini 3.5 Flash Lite (Google, free), Qwen4 35B-A3B (OpenRouter) |
| build | writes the app | **Codex CLI** (`gpt-6.3-astra`, in a bubblewrap box) and Qwen4 35B-A3B (NVIDIA), racing |
| examine | writes the checks, never sees the code | Nemotron 3.5 Super VL (NVIDIA, then OpenRouter), Gemini 3.5 Flash Lite (OpenRouter) |
| second | judges a dispute between an app and a check, without seeing the expected answer | Gemini 3.5 Flash Lite (Google, then OpenRouter) |
| default | anything else | Gemini 3.5 Flash Lite (Google), Nemotron 3.5 Super VL (NVIDIA), Gemini 3.5 Flash Lite (OpenRouter) |

Free routes come first since the afternoon of 19 Dec (runs 3 and 4), because the team's OpenRouter credit was nearly spent ($2.43 of $3 after
run 2); the history of each routing change and what it did is in RESULTS.md.

Coding harness: **Codex CLI** (OpenAI) is the only external coding harness. The other builder is a plain model call
whose answer the harness turns into a file. Providers: OpenRouter (paid, team credit), Google Gemini API (free tier),
NVIDIA API catalog (free), Codex (ChatGPT subscription, no price per token).

## Credit for reused work, and what is ours

Reused, not written by us:
- **Codex CLI** (OpenAI, Apache-2.0): the coding agent in the `build` stage, run as a separate program.
- **bubblewrap** (containers project, LGPL-2.0+): the box Codex runs in.
- **Python standard library**, **git**.
- The **Model Context Protocol** specification and the **Factory contract v1** / relay guide published by Sim Hours:
  the front door implements them.
- Techniques: planted bugs to measure the checks follow the mutation-testing idea in Foster et al. 2025
  (*Mutation-Guided LLM-based Test Generation at Meta*); asking the same request again for consistency follows
  pass^k in τ-bench 2024.

Ours: everything under `harness/`, `scaffold/` and `tests/`, and the scripts in the root. It was written by the
trainee working with an AI coding assistant (Claude Code). No code was copied from other projects. The apps in the
product repositories were written by the harness's builders (Larkspur Pantry) or prepared in advance (Halden Trail,
as the Wednesday interim allowed; see CLAIMS.md).

## Repositories

| Repository | What |
|---|---|
| this one | the harness and its records |
| https://github.com/kharnessbot/halden-trail | Halden Trail product (Wednesday interim) |
| https://github.com/kharnessbot/larkspur-pantry | Larkspur Pantry product (Friday scenario), made by the harness during its run |

All product repositories are created and written only by the harness's own GitHub account (`kharnessbot`, commits by
`delivery-harness[bot]`).
