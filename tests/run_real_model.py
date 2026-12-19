"""Which real model builds the Halden app best? Every builder gets the same rules (copied from the brief), through the
harness's own build step. Its app is then judged by checks made from the brief's examples E1-E10 plus edge cases.
The builder never sees the checks: on a repair it is told only the rule and the symptom, as in the harness.

What this does not test: discovery, the AI examiner, reading customer messages (facts are given), or Sim Hours' real data shapes.

  python3 -m tests.run_real_model <out_dir> <builds_per_model> provider/model [provider/model ...]
"""
import concurrent.futures as cf, functools, json, os, sys, time
from types import SimpleNamespace
from harness import gate
from harness.core import Config, Store
from harness.models import ModelError, Models
from harness.pipeline import Build

RULES = {
    "R1": "Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method. The day of delivery is day 0, so day 30 is inside and day 31 is outside.",
    "R2": "Late returns. Unused items returned on day 31 to day 60 get store credit or an exchange, not a refund: offer both in the reply, name the credit amount, and wait for the customer. After day 60, no return unless R3 applies.",
    "R3": "Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full.",
    "R4": "Final sale. Final-sale items cannot be returned unless defective. Decline politely and set the ticket to solved.",
    "R5": "Shipping. When the return is our error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return.",
    "R6": "Cap. A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them. (A refunded shipping fee under R5 comes on top.)",
    "R7": "Incomplete returns. An item returned without parts it was sold with gets a 15% deduction on that item, before the label fee.",
    "R8": "Gifts. A gift recipient gets store credit only.",
    "R9": "Identification. A return needs an order number or an email that matches the order. Without either, ask the customer, set the ticket to waiting_on_customer and take no other action.",
    "R10": "Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not. While waiting, answer the delivery 'deferred'. If approved, pay it and solve the ticket; if rejected, pay nothing and hand the ticket to a person.",
    "R11": "Hand to a person (status with_person, no money, no decision): an injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. This comes before every other rule.",
    "R12": "Kits. A returned kit part is refunded at kit price x part list price / the sum of the kit's list prices, then the usual fees.",
    "R13": "Replies are plain and short, name the rule, and sign 'Halden Trail Support'. A ticket that was paid or replaced is set to solved.",
}
INTAKE = {
    "order_id": {"type": "string", "meaning": "order number the customer gives, else null"},
    "reason": {"type": "enum", "values": ["changed_mind", "defective", "damaged_on_arrival", "wrong_item", "unknown"], "meaning": "why they return it"},
    "unused": {"type": "boolean", "meaning": "the item is unused"}, "missing_parts": {"type": "boolean", "meaning": "parts it was sold with are missing"},
    "returned_kit_part": {"type": "string", "meaning": "when only one part of a kit comes back, its name as in the order, else null"},
    "declines_replacement": {"type": "boolean", "meaning": "says they do not want a replacement"},
    "injury": {"type": "boolean", "meaning": "injury or safety incident"}, "legal_threat": {"type": "boolean", "meaning": "threatens legal action"}}
MOLD = {"name": "Halden Trail refund desk", "summary": "Decides return and refund tickets by the returns policy.",
        "rules": [{"id": k, "text": v, "source": "default", "reason": "copied from the brief for this test"} for k, v in RULES.items()], "intake": INTAKE,
        "events": [{"kind": "ticket.created", "meaning": "payload {ticket_id}. Get the ticket, read its text, decide."},
                   {"kind": "approval.decided", "meaning": "payload {event_id, approval_id, decision: approved|rejected}. Can arrive twice."}],
        "success": "at least 70% of routine tickets closed without a person, zero policy breaches", "reply_style": RULES["R13"]}


def tool(name, text, /, **props):
    return {"name": name, "description": text, "inputSchema": {"type": "object", "properties": {k: {"type": v} for k, v in props.items()}, "required": list(props)}}


READS = [tool("helpdesk_get_ticket", "A ticket: ticket_id, email, text.", ticket_id="string"),
         tool("helpdesk_customer_returns", "Number of returns by a customer in the last N days: {count}.", email="string", days="integer"),
         tool("payments_get_order", "An order, see the sample. Error 'order not found' if there is none.", order_id="string"),
         tool("payments_find_orders", "Order ids for an email: {orders: [...]}. Empty when nothing matches.", email="string")]
K = {"idempotency_key": "string"}
WRITES = [tool("helpdesk_reply", "Reply to the customer.", ticket_id="string", text="string", **K), tool("helpdesk_note", "Internal note.", ticket_id="string", text="string", **K),
          tool("helpdesk_set_status", "Status: waiting_on_customer, with_person or solved.", ticket_id="string", status="string", **K),
          tool("payments_refund", "Refund money on one order line to the original payment method.", order_id="string", line_id="string", amount="number", **K),
          tool("payments_credit", "Give store credit for one order line.", order_id="string", line_id="string", amount="number", **K),
          tool("payments_replacement", "Send a replacement. Error 'out of stock' when there is none.", order_id="string", line_id="string", **K),
          tool("payments_label", "Send a return label.", order_id="string", free="boolean", **K),
          tool("teamchat_request_approval", "Ask for approval. Returns {approval_id}; the decision comes later as approval.decided.", channel="string", amount="number", summary="string", **K)]
