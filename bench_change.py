"""Time a rule change with the real models, from the saved first version. No Sim Hours, no release. usage: bench_change.py NAME [config replacement 'old=>new' ...]"""
import json,os,re,sys,threading,time
from types import SimpleNamespace as NS
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT); sys.argv,ARGS=sys.argv[:1],sys.argv[1:]
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
from harness import gate
from tests.run_fake_sim import CHANGE,person_says,PEOPLE,REQUEST
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n))
out=os.path.expanduser('~/trp2-week2-lab/work/'+ARGS[0]); os.makedirs(out)
cfg=open(ROOT+'/config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"')
for a in ARGS[1:]:
    x,y=a.split('=>'); assert x in cfg,x; cfg=cfg.replace(x,y)
open(out+'/config.toml','w').write(cfg)
c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st)
class W:
    def call(s,t,a):
        time.sleep(1.5)
        if t=='ask_person': return {"answer":person_says(a['persona_id'],a['question'])}
        return {}
b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id,b.client=p,c,st,True,'ord-2','bench','run','Bench'
b.body={"request_text":CHANGE,"virtual_now":"2026-12-14T10:00:00Z","client_name":"Halden Trail"}; b.world=W(); b.review_lock,b.corrected,b.heard,b.taken_back=threading.Lock(),{},set(),{}
b.work=f'{out}/data/work/bench/ord-2'; b.shelf=f'{out}/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf)
st.run("insert into orders(order_id,product_id,kind,body) values('ord-2','bench','change','{}')")
b.use_tools(L('tools.json')); b.view=L('view.json'); b.policies=L('policies.json'); samples=L('shapes.json')
b.save('mold',L('mold.json')); b.save('checks',L('examine.json')['checks']); b.save('code',open(R+'first-nvidia-qwen-qwen4-35b-a3b.py').read()); b.save('samples',samples)
T0=time.time(); say=lambda *a: print(f'{time.time()-T0:6.0f}s',*a,flush=True)
import concurrent.futures as cf
def main():
    talk=b.stage('discovering','discovery',b.discover); say('questions',len(talk))
    mold=b.stage('building','mold',lambda:b.make_mold(talk)); say('rules; changed:',[r['id'] for r in mold['rules'] if not str(r['source']).startswith('earlier')])
    if os.environ.get('ONLY')=='mold': return
    def ex():
        e=b.stage('building','examine',lambda:b.examine(mold,samples)); say('checks',len(e['checks']),'uncovered',e['uncovered']); return e
    with cf.ThreadPoolExecutor(2) as pool:
        f=pool.submit(ex)
        rel=b.stage('building','build',lambda:b.race(mold,samples,f)); say('PASSED THE GATE, builder',rel['builder'])
try: main()
except Exception as e: say('FAILED',type(e).__name__,str(e)[:400])
for l in open(out+'/records/ledger/bench.jsonl'):
    x=json.loads(l); k=x['type']
    if k=='model_call': print('  call',x['stage'],x['model'][-24:],x['outcome'],x['seconds'],x['tokens_out'],(x.get('error') or '')[:90])
    elif k in('gate','stage','unusable answer','builder out'): print('  '+k,{q:v for q,v in x.items() if q in('builder','attempt','checks','failed','corrected_checks','stage','seconds','problem','error')})
os._exit(0)
