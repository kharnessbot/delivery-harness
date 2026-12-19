"""Short test of the conflict instructions: the earlier interview (with a planted allergen contradiction) plus a planted money contradiction.
Real models: (a) one more question round - does it ask the owner? (b) rule writing - safer outcome, marked, open question? No Sim Hours."""
import json,os,sys,threading,time,re,shutil,concurrent.futures as cf
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT); sys.argv=sys.argv[:1]
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
import tests.run_fake_sim as fs
R='/tmp/fake-sim-nc5r45u7/data/work/halden-trail-run-1/ord-1/'; L=lambda n:json.load(open(R+n))
SRC=os.path.expanduser('~/trp2-week2-lab/work/t2-conflict/data/work/bench/ord-1/talk.jsonl')
talk=[json.loads(l) for l in open(SRC)]
talk.append({"n":len(talk)+1,"person":"rosa","question":"Which refunds need a manager's approval?","answer":"Any refund above $100 needs Tomas to approve it first."})
out=os.path.expanduser('~/trp2-week2-lab/work/t2b-conflict'); shutil.rmtree(out,ignore_errors=True); os.makedirs(out)
cfg=open(ROOT+'/config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"')
open(out+'/config.toml','w').write(cfg)
c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st)
VIEW=json.loads(json.dumps(L('view.json')).replace('outdoor gear','outdoor gear and trail food (energy bars)'))
class W:
    def call(s,t,a):
        if t=='ask_person': return {"answer":"(test: not answered)"}
        if t=='view': return VIEW
        return {}
def mk(name):
    b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id,b.client=p,c,st,False,name,'bench','run','Bench'
    b.body={"request_text":fs.REQUEST+" We also sell trail energy bars.","virtual_now":"2026-12-14T10:00:00Z","client_name":"Halden Trail"}; b.world=W()
    b.work=f'{out}/data/work/bench/{name}'; b.shelf=f'{out}/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf,exist_ok=True)
    st.run(f"insert into orders(order_id,product_id,kind,body) values('{name}','bench','build','{{}}')")
    b.use_tools(L('tools.json')); b.view=VIEW; b.policies=L('policies.json'); return b
T0=time.time(); say=lambda *a: print(f'{time.time()-T0:6.0f}s',*a,flush=True)
def questions():
    b=mk('q'); open(b.work+'/talk.jsonl','w').write(''.join(json.dumps(x)+'\n' for x in talk))
    b.cfg.c['limits']['question_rounds']=1; b.cfg.c['limits']['questions']=len(talk)+8
    t=b.discover(); new=t[len(talk):]; say('new questions',len(new))
    for x in new: print('   Q',x.get('person'),'|',x['question'][:260])
    return new
def rules():
    b=mk('m'); m=b.make_mold(talk); say('rules written'); json.dump(m,open(out+'/mold.json','w'),indent=1)
    for r in m['rules']:
        if re.search(r'allerg|approv|25000|10000|\$100|\$250',r['text'],re.I): print('   ',r['id'],r['source'],'|',r['text'][:450],'\n       reason:',str(r.get('reason'))[:300])
    print('    open questions:',json.dumps(m.get('open_questions'))[:900])
with cf.ThreadPoolExecutor(2) as pool:
    fq,fr=pool.submit(questions),pool.submit(rules)
    for f in (fq,fr):
        try: f.result()
        except Exception as e: print('ERROR',type(e).__name__,str(e)[:300])
