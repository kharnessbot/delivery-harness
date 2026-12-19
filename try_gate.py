"""The failed rehearsal's own checks and Codex's first app, through the new gate."""
import glob,json,os,sys,threading,time
sys.path.insert(0,'.')
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
from harness import gate
D='/tmp/fake-sim-bfopgghe/'; W=glob.glob(D+'data/work/halden*/ord-1/')[0]; L=lambda n:json.load(open(W+n))
out=os.path.expanduser('~/trp2-week2-lab/work/'+sys.argv[1]); os.makedirs(out)
open(out+'/config.toml','w').write(open('config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"'))
c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st); p.models.local.run=None
b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id=p,c,st,False,'ord-1','bench','r'; b.body={"request_text":""}
b.review_lock,b.corrected,b.heard,b.taken_back=threading.Lock(),{},set(),{}; b.work=out+'/w'; b.shelf=out+'/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf)
b.use_tools(L('tools.json')); mold=L('mold.json'); samples=L('shapes.json'); ex=L('examine.json'); good=[]
for k in ex['checks']:
    b.drop_wording(k,b.writes); why=b.check_problem(k,mold)
    if why: print('refused at once:',k['id'],why)
    else: good.append(k)
S=sorted(glob.glob(D+'data/codex/*/work/app.py')); code=open(S[0]).read(); t=time.time()
r=gate.run_checks(b.candidate(mold,code),good,b.writes,1); print('before any help',sum(not x['problem'] for x in r),'of',len(r),[x['id'] for x in r if x['problem']],flush=True)
try: rel=b.gate(mold,samples,code,{"checks":good,"uncovered":[]},only='codex/gpt-6.3-astra'); print('PASSED with',len(rel['checks']),'checks',round(time.time()-t),'s')
except Exception as e: print('FAILED',e,round(time.time()-t),'s')
for l in open(b.shelf+'/second-opinions.jsonl') if os.path.exists(b.shelf+'/second-opinions.jsonl') else []:
    x=json.loads(l); print(x['id'],x['program_is'],x['set_aside'],str(x.get('trace'))[:420])