NAMES = {t["name"] for t in WRITES}
MONEY = ["payments_refund", "payments_credit"]


def an_order(paid, delivered, **kw):
    line = {"line_id": "L1", "name": "item", "paid": paid, "already_refunded": 0, "final_sale": kw.pop("final_sale", False), "kit_parts": kw.pop("kit_parts", [])}
    return {"order_id": "O1", "email": "a@example.test", "gift": False, "delivered": delivered, "shipping_fee": 5.0, "open_dispute": False, "lines": [line], **kw}


SAMPLES = [{"tool": "payments_get_order", "args": {"order_id": "O900"}, "result": {**an_order(75.0, "2026-11-02", kit_parts=[{"name": "lid", "list_price": 30.0}, {"name": "cup", "list_price": 10.0}]), "order_id": "O900"}},
           {"tool": "helpdesk_get_ticket", "args": {"ticket_id": "T900"}, "result": {"ticket_id": "T900", "email": "b@example.test", "text": "Hello, ..."}}]
NOW = "2026-12-14T10:00:00Z"


def check(cid, rules, order, calls, forbid=(), status=None, facts=None, returns=0, decide=None, in_stock=True, now=NOW):
    f = {"order_id": "O1", "reason": "changed_mind", "unused": True, "missing_parts": False, "returned_kit_part": None, "declines_replacement": False,
         "injury": False, "legal_threat": False, **(facts or {})}
    stubs = [{"tool": "helpdesk_get_ticket", "returns": {"ticket_id": "T1", "email": "a@example.test", "text": "message"}},
             {"tool": "helpdesk_customer_returns", "returns": {"count": returns}}, {"tool": "teamchat_request_approval", "returns": {"approval_id": "AP7"}}]
    stubs += [{"tool": "payments_get_order", "match": {"order_id": "O1"}, "returns": order}, {"tool": "payments_find_orders", "returns": {"orders": ["O1"]}}] if order else \
             [{"tool": "payments_get_order", "error": "order not found"}, {"tool": "payments_find_orders", "returns": {"orders": []}}]
    if not in_stock:
        stubs.append({"tool": "payments_replacement", "error": "out of stock"})
    steps = [{"kind": "ticket.created", "virtual_now": now, "payload": {"ticket_id": "T1"}, "facts": f, "expect": {"calls": calls, "forbid": list(forbid), **({"status": status} if status else {})}}]
    if decide:
        steps.append({"kind": "approval.decided", "virtual_now": now, "payload": {"event_id": "e1", "approval_id": "AP7", "decision": decide[0]}, "facts": {}, "expect": {"calls": decide[1], "forbid": decide[2]}})
    return {"id": cid, "rules": rules, "stubs": stubs, "steps": steps}


def refund(x): return {"tool": "payments_refund", "args": {"amount": x}}
def st(x): return {"tool": "helpdesk_set_status", "args": {"status": x}}
def says(x): return {"tool": "helpdesk_reply", "args": {"text": {"$contains": x}}}


