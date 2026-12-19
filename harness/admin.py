"""Operator commands, used beside a running harness.
  python3 -m harness.admin status
  python3 -m harness.admin retry <order_id> [stage]   go on from the failed stage, or again from a named one
  python3 -m harness.admin kill | unkill
"""
import os, sys
from .core import Config, Store, slug

ORDER = ["tools", "view", "discovery", "probe", "mold", "examine", "build", "gate", "practice", "release"]


def main(a):
    cfg = Config()
    store = Store(cfg)
    if a[:1] == ["status"]:
        for o in store.q("select * from orders order by created"):
            print(f"{o['order_id']}  {o['product_id']}  {o['kind']}  {o['state']}/{o['stage']}  {o['note']}")
    elif a[:1] == ["retry"] and len(a) in (2, 3):
        o = store.order(a[1])
        if not o or o["state"] != "failed":
            sys.exit("only a failed order can be retried")
        if len(a) == 3:
            for s in ORDER[ORDER.index(a[2]):]:
                f = os.path.join(cfg.data, "work", o["product_id"], slug(a[1]), s + ".json")
                if os.path.exists(f):
                    os.remove(f)
        store.order(a[1], state="retry")
        print("the running harness will pick it up")
    elif a == ["kill"]:
        open(cfg.kill_file, "w").close()
    elif a == ["unkill"]:
        os.path.exists(cfg.kill_file) and os.remove(cfg.kill_file)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
