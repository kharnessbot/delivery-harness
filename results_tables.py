"""Cost and time tables for RESULTS.md, computed only from ledger/*.jsonl and deliveries/*.csv.

  python3 results_tables.py            prints Markdown tables

Cost is `reference_usd` of each stage run: tokens times the list prices in config.toml [prices]. Codex runs through a
ChatGPT subscription and has no price per token, so its stage runs count 0 here (see CLAIMS.md).
"""
import csv, glob, json, os
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))


def rows(path):
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def money(x):
    return f"${x:.4f}"


out = []
for path in sorted(glob.glob(os.path.join(HERE, "ledger", "*.jsonl"))):
    product = os.path.basename(path)[:-6]
    led = rows(path)
    stages = [x for x in led if x.get("type") == "stage"]
    if not stages:
        continue
    by_run = defaultdict(list)
    for s in stages:
        by_run[s.get("run") or "?"].append(s)
    for run, ss in by_run.items():
        out.append(f"\n### {product}, Sim Hours run `{run}`\n")
        out.append("| Order | Stage | Stage runs | Model calls | Tokens in | Tokens out | Cost (list price) | Seconds | Outcomes |")
        out.append("|---|---|---|---|---|---|---|---|---|")
        agg = defaultdict(lambda: {"n": 0, "calls": 0, "tin": 0, "tout": 0, "usd": 0.0, "sec": 0.0, "out": defaultdict(int)})
        for s in ss:
            a = agg[(s.get("order"), s.get("stage"))]
            a["n"] += 1
            a["calls"] += s.get("calls") or 0
            a["tin"] += s.get("tokens_in") or 0
            a["tout"] += s.get("tokens_out") or 0
            a["usd"] += s.get("reference_usd") or 0
            a["sec"] += s.get("seconds") or 0
            a["out"][s.get("outcome")] += 1
        per_order = defaultdict(lambda: [0.0, 0.0])
        for (order, stage), a in agg.items():
            out.append(f"| {order} | {stage} | {a['n']} | {a['calls']} | {a['tin']} | {a['tout']} | {money(a['usd'])} | {a['sec']:.0f} | "
                       + ", ".join(f"{k} {v}" for k, v in a["out"].items()) + " |")
            per_order[order][0] += a["usd"]
            per_order[order][1] += a["sec"]
        out.append("")
        for order, (usd, sec) in per_order.items():
            out.append(f"- **{order}**: {money(usd)}, {sec:.0f} s of stage time.")
        total = sum(v[0] for v in per_order.values())
        rels = [x for x in led if x.get("type") == "release" and x.get("run") == run]
        out.append(f"- Run total: {money(total)}; releases in this run: "
                   + (", ".join(f"{r['version']} ({r['commit'][:7]})" for r in rels) or "none") + ".")
        calls = [x for x in led if x.get("type") == "model_call" and (x.get("stage_run") or "").split("/")[0] in {s.get("order") for s in ss}
                 and x["at"] >= min(s["at"] for s in ss)[:10]]
        if calls:
            by = defaultdict(lambda: [0, 0, 0, 0.0, 0.0, 0])
            for c in calls:
                b = by[(c.get("stage"), f"{c.get('provider')}/{c.get('model')}")]
                b[0] += 1; b[1] += c.get("tokens_in") or 0; b[2] += c.get("tokens_out") or 0
                b[3] += c.get("reference_usd") or 0; b[4] += c.get("seconds") or 0; b[5] += c.get("outcome") != "ok"
            out.append("\nEvery model call of the run, by routed stage and model (includes calls whose stage run never finished):\n")
            out.append("| Routed stage | Provider/model | Calls | Not ok | Tokens in | Tokens out | Cost (list price) | Seconds |")
            out.append("|---|---|---|---|---|---|---|---|")
            for (st, m), b in sorted(by.items(), key=lambda kv: -kv[1][3]):
                out.append(f"| {st} | {m} | {b[0]} | {b[5]} | {b[1]} | {b[2]} | {money(b[3])} | {b[4]:.0f} |")
            out.append(f"\n- All model calls: {money(sum(b[3] for b in by.values()))}.")
        dpath = os.path.join(HERE, "deliveries", f"{product}.csv")
        if os.path.exists(dpath):
            with open(dpath) as f:
                d = [r for r in csv.DictReader(f) if r["run_id"] == run]
            if d:
                ms = sorted(int(r["first_answer_ms"] or 0) for r in d)
                out.append(f"- Deliveries served: {len(d)}; model cost per delivery (all stages of the run / deliveries): "
                           f"{money(total / len(d))}; first answer median {ms[len(ms) // 2]} ms, slowest {ms[-1]} ms.")
print("\n".join(out))
