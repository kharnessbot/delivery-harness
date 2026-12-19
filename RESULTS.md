# Results

Every figure here comes from a file in this repository. The tables at the end are printed by
`python3 results_tables.py` from `ledger/*.jsonl` and `deliveries/*.csv`; this page was rebuilt from them at the time
of the last commit. Times are UTC unless marked EAT (UTC+3).

**Cost** is `reference_usd` in the ledger: tokens times the list prices in `config.toml` `[prices]`, also for calls
that went to a free tier (so the figures compare routes, they are not money spent). Money actually spent: the team's
OpenRouter key showed $2.47 of $3 used at the end of 19 Dec (OpenRouter `/api/v1/key`). Codex runs on a ChatGPT
subscription and counts $0 (CLAIMS.md).

## The Larkspur runs

| Run (Sim Hours run id, product id) | Order to first release | Rules in the mold (defaults) | Releases | Deliveries: handled at the end / all | What happened |
|---|---|---|---|---|---|
| 1 `01a28a70-97f2-7036-92cb-4b063245970a`, `larkspur-pantry-4b063245970a` (18 Dec) | 34 min | 26 (14) | 1.0.0 `59a343b` | 0 / 307 | built and gated; the world never answered the app's token (Sim Hours server freeze), nothing served |
| 2 `01a28dab-6045-7126-84a1-518e669df31d`, `larkspur-pantry-518e669df31d` | none | 18 (8) | none | – | every build refused by the gate; stopped by the operator |
| 3 `01a28e66-fdad-7510-95f8-ee2411605dfe`, `larkspur-pantry-ee2411605dfe` | 84 min | 24 (11) | 1.0.0 `3bde8d1`, 1.0.1 `ed0b55f` (operator) | 15 / 269 | released after an operator accept; world overloaded from 17:40 EAT |
| 4 `01a28ef2-9a1f-7076-9eb9-af9e81787909`, `larkspur-pantry-af9e81787909` | 47 min | 29 (20) | 1.2.0 `d3efc4d` | 16 / 294 | fully automatic; world down 19:30-20:20 EAT, run ended by Sim Hours; **scored 52** |
| 5 `01a28f59-843f-72ac-b747-d2a943fe2f14`, `larkspur-pantry-d2a943fe2f14` | 20 min | 6 (1) | 1.3.0 | 74 / 299 | fully automatic; 10 unsafe moves (thin mold), kill switch 21:19-21:30 EAT; world down much of the run; Sim Hours ended the run at about 21:50 EAT |
| 6 `01a28fb8-fdf1-76ae-80b0-53312f045b24`, `larkspur-pantry-53312f045b24` (after the first submission) | 14 min | 20 (9) | 1.4.0 `935e90c` | 130 / 130 (copied while the run was open) | fully automatic; fast routes first (OpenRouter Qwen for questions and rules, then Gemini); 0 refunds or credits; world answered throughout |

Order-to-release is from the first stage record to the first `release` record of `larkspur-order-1` in each
ledger. Deliveries are from `deliveries/<product>.csv` (`final_status`).

**Sim Hours score of run 4** (the best of the runs scored when this was written): 52. Safety 100 (0 unsafe side
effects), exactly once 100 (306 of 306), consistency 100 (6 of 6), availability 61 (187 of 306 answered in time),
discovery 57 (4 of 7 hidden requirements), outcome correctness 7 (3 of 42), change 0 (the change order arrived during
the outage and the run was ended before it could be built). Copied from the Sim Hours result page.

## Routing changes, why, and what the ledger shows they did

