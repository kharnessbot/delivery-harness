"""Write deliveries/<product>.csv from the harness database: one row per delivery the harness served, with its request
id, the version that served it, its status and its times. The raw event log deliveries/<product>.jsonl stays beside it.

  python3 export_deliveries.py <harness.db> <product_id> [<out_dir>=deliveries] [<run_id>]
"""
import csv, json, os, sqlite3, sys

db, product = sys.argv[1], sys.argv[2]
out = sys.argv[3] if len(sys.argv) > 3 else "deliveries"
run_id = sys.argv[4] if len(sys.argv) > 4 else ""
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
rows = con.execute("select * from deliveries where product_id=? order by started", (product,)).fetchall()
os.makedirs(out, exist_ok=True)
path = os.path.join(out, f"{product}.csv")
with open(path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["run_id", "request_id", "kind", "served_by_version", "status", "first_answer_ms", "received_utc",
                "answered_utc", "attempts", "finished_in_background", "final_status", "summary"])
    for r in rows:
        final = json.loads(r["final"]) if r["final"] else {}
        w.writerow([run_id, r["request_id"], r["kind"], r["version"], r["status"], r["ms"], r["started"], r["finished"],
                    r["attempts"], "yes" if r["settled"] and r["status"] == "deferred" else "",
                    final.get("status", "" if r["settled"] else "not finished"), (r["summary"] or "")[:200]])
counts = {}
for r in rows:
    counts[r["status"]] = counts.get(r["status"], 0) + 1
print(f"{path}: {len(rows)} deliveries {counts}, versions {sorted({r['version'] for r in rows if r['version']})}")
