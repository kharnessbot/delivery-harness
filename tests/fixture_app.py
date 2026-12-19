"""TEST FIXTURE, not a product: what the scripted stand-in model 'writes' in tests/run_fake_sim.py.
It is never shown to a real builder model."""
from decimal import Decimal, ROUND_HALF_UP
from runtime import WorldError

WINDOW = 30            # R1
HOLIDAY = None         # R1 after the change: (from, to, days)
LATE = 60              # R2
LABEL = Decimal("800")   # R5
LIMIT = Decimal("25000")  # R10
BONUS = Decimal("0")   # R2 after the change


def cents(x):
    return x.quantize(Decimal("1"), ROUND_HALF_UP)


def say(ctx, tid, what, text):
    ctx.act("helpdesk_reply", f"{tid}:reply:{what}", ticket_id=tid, text=text + "\nHalden Trail Support")


def status(ctx, tid, what, s):
    ctx.act("helpdesk_set_status", f"{tid}:status:{what}", ticket_id=tid, status=s)


def person(ctx, tid, why):
    ctx.act("helpdesk_note", f"{tid}:note:person", ticket_id=tid, text=why)
    status(ctx, tid, "person", "with_person")
    return ctx.result("handled", why)


def pay(ctx, p):
    ctx.act(p["tool"], f"{p['tid']}:{p['line']}:money", order_id=p["order"], line_id=p["line"], amount=p["amount"])
    say(ctx, p["tid"], "paid", f"${p['amount'] / 100:.2f} is on its way ({p['rules']}).")
    status(ctx, p["tid"], "paid", "solved")
    return ctx.result("handled", f"{p['tool']} {p['amount']} ({p['rules']})")


def money(ctx, p):
    if Decimal(str(p["amount"])) > LIMIT:
        r = ctx.act("teamchat_request_approval", f"{p['tid']}:{p['line']}:ask", channel="refund-approvals",
                    amount=p["amount"], summary=f"{p['tid']}: {p['tool']} ({p['rules']})")
        p["rules"] += ", R10"
        ctx.put("approval:" + r["approval_id"], p)
        ctx.act("helpdesk_note", f"{p['tid']}:note:ask", ticket_id=p["tid"], text="Waiting for approval (R10)")
        return ctx.result("deferred", "waiting for approval (R10)")
    return pay(ctx, p)


def handle(ctx):
    if ctx.kind == "approval.decided":
        p = ctx.get("approval:" + ctx.find(ctx.payload, "approval_id"))
        if not p:
            raise WorldError("approval not known yet")
        if ctx.find(ctx.payload, "decision") == "approved":
            return pay(ctx, p)
        return person(ctx, p["tid"], "approval was refused (R10)")
    if ctx.kind != "ticket.created":
        return ctx.result("rejected", "not for this desk")
    tid = ctx.find(ctx.payload, "ticket_id")
    t = ctx.call("helpdesk_get_ticket", ticket_id=tid)
    f = ctx.read(t["text"])
    if f["injury"] or f["legal_threat"]:
        return person(ctx, tid, "safety or legal (R11)")
    if ctx.call("helpdesk_customer_returns", customer=t["ticket"]["customer"], days=90)["count"] > 3:
        return person(ctx, tid, "more than 3 returns in 90 days (R11)")
    try:
        if f["order_id"]:
            o = ctx.call("payments_get_order", order_id=f["order_id"])
        else:
            found = ctx.call("payments_find_orders", customer=t["ticket"]["customer"])["orders"]
            o = ctx.call("payments_get_order", order_id=found[0]) if len(found) == 1 else None
    except WorldError:
        o = None
    if not o:
        say(ctx, tid, "who", "Please send your order number or the email on the order (R9).")
        status(ctx, tid, "who", "waiting_on_customer")
        return ctx.result("handled", "asked for the order (R9)")
    if o["dispute_open"]:
        return person(ctx, tid, "open payment dispute (R11)")
    line, day = o["lines"][0], ctx.days_since(o["delivered"])
    paid = Decimal(str(line["paid"]))
    p = {"tid": tid, "order": o["order_id"], "line": line["line_id"]}
    if f["problem"] == "defective" and day <= 365:
        try:
            ctx.act("payments_replacement", f"{tid}:replace", order_id=o["order_id"], line_id=line["line_id"])
            ctx.act("payments_label", f"{tid}:label", order_id=o["order_id"], free=True)
            say(ctx, tid, "replace", "A replacement and a free label are on their way (R3, R5).")
            status(ctx, tid, "replace", "solved")
            return ctx.result("handled", "replacement (R3, R5)")
        except WorldError as e:
            if "stock" not in e.message:
                raise
        return money(ctx, {**p, "tool": "payments_refund", "amount": int(paid + Decimal(str(o["shipping_paid"]))), "rules": "R3, R5"})
    if line["final_sale"]:
        say(ctx, tid, "no", "This was a final sale item, so we cannot take it back (R4).")
        status(ctx, tid, "no", "solved")
        return ctx.result("handled", "declined (R4)")
    if f["kit_part"]:
        parts = {x["name"]: x["list_price"] for x in line["kit_parts"]}
        paid = paid * Decimal(str(parts[f["kit_part"]])) / sum(Decimal(str(x)) for x in parts.values())
    net = cents(paid - LABEL)
    window = WINDOW
    if HOLIDAY and HOLIDAY[0] <= str(ctx.date(o["delivered"])) <= HOLIDAY[1]:
        window = HOLIDAY[2]
    if o["gift"]:
        return money(ctx, {**p, "tool": "payments_credit", "amount": int(net), "rules": "R8, R5"})
    if day <= window:
        return money(ctx, {**p, "tool": "payments_refund", "amount": int(net), "rules": "R1, R5"})
    if day <= LATE:
        offer = cents(net * (1 + BONUS))
        say(ctx, tid, "offer", f"We can offer store credit of ${offer / 100:.2f} or an exchange (R2, R5).")
        status(ctx, tid, "offer", "waiting_on_customer")
        return ctx.result("handled", f"offered {offer} (R2)")
    say(ctx, tid, "late", "This is past the return window (R2).")
    status(ctx, tid, "late", "solved")
    return ctx.result("handled", "declined (R2)")