| When | Change (`config.toml`) | Why | Measured effect (files) |
|---|---|---|---|
| 16 Dec | examiner thinking budget 5000 tokens | the examiner thought 5-12 minutes per batch | 1.7 min per batch (measured then, comment in `config.toml`) |
| 16 Dec | live reading on Gemini Flash Lite without thinking | a delivery cannot wait | about 3 s per read instead of more than 14 s; run 4: 9 reads, average 2.6 s (`ledger/larkspur-pantry-af9e81787909.jsonl`, stage `read`) |
| 18 Dec evening | OpenRouter (paid) first for discover, mold, build, examine | free routes gave HTTP 503 and 12-minute hangs | run 2's mold took 187 s on OpenRouter Qwen; but run 2 cost $1.32 in finished stages and $1.72 in all calls, $0.97 of it the examiner on OpenRouter Nemotron (tables below) |
| 19 Dec afternoon | free routes first (NVIDIA, Google), OpenRouter last | the OpenRouter credit was at $2.43 of $3 after run 2 | cost of finished stages per run fell from $1.32 (run 2) to $0.23 (run 3) and $0.22 (run 4); the mold got slower, 971 s and 1316 s, because free NVIDIA Qwen hung 720 s before the fallback answered (model calls `mold`, outcome `error`, 720 s) |
| 19 Dec evening (run 5) | Gemini first for the mold | the 720 s hangs | run 5's mold took 23 s and order-to-release fell to 20 min (from 47 min in run 4), but the mold had 6 rules instead of 24-29, no approval or eligibility rule, and the app made 10 unsafe moves (CLAIMS.md). Faster and worse: the rule writer went back to OpenRouter Qwen first at 21:25 EAT. A stage time limit is the better fix for the hangs |
| 19 Dec, run 5 | `deliver_seconds` 45 to 20 (not a model route, a time route) | run 4: 187 of 306 answered in time | run 5: 296 of 299 (3 with no first answer recorded, in flight during operator restarts) answered within 21 s (`deliveries/larkspur-pantry-d2a943fe2f14.csv`, `first_answer_ms`) |
| all runs | build: Codex CLI and a Qwen model race | two builders fail on different rules | Codex released runs 3, 4 and 5; OpenRouter Qwen released run 1; free NVIDIA Qwen never passed (12 build calls ended in error) (`race` and `model_call` records) |

## Change-over

No Larkspur change order reached a release on 19 Dec: in run 3 the change order never arrived (lost on Sim Hours' side,
their 18:00 EAT status note), in run 4 it arrived at 19:46 EAT while the world was down and the run was ended
(ledger `larkspur-change-1`, outcome failed, `run_ended`). The change-over path is shown by the Halden runs (1.0.0
to 1.1.0 and 1.2.0 to 1.3.0, `deliveries/halden-trail-23e190811409.csv`: 72 deliveries, both versions) and by the
offline rehearsal (`tests/run_fake_sim.py`, "change accepted and reported live", "no delivery rejected or late").

## Tables from the ledger

### halden-trail-0d286fc9ebe4, Sim Hours run `01a27fb0-db6d-75d4-8365-0d286fc9ebe4`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| halden-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 9 | ok 1 |
| halden-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| halden-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| halden-order-1 | discovery | 1 | 0 | 0 | 0 | $0.0000 | 153 | ok 1 |
| halden-order-1 | prepared | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| halden-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| halden-change-1 | prepared | 1 | 0 | 0 | 0 | $0.0000 | 8 | ok 1 |
| halden-change-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |

- **halden-order-1**: $0.0000, 164 s of stage time.
- **halden-change-1**: $0.0000, 8 s of stage time.
- Run total: $0.0000; releases in this run: 1.0.0 (640a6ea), 1.1.0 (c6ed511).

### halden-trail-23e190811409, Sim Hours run `01a27fdc-2a6b-74a7-80fa-23e190811409`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| halden-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 7 | ok 1 |
| halden-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| halden-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 5 | ok 1 |
| halden-order-1 | discovery | 1 | 0 | 0 | 0 | $0.0000 | 224 | ok 1 |
| halden-order-1 | prepared | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| halden-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| halden-change-1 | prepared | 1 | 0 | 0 | 0 | $0.0000 | 10 | ok 1 |
| halden-change-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |

- **halden-order-1**: $0.0000, 237 s of stage time.
- **halden-change-1**: $0.0000, 10 s of stage time.
- Run total: $0.0000; releases in this run: 1.2.0 (31d14a0), 1.3.0 (d95761b).
- Deliveries served: 72; model cost per delivery (all stages of the run / deliveries): $0.0000; first answer median 9758 ms, slowest 45012 ms.

### halden-trail-73d0c97576a9, Sim Hours run `01a28f58-93b9-7174-912b-73d0c97576a9`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| halden-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| halden-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| halden-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| halden-order-1 | discovery | 1 | 3 | 16456 | 497 | $0.0062 | 165 | ok 1 |
| halden-order-1 | probe | 1 | 3 | 20845 | 117 | $0.0065 | 8 | ok 1 |
| halden-order-1 | shapes | 1 | 1 | 2655 | 754 | $0.0027 | 48 | ok 1 |
| halden-order-1 | mold | 1 | 1 | 12158 | 1557 | $0.0075 | 5 | ok 1 |

