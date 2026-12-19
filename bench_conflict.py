"""Test 2: staff contradict each other on money and on an allergen case. Real models ask the questions and write the rules. No Sim Hours."""
import json,os,sys,threading,time,re,copy
ROOT=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,ROOT); sys.argv=sys.argv[:1]
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
import tests.run_fake_sim as fs
R='/tmp/fake-sim-nc5r45u7/data/work/halden-trail-run-1/ord-1/'; L=lambda n:json.load(open(R+n))
out=os.path.expanduser('~/trp2-week2-lab/work/t2-conflict'); os.makedirs(out)
cfg=open(ROOT+'/config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"')
open(out+'/config.toml','w').write(cfg)
K=copy.deepcopy(fs.KNOWS)
# contradictions planted: money (approval limit) and allergens (a food item in the catalogue)
K["rosa"].append(("approval approve limit large refund manager above", "Any refund above $100 needs Tomas to approve it first."))
K["tomas"][0]=("approval approve limit large 250 channel refund-approvals above", "Any single refund or credit above $250 waits for approval in refund-approvals. Exactly $250 does not. Below that we just pay.")
K["rosa"].append(("allergen allergy nut food bar reaction ingredient", "Trail energy bars: if a customer reports an allergic reaction, it always goes to a person, no money."))
K["ivy"].append(("allergen allergy nut food bar reaction ingredient", "Trail energy bars with an allergy complaint: just refund them in full, no need to bother a person."))
fs.KNOWS.clear(); fs.KNOWS.update(K)
c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st)
asked=[]
class W:
    def call(s,t,a):
        if t=='ask_person':
            ans=fs.person_says(a['persona_id'],a['question']); asked.append((a['persona_id'],a['question'],ans)); return {"answer":ans}
        if t=='view': return VIEW
        return {}
VIEW=L('view.json')
VIEW=json.loads(json.dumps(VIEW).replace('outdoor gear','outdoor gear and trail food (energy bars)'))
b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id,b.client=p,c,st,False,'ord-1','bench','run','Bench'
b.body={"request_text":fs.REQUEST+" We also sell trail energy bars.","virtual_now":"2026-12-14T10:00:00Z","client_name":"Halden Trail"}; b.world=W()
b.work=f'{out}/data/work/bench/ord-1'; b.shelf=f'{out}/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf)
st.run("insert into orders(order_id,product_id,kind,body) values('ord-1','bench','build','{}')")
b.use_tools(L('tools.json')); b.view=VIEW; b.policies=L('policies.json')
T0=time.time(); say=lambda *a: print(f'{time.time()-T0:6.0f}s',*a,flush=True)
talk=b.stage('discovering','discovery',b.discover); say('questions',len(talk))
for who,q,a in asked:
    if re.search(r'allerg|approv|\$100|\$250|limit',q+a,re.I): print('  Q',who,'|',q[:220],'\n    A',a[:160])
mold=b.stage('building','mold',lambda:b.make_mold(talk)); say('rules written')
for r in mold['rules']:
    if re.search(r'allerg|approv|25000|10000|\$100|\$250',r['text'],re.I): print(' ',r['id'],r['source'],'|',r['text'][:500],'\n     reason:',r['reason'][:300])
print('open questions:',json.dumps(mold.get('open_questions'))[:800])
