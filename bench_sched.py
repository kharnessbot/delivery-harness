"""Isolated test: a scheduled job (schedule.packing_report). Real models write the rules and checks, Codex builds, the gate judges. No Sim Hours."""
import json,os,sys,threading,time,re,shutil,concurrent.futures as cf
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT); sys.argv=sys.argv[:1]
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
import tests.run_fake_sim as fs
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n))
out=os.path.expanduser('~/trp2-week2-lab/work/t-sched'); shutil.rmtree(out,ignore_errors=True); os.makedirs(out)
cfg=open(ROOT+'/config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"')
open(out+'/config.toml','w').write(cfg)
c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st)
tools=L('tools.json')+[
 {"name":"kitchen_week_boxes","description":"Boxes to pack for one ISO week: {week, boxes: [{order_id, delivery_day, allergen_free}]}","inputSchema":{"type":"object","properties":{"week":{"type":"string"}},"required":["week"]}},
 {"name":"teamchat_post","description":"Post a message to a team chat channel.","inputSchema":{"type":"object","properties":{"channel":{"type":"string"},"text":{"type":"string"},"idempotency_key":{"type":"string"}},"required":["channel","text","idempotency_key"]}}]
samples=L('shapes.json')+[{"tool":"kitchen_week_boxes","args":{"week":"2026-W51"},"assumed":True,"result":{"week":"2026-W51","boxes":[{"order_id":"o1","delivery_day":"Tuesday","allergen_free":True},{"order_id":"o2","delivery_day":"Tuesday","allergen_free":False},{"order_id":"o3","delivery_day":"Thursday","allergen_free":False}]}},
 {"tool":"teamchat_post","args":{"channel":"kitchen","text":"..."},"assumed":True,"result":{"ok":True,"message_id":"m1"}}]
talk=[json.loads(l) for l in open(R+'talk.jsonl')]
talk.append({"n":len(talk)+1,"person":"sam","question":"Is there any scheduled work, such as a weekly report?","answer":"Yes: the packing_report job runs every Monday 09:00 Irish time. Read kitchen_week_boxes for that week and post one message to the kitchen channel with teamchat_post: the number of boxes per delivery day and how many are allergen-free, e.g. 'Week 2026-W51: Tuesday 2 (1 allergen-free), Thursday 1 (0 allergen-free)'. Post it once per week, never twice, even if the job is sent again. If the week has no boxes, post 'Week <week>: no boxes'."})
b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id,b.client=p,c,st,False,'ord-1','bench','run','Bench'
b.body={"request_text":fs.REQUEST+" There is also a weekly packing report for the kitchen.","virtual_now":"2026-12-14T10:00:00Z","client_name":"Halden Trail"}
class W:
    def call(s,t,a):
        if t=='ask_person': return {'answer':'(not answered in this test)'}
        if t=='view': return L('view.json')
        return {}
b.world=W()
b.work=f'{out}/data/work/bench/ord-1'; b.shelf=f'{out}/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf)
b.review_lock,b.corrected,b.heard,b.taken_back=threading.Lock(),{},set(),{}
st.run("insert into orders(order_id,product_id,kind,body) values('ord-1','bench','build','{}')")
b.use_tools(tools); b.view=L('view.json'); b.policies=L('policies.json')
T0=time.time(); say=lambda *a: print(f'{time.time()-T0:6.0f}s',*a,flush=True)
mold=b.make_mold(talk); json.dump(mold,open(out+'/mold.json','w'),indent=1); say('rules; events:',[e.get('kind') for e in mold.get('events',[])])
for r in mold['rules']:
    if re.search(r'packing|schedule|kitchen',r['text'],re.I): print('   ',r['id'],'|',r['text'][:400])
exam_rules=[r['id'] for r in mold['rules'] if re.search(r'packing|schedule|kitchen',r['text'],re.I)]
full=b.examine
def ex():
    e=full(mold,samples); return e
with cf.ThreadPoolExecutor(2) as pool:
    fe=pool.submit(ex); code=b.build(mold,samples,only='codex/gpt-6.3-astra'); say('built')
    exam=fe.result(); say('checks',len(exam['checks']),'uncovered',exam['uncovered'])
json.dump(exam,open(out+'/exam.json','w'),indent=1)
sch=[c for c in exam['checks'] if any(s.get('kind','').startswith('schedule.') for s in c['steps'])]
say('checks with a scheduled job:',[c['id'] for c in sch])
try:
    rel=b.gate(mold,samples,code,{"checks":sch or exam['checks'],"uncovered":[]},only='codex/gpt-6.3-astra'); say('GATE PASSED on',len(rel['checks']),'checks')
except Exception as e: say('GATE FAILED',str(e)[:300])