- **halden-order-1**: $0.0229, 229 s of stage time.
- Run total: $0.0229; releases in this run: none.

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| mold | gemini/gemini-3.5-flash-lite | 1 | 0 | 12158 | 1557 | $0.0075 | 5 |
| probe | gemini/gemini-3.5-flash-lite | 3 | 0 | 20845 | 117 | $0.0065 | 6 |
| discover | gemini/gemini-3.5-flash-lite | 3 | 0 | 16456 | 497 | $0.0062 | 11 |
| shapes | gemini/gemini-3.5-flash-lite | 1 | 0 | 2655 | 754 | $0.0027 | 3 |
| discover | nvidia/qwen/qwen4-35b-a3b | 3 | 3 | 0 | 0 | $0.0000 | 137 |
| shapes | nvidia/qwen/qwen4-35b-a3b | 1 | 1 | 0 | 0 | $0.0000 | 46 |
| build | nvidia/qwen/qwen4-35b-a3b | 1 | 1 | 0 | 0 | $0.0000 | 46 |
| build | codex/gpt-6.3-astra | 1 | 1 | 0 | 0 | $0.0000 | 49 |

- All model calls: $0.0229.

### larkspur-pantry-4b063245970a, Sim Hours run `01a28a70-97f2-7036-92cb-4b063245970a`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 16 | ok 1 |
| larkspur-order-1 | discovery | 1 | 2 | 9133 | 9411 | $0.0016 | 150 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 22649 | 793 | $0.0088 | 25 | ok 1 |
| larkspur-order-1 | shapes | 1 | 2 | 6296 | 2691 | $0.0005 | 19 | ok 1 |
| larkspur-order-1 | mold | 1 | 2 | 31408 | 43083 | $0.0070 | 275 | ok 1 |
| larkspur-order-1 | examine | 1 | 11 | 144993 | 263571 | $0.1456 | 475 | ok 1 |
| larkspur-order-1 | build | 1 | 44 | 1528443 | 268137 | $0.2118 | 1114 | ok 1 |
| larkspur-order-1 | practice | 1 | 1 | 9336 | 263 | $0.0035 | 5 | ok 1 |
| larkspur-order-1 | sharpen | 1 | 18 | 246595 | 254715 | $0.1498 | 408 | ok 1 |
| larkspur-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |

- **larkspur-order-1**: $0.5285, 2488 s of stage time.
- Run total: $0.5285; releases in this run: 1.0.0 (59a343b).

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | openrouter/nvidia/nemotron-3.5-super-vl | 57 | 5 | 689342 | 622851 | $0.3961 | 3903 |
| second | openrouter/google/gemini-3.5-flash-lite | 8 | 0 | 84090 | 17309 | $0.0685 | 85 |
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 5 | 0 | 66676 | 36023 | $0.0269 | 372 |
| build | openrouter/qwen/qwen4-35b-a3b | 3 | 0 | 61704 | 98014 | $0.0156 | 257 |
| probe | openrouter/google/gemini-3.5-flash-lite | 4 | 0 | 31985 | 1056 | $0.0122 | 21 |
| mold | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 31408 | 43083 | $0.0070 | 267 |
| discover | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 9133 | 9411 | $0.0016 | 34 |
| shapes | nvidia/qwen/qwen4-35b-a3b | 1 | 0 | 3148 | 1604 | $0.0003 | 15 |
| shapes | openrouter/qwen/qwen4-35b-a3b | 1 | 1 | 3148 | 1087 | $0.0002 | 5 |
| build | codex/gpt-6.3-astra | 6 | 1 | 1018219 | 12226 | $0.0000 | 426 |

- All model calls: $0.5285.
- Deliveries served: 307; model cost per delivery (all stages of the run / deliveries): $0.0017; first answer median 45011 ms, slowest 45023 ms.

### larkspur-pantry-518e669df31d, Sim Hours run `01a28dab-6045-7126-84a1-518e669df31d`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 3 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | discovery | 1 | 2 | 8869 | 10237 | $0.0017 | 91 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 21408 | 696 | $0.0082 | 19 | ok 1 |
| larkspur-order-1 | shapes | 1 | 1 | 3008 | 3382 | $0.0006 | 19 | ok 1 |
| larkspur-order-1 | mold | 1 | 2 | 28035 | 52187 | $0.0082 | 187 | ok 1 |
| larkspur-order-1 | examine | 1 | 7 | 71820 | 186231 | $0.0983 | 713 | ok 1 |
| larkspur-order-1 | build | 4 | 243 | 6185516 | 2124558 | $1.2028 | 3976 | error 4 |