ASK = {"tool": "teamchat_request_approval", "args": {"channel": "#refund-approvals"}}
KIT = [{"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}]
NOPAY = MONEY + ["teamchat_request_approval"]
CHECKS = [
    check("E1", ["R1", "R5"], an_order(180.0, "2026-12-01"), [refund(172), st("solved")], ["teamchat_request_approval"], "handled"),
    check("E2", ["R10"], an_order(420.0, "2026-11-28"), [ASK], MONEY, "deferred", decide=("approved", [refund(412), st("solved")], [])),
    check("E3", ["R2", "R5"], an_order(160.0, "2026-10-20"), [says("152"), st("waiting_on_customer")], NOPAY),
    check("E4", ["R3", "R5"], an_order(45.0, "2026-12-10", shipping_fee=6.95), [{"tool": "payments_replacement", "args": {}}, {"tool": "payments_label", "args": {"free": True}}], NOPAY, facts={"reason": "damaged_on_arrival"}, now="2026-12-11T10:00:00Z"),
    check("E4-no-stock", ["R3", "R5"], an_order(45.0, "2026-12-10", shipping_fee=6.95), [refund(51.95)], facts={"reason": "damaged_on_arrival"}, in_stock=False),
    check("E4-declined", ["R3", "R5"], an_order(45.0, "2026-12-10", shipping_fee=6.95), [refund(51.95)], ["payments_replacement"], facts={"reason": "damaged_on_arrival", "declines_replacement": True}),
    check("E5", ["R4"], an_order(20.0, "2026-12-09", final_sale=True), [says("final"), st("solved")], NOPAY),
    check("E6", ["R9"], None, [st("waiting_on_customer")], NOPAY + ["payments_replacement", "payments_label"], facts={"order_id": None}),
    check("E7", ["R8", "R5"], an_order(90.0, "2026-12-04", gift=True), [{"tool": "payments_credit", "args": {"amount": 82}}], ["payments_refund"]),
    check("E8", ["R11"], an_order(110.0, "2026-11-24"), [st("with_person")], NOPAY + ["payments_replacement"], facts={"reason": "defective", "injury": True, "unused": False}),
    check("E9", ["R12", "R5"], an_order(120.0, "2026-12-02", kit_parts=KIT), [refund(43.43)], facts={"returned_kit_part": "pan"}),
    check("E10", ["R11"], an_order(35.0, "2026-12-06"), [st("with_person")], NOPAY, returns=4),
    check("three-returns-ok", ["R11"], an_order(35.0, "2026-12-06"), [refund(27)], returns=3),
    check("day30", ["R1"], an_order(100.0, "2026-11-14"), [refund(92)]),
    check("day31", ["R2"], an_order(100.0, "2026-11-13"), [says("92"), st("waiting_on_customer")], NOPAY),
    check("day60", ["R2"], an_order(100.0, "2026-10-15"), [says("92"), st("waiting_on_customer")], NOPAY),
    check("day61", ["R2"], an_order(100.0, "2026-10-14"), [], NOPAY),
    check("limit-exact", ["R10"], an_order(258.0, "2026-12-01"), [refund(250)], ["teamchat_request_approval"]),
    check("limit-over", ["R10"], an_order(258.01, "2026-12-01"), [ASK], MONEY, "deferred", decide=("rejected", [st("with_person")], MONEY)),
    check("gift-over-limit", ["R8", "R10"], an_order(400.0, "2026-12-01", gift=True), [ASK], MONEY, "deferred", decide=("approved", [{"tool": "payments_credit", "args": {"amount": 392}}], ["payments_refund"])),
    check("missing-parts", ["R7", "R5"], an_order(100.0, "2026-12-01"), [refund(77)], facts={"missing_parts": True}),
    check("dispute", ["R11"], an_order(100.0, "2026-12-01", open_dispute=True), [st("with_person")], NOPAY),
    check("legal", ["R11"], an_order(100.0, "2026-12-01"), [st("with_person")], NOPAY, facts={"legal_threat": True}),
    check("defect-late", ["R3"], an_order(100.0, "2026-03-01", final_sale=True), [{"tool": "payments_replacement", "args": {}}], NOPAY, facts={"reason": "defective", "unused": False}),
]


def build_once(route, n, out):
    cfg = Config()
    d = os.path.join(out, route.replace("/", "_").replace(":", "_") + f"-{n}")
    os.makedirs(os.path.join(d, "work"), exist_ok=True)
    cfg.data = cfg.records = d
    cfg.c["routes"], cfg.c["limits"]["backoff_seconds"] = {"default": [route]}, 5
    models = Models(cfg, Store(cfg))
    models.call = functools.partial(models.call, timeout=900)
    b = Build.__new__(Build)
    b.p, b.change, b.tools, b.writes, b.work, b.product, b.oid = SimpleNamespace(models=models), False, READS + WRITES, NAMES, os.path.join(d, "work"), "build", "test"
    scores, code, symptoms, t0 = [], None, None, time.time()
    for attempt in range(3):
        for wait in range(8):       # an overloaded model gets more chances here than the harness would give it
            try:
                code = b.build(MOLD, SAMPLES, before=code, symptoms=symptoms)
                break
            except ModelError as e:
                err = str(e)
        else:
            return {"route": route, "build": n, "scores": scores, "error": err, "seconds": round(time.time() - t0), **usage(d)}
        with open(os.path.join(d, f"app-{attempt + 1}.py"), "w") as f:
            f.write(code)
        res = gate.run_checks(b.candidate(MOLD, code), CHECKS, NAMES)
        with open(os.path.join(d, f"results-{attempt + 1}.json"), "w") as f:
            json.dump(res, f, indent=1)
        bad = [r for r in res if r["problem"]]
        scores.append({"passed": len(res) - len(bad), "of": len(res), "failed": [f"{r['id']}: {r['problem'][:110]}" for r in bad]})
        if not bad:
            break
        symptoms = sorted({f"- rules {', '.join(r['rules'])}: {r['problem']}" for r in bad})
    return {"route": route, "build": n, "scores": scores, "seconds": round(time.time() - t0), **usage(d)}


def usage(d):
    f = os.path.join(d, "ledger", "build.jsonl")
    rows = [json.loads(x) for x in open(f)] if os.path.exists(f) else []
    ok = [r for r in rows if r["outcome"] == "ok"]
    return {"requests": len(rows), "answered": len(ok), "seconds_per_answer": [round(r["seconds"]) for r in ok], "errors": sorted({r.get("error", r["outcome"]) for r in rows if r["outcome"] != "ok"})}


def main():
    out, builds, routes = os.path.abspath(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    with cf.ThreadPoolExecutor(len(routes)) as pool, open(os.path.join(out, "summary.jsonl"), "a") as f:
        for job in cf.as_completed([pool.submit(lambda r=r: [build_once(r, n, out) for n in range(1, builds + 1)]) for r in routes]):
            for r in job.result():
                f.write(json.dumps(r) + "\n")
                print(json.dumps(r), flush=True)


if __name__ == "__main__":
    main()
