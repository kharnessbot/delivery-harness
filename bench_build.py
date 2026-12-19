"""One builder writes the first version from the saved 24 rules; scored with the 55 independent checks; repairs get symptoms only.
usage: bench_build.py NAME codex:<model>:<effort> | nvidia/qwen/...     BEFORE=1: the holiday change instead (needs MOLD and CHECKS from a bench_change folder)"""
import glob,json,os,shutil,subprocess,sys,threading,time
ROOT=os.path.dirname(os.path.abspath(__file__)); LAB=os.path.dirname(ROOT); sys.path.insert(0,ROOT); sys.argv,A=sys.argv[:1],sys.argv[1:]
from harness.core import Config,Store
from harness.models import Models
from harness.pipeline import Build
from harness import gate,prompts
from tests.run_fake_sim import CHANGE
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n))
name,who=A[0],A[1]; CH=os.environ.get('CHANGE_FROM')
out=f'{LAB}/work/{name}'; os.makedirs(out)
cfg=open(ROOT+'/config.toml').read().replace('data = "data"',f'data = "{out}/data"').replace('records = "."',f'records = "{out}/records"').replace('"../trp2-week2-checks"',f'"{out}/checks"')
if os.environ.get('NOTHINK'): cfg+='\n[options.build.nvidia.chat_template_kwargs]\nenable_thinking = false\n'
open(out+'/config.toml','w').write(cfg); c=Config(out+'/config.toml'); st=Store(c)
class P: pass
p=P(); p.cfg,p.store,p.models=c,st,Models(c,st)
def codex(model,effort,system,user,n):
    """Codex in the closed box: it sees this folder only."""
    w=f'{out}/box'; new=not os.path.exists(w)
    if new:
        os.makedirs(w); [shutil.copy(f'{ROOT}/scaffold/{f}',w) for f in('runtime.py','mcp_client.py')]
    open(w+'/TASK.md','w').write(system+'\n\n'+user)
    ask=("Read TASK.md and do what it says, with one difference: write the finished program to the file app.py in this folder instead of answering with it. "
         "runtime.py is what the program will run in; do not change it. You may try your program out quickly, but work fast: customers are waiting. Finish with one short sentence.")
    t=time.time(); cmd=[LAB+'/box.sh',w,'codex','exec','--json','--skip-git-repo-check','--ignore-user-config','--dangerously-bypass-approvals-and-sandbox','-c','web_search="disabled"','-c',f'model_reasoning_effort="{effort}"','-m',model,'-']
    r=subprocess.run(cmd,input=ask,capture_output=True,text=True,timeout=900)
    open(f'{out}/codex-{n}.jsonl','w').write(r.stdout); open(f'{out}/codex-{n}.err','w').write(r.stderr)
    use=[json.loads(l).get('usage') for l in r.stdout.splitlines() if '"turn.completed"' in l]
    print(f'  codex turn {n}: exit {r.returncode}, {time.time()-t:.0f}s, {use}',r.stderr[-300:] if r.returncode else '',flush=True)
    return open(w+'/app.py').read()
b=Build.__new__(Build); b.p,b.cfg,b.store,b.change,b.oid,b.product,b.run_id=p,c,st,bool(CH),'o','bench','run'
b.work=out+'/data/work/bench/o'; b.shelf=out+'/checks/bench'; os.makedirs(b.work); os.makedirs(b.shelf); b.use_tools(L('tools.json')); samples=L('shapes.json')
b.body={"request_text":CHANGE}; mold=L('mold.json'); checks=L('examine.json')['checks']
if CH:
    mold=json.load(open(CH+'/mold.json')); checks=json.load(open(CH+'/examine.json'))['checks']; b.save('code',open(R+'first-nvidia-qwen-qwen4-35b-a3b.py').read())
n=[0]; real=b.ask
def ask(stage,system,user,parse=None,valid=None,only=None,cancel=None,**k):
    if not who.startswith('codex:'): return real(stage,system,user,parse=parse,valid=valid,only=only,cancel=cancel)
    _,m,e=who.split(':')
    for _ in range(3):
        n[0]+=1; code=codex(m,e,system,user,n[0])
        try: bad=valid(code)
        except SyntaxError as x: bad=str(x)
        if not bad: return code
        user+=f'\n\nYour app.py cannot be used: {bad}'
    raise SystemExit('no usable code')
b.ask=ask; T=time.time(); code=b.build(mold,samples,only=None if who.startswith('codex') else who)
for k in range(1,5):
    tb=time.time()-T; open(f'{out}/app-{k}.py','w').write(code)
    r=gate.run_checks(b.candidate(mold,code),checks,b.writes,1); bad=[x for x in r if x['problem']]
    print(f'{name} version {k}: {len(r)-len(bad)}/{len(r)} at {tb:.0f}s (after scoring {time.time()-T:.0f}s)',[(x["id"],x["problem"][:50]) for x in bad],flush=True)
    json.dump(bad,open(f'{out}/bad-{k}.json','w'),indent=1)
    if not bad or k==4: break
    code=b.build(mold,samples,before=code,symptoms=sorted({f"- rules {', '.join(x['rules'])}: {x['problem']}.{b.what_it_did(x)}" for x in bad}),only=None if who.startswith('codex') else who)