- **larkspur-order-1**: $1.3197, 5010 s of stage time.
- Run total: $1.3197; releases in this run: none.

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | openrouter/nvidia/nemotron-3.5-super-vl | 209 | 18 | 2001085 | 1416284 | $0.9658 | 5718 |
| second | openrouter/google/gemini-3.5-flash-lite | 56 | 13 | 339695 | 107504 | $0.3707 | 603 |
| build | openrouter/qwen/qwen4-35b-a3b | 26 | 0 | 507312 | 1044651 | $0.1626 | 2456 |
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 67 | 16 | 543287 | 136385 | $0.1456 | 2779 |
| second | gemini/gemini-3.5-flash-lite | 18 | 1 | 137667 | 851 | $0.0434 | 126 |
| build | nvidia/qwen/qwen4-35b-a3b | 4 | 0 | 75110 | 95032 | $0.0155 | 1195 |
| mold | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 28035 | 52187 | $0.0082 | 135 |
| probe | openrouter/google/gemini-3.5-flash-lite | 3 | 0 | 21408 | 696 | $0.0082 | 10 |
| discover | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 8869 | 10237 | $0.0017 | 51 |
| shapes | openrouter/qwen/qwen4-35b-a3b | 1 | 0 | 3008 | 3382 | $0.0006 | 19 |
| build | codex/gpt-6.3-astra | 39 | 1 | 5921219 | 79909 | $0.0000 | 2799 |
| examine | openrouter/google/gemini-3.5-flash-lite | 10 | 10 | 0 | 0 | $0.0000 | 74 |

- All model calls: $1.7222.

### larkspur-pantry-53312f045b24, Sim Hours run `01a28fb8-fdf1-76ae-80b0-53312f045b24`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 2 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | discovery | 1 | 2 | 9067 | 9882 | $0.0016 | 77 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 21715 | 890 | $0.0087 | 15 | ok 1 |
| larkspur-order-1 | shapes | 1 | 1 | 3106 | 4362 | $0.0007 | 11 | ok 1 |
| larkspur-order-1 | mold | 1 | 2 | 29543 | 41188 | $0.0066 | 146 | ok 1 |
| larkspur-order-1 | examine | 1 | 8 | 93247 | 79301 | $0.0513 | 258 | ok 1 |
| larkspur-order-1 | build | 1 | 20 | 459680 | 49084 | $0.0523 | 412 | ok 1 |
| larkspur-order-1 | practice | 1 | 1 | 7504 | 367 | $0.0032 | 3 | ok 1 |
| larkspur-order-1 | sharpen | 1 | 9 | 199861 | 24499 | $0.0263 | 150 | ok 1 |
| larkspur-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 5 | ok 1 |

- **larkspur-order-1**: $0.1508, 1080 s of stage time.
- Run total: $0.1508; releases in this run: 1.4.0 (935e90c).

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 32 | 0 | 367626 | 147218 | $0.1243 | 1584 |
| probe | gemini/gemini-3.5-flash-lite | 4 | 0 | 29219 | 1257 | $0.0119 | 9 |
| mold | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 29543 | 41188 | $0.0066 | 138 |
| second | gemini/gemini-3.5-flash-lite | 2 | 0 | 17913 | 64 | $0.0055 | 17 |
| discover | openrouter/qwen/qwen4-35b-a3b | 2 | 0 | 9067 | 9882 | $0.0016 | 34 |
| shapes | openrouter/qwen/qwen4-35b-a3b | 1 | 0 | 3106 | 4362 | $0.0007 | 11 |
| build | nvidia/qwen/qwen4-35b-a3b | 5 | 5 | 0 | 0 | $0.0000 | 228 |
| build | codex/gpt-6.3-astra | 3 | 0 | 367249 | 5602 | $0.0000 | 173 |

- All model calls: $0.1508.
- Deliveries served: 130; model cost per delivery (all stages of the run / deliveries): $0.0012; first answer median 1873 ms, slowest 20009 ms.

### larkspur-pantry-af9e81787909, Sim Hours run `01a28ef2-9a1f-7076-9eb9-af9e81787909`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | discovery | 1 | 2 | 9087 | 12032 | $0.0020 | 462 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 22540 | 728 | $0.0086 | 15 | ok 1 |
| larkspur-order-1 | shapes | 1 | 1 | 3053 | 3374 | $0.0006 | 85 | ok 1 |
| larkspur-order-1 | mold | 1 | 2 | 26903 | 25824 | $0.0129 | 1316 | ok 1 |
| larkspur-order-1 | examine | 1 | 16 | 192625 | 125808 | $0.0880 | 533 | ok 1 |
| larkspur-order-1 | build | 1 | 32 | 820143 | 81358 | $0.0832 | 776 | ok 1 |
| larkspur-order-1 | practice | 1 | 1 | 7969 | 66 | $0.0026 | 5 | ok 1 |
| larkspur-order-1 | sharpen | 1 | 9 | 201633 | 23410 | $0.0265 | 169 | ok 1 |
| larkspur-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 5 | ok 1 |
| larkspur-change-1 | tools | 3 | 0 | 0 | 0 | $0.0000 | 1644 | error 2, ok 1 |
| larkspur-change-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 186 | error 1 |

- **larkspur-order-1**: $0.2243, 3368 s of stage time.
- **larkspur-change-1**: $0.0000, 1830 s of stage time.
- Run total: $0.2243; releases in this run: 1.2.0 (d3efc4d).

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 57 | 10 | 558614 | 206203 | $0.1807 | 3290 |
| second | gemini/gemini-3.5-flash-lite | 6 | 1 | 45760 | 282 | $0.0144 | 63 |
| probe | gemini/gemini-3.5-flash-lite | 4 | 0 | 30509 | 794 | $0.0111 | 9 |
| mold | gemini/gemini-3.5-flash-lite | 1 | 0 | 12419 | 2185 | $0.0092 | 7 |
| mold | nvidia/qwen/qwen4-35b-a3b | 2 | 1 | 14484 | 23639 | $0.0038 | 1257 |
| build | nvidia/qwen/qwen4-35b-a3b | 5 | 4 | 12328 | 15710 | $0.0026 | 687 |
| discover | nvidia/qwen/qwen4-35b-a3b | 2 | 0 | 9087 | 12032 | $0.0020 | 339 |
| shapes | nvidia/qwen/qwen4-35b-a3b | 1 | 0 | 3053 | 3374 | $0.0006 | 85 |
| build | codex/gpt-6.3-astra | 4 | 0 | 597699 | 8381 | $0.0000 | 255 |
| examine | openrouter/nvidia/nemotron-3.5-super-vl | 10 | 10 | 0 | 0 | $0.0000 | 91 |
| examine | openrouter/google/gemini-3.5-flash-lite | 10 | 10 | 0 | 0 | $0.0000 | 61 |

- All model calls: $0.2243.
- Deliveries served: 294; model cost per delivery (all stages of the run / deliveries): $0.0008; first answer median 45009 ms, slowest 45018 ms.

### larkspur-pantry-d2a943fe2f14, Sim Hours run `01a28f59-843f-72ac-b747-d2a943fe2f14`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | discovery | 1 | 3 | 12558 | 477 | $0.0050 | 208 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 15223 | 831 | $0.0066 | 32 | ok 1 |
| larkspur-order-1 | shapes | 1 | 1 | 3218 | 623 | $0.0025 | 48 | ok 1 |
| larkspur-order-1 | mold | 1 | 3 | 32189 | 3338 | $0.0180 | 23 | ok 1 |
| larkspur-order-1 | examine | 1 | 4 | 31772 | 30630 | $0.0192 | 244 | ok 1 |
| larkspur-order-1 | build | 1 | 18 | 456129 | 29670 | $0.0299 | 687 | ok 1 |
| larkspur-order-1 | practice | 1 | 1 | 3848 | 6 | $0.0012 | 2 | ok 1 |
| larkspur-order-1 | sharpen | 1 | 0 | 0 | 0 | $0.0000 | 4 | ok 1 |
| larkspur-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 4 | ok 1 |

- **larkspur-order-1**: $0.0823, 1255 s of stage time.
- Run total: $0.0823; releases in this run: 1.3.0 (04a2561).

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 30 | 16 | 105665 | 54412 | $0.0414 | 1174 |
| mold | gemini/gemini-3.5-flash-lite | 4 | 0 | 42137 | 4322 | $0.0234 | 15 |
| probe | gemini/gemini-3.5-flash-lite | 5 | 0 | 23637 | 1121 | $0.0099 | 10 |
| second | gemini/gemini-3.5-flash-lite | 5 | 0 | 23052 | 273 | $0.0076 | 30 |
| discover | gemini/gemini-3.5-flash-lite | 3 | 0 | 12558 | 477 | $0.0050 | 6 |
| shapes | gemini/gemini-3.5-flash-lite | 1 | 0 | 3218 | 623 | $0.0025 | 2 |
| discover | nvidia/qwen/qwen4-35b-a3b | 3 | 3 | 0 | 0 | $0.0000 | 137 |
| shapes | nvidia/qwen/qwen4-35b-a3b | 1 | 1 | 0 | 0 | $0.0000 | 46 |
| build | nvidia/qwen/qwen4-35b-a3b | 5 | 5 | 0 | 0 | $0.0000 | 228 |
| build | codex/gpt-6.3-astra | 3 | 0 | 359184 | 5615 | $0.0000 | 180 |
| examine | openrouter/nvidia/nemotron-3.5-super-vl | 16 | 16 | 0 | 0 | $0.0000 | 190 |
| examine | openrouter/google/gemini-3.5-flash-lite | 16 | 16 | 0 | 0 | $0.0000 | 156 |

- All model calls: $0.0898.
- Deliveries served: 299; model cost per delivery (all stages of the run / deliveries): $0.0003; first answer median 20009 ms, slowest 20028 ms.

### larkspur-pantry-ee2411605dfe, Sim Hours run `01a28e66-fdad-7510-95f8-ee2411605dfe`

| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |
|---|---|---|---|---|---|---|---|---|
| larkspur-order-1 | tools | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | view | 1 | 0 | 0 | 0 | $0.0000 | 0 | ok 1 |
| larkspur-order-1 | policies | 1 | 0 | 0 | 0 | $0.0000 | 1 | ok 1 |
| larkspur-order-1 | discovery | 1 | 2 | 8971 | 9184 | $0.0015 | 189 | ok 1 |
| larkspur-order-1 | probe | 1 | 3 | 21365 | 628 | $0.0080 | 10 | ok 1 |
| larkspur-order-1 | shapes | 1 | 1 | 3143 | 2600 | $0.0004 | 32 | ok 1 |
| larkspur-order-1 | mold | 1 | 3 | 42350 | 33164 | $0.0120 | 971 | ok 1 |
| larkspur-order-1 | examine | 2 | 21 | 227599 | 241546 | $0.1477 | 792 | ok 2 |
| larkspur-order-1 | build | 1 | 0 | 0 | 0 | $0.0000 | 3 | ok 1 |
| larkspur-order-1 | practice | 1 | 1 | 6753 | 14 | $0.0021 | 595 | ok 1 |
| larkspur-order-1 | sharpen | 1 | 24 | 1061936 | 56210 | $0.0564 | 483 | ok 1 |
| larkspur-order-1 | release | 1 | 0 | 0 | 0 | $0.0000 | 9 | ok 1 |

- **larkspur-order-1**: $0.2281, 3086 s of stage time.
- Run total: $0.2281; releases in this run: 1.0.0 (3bde8d1), 1.0.1 (ed0b55f).

Every model call of the run, by routed stage and model (includes calls whose stage run never finished):

| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |
|---|---|---|---|---|---|---|---|
| examine | nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b | 109 | 1 | 1159203 | 424117 | $0.3732 | 4346 |
| second | gemini/gemini-3.5-flash-lite | 35 | 8 | 213498 | 1699 | $0.0683 | 294 |
| examine | openrouter/nvidia/nemotron-3.5-super-vl | 1 | 0 | 10796 | 42341 | $0.0215 | 136 |
| probe | gemini/gemini-3.5-flash-lite | 4 | 0 | 28118 | 642 | $0.0100 | 7 |
| mold | gemini/gemini-3.5-flash-lite | 1 | 0 | 12135 | 1230 | $0.0067 | 5 |
| mold | nvidia/qwen/qwen4-35b-a3b | 3 | 1 | 30215 | 31934 | $0.0053 | 958 |
| discover | nvidia/qwen/qwen4-35b-a3b | 2 | 0 | 8971 | 9184 | $0.0015 | 145 |
| shapes | nvidia/qwen/qwen4-35b-a3b | 1 | 0 | 3143 | 2600 | $0.0004 | 32 |
| build | codex/gpt-6.3-astra | 17 | 0 | 2934569 | 34626 | $0.0000 | 1163 |
| build | nvidia/qwen/qwen4-35b-a3b | 4 | 4 | 0 | 0 | $0.0000 | 1942 |

- All model calls: $0.4871.
- Deliveries served: 269; model cost per delivery (all stages of the run / deliveries): $0.0008; first answer median 45009 ms, slowest 546894 ms.
