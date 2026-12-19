"""Rule update: fast Qwen with a list of demands, against Codex. Three tries each."""
import json,os,re,subprocess,sys,time,concurrent.futures as cf
sys.path.insert(0,'.')
from harness import prompts
from harness.core import Config
from harness.models import parse_json,Models
from tests.run_fake_sim import CHANGE
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n)); J=lambda x:json.dumps(x,ensure_ascii=False,indent=1); LAB=os.path.dirname(os.getcwd())
old=L('mold.json')
for r in old['rules']: r['source']='earlier:'+r['source']
S=prompts.MOLD_CHANGE.replace('''Answer with JSON only:
{"rules"''','''First list in "demands" every single thing the order asks for, one entry per sentence or clause, with the old value, the new value and the ids of ALL rules whose text holds the old value or depends on it. Search every rule for the old numbers, also written in cents. \\
Then send every one of those rules.
Answer with JSON only:
{"demands": [{"words": "quoted from the order", "old": "...", "new": "...", "rules": ["R1"]}],
 "rules"''')
assert 'demands' in S
user=f"THE MOLD NOW\n{J(old)}\n\nCHANGE ORDER\n{CHANGE}\n\nVIRTUAL TIME OF THE ORDER: 2026-12-14T10:00:00Z\n\nPOLICY PAGES NOW\n{J(L('policies.json'))}\n\nQUESTIONS AND ANSWERS\n[]"
out=LAB+'/work/rules'; os.makedirs(out,exist_ok=True)
def judge(x):
    new={r['id']:r for r in x['rules']}; m=[new.get(r['id'],r) for r in old['rules']]+[r for i,r in new.items() if i not in {q['id'] for q in old['rules']}]
    t={r['id']:r['text'] for r in m}; left=[i for i,v in t.items() if re.search(r'25,?000 cents',v)]
    late=re.search(r'[^.;]*(1\.10?|10 percent|10%)[^.;]*[.;][^;.]*',t['CALC'])
    return f"changed {list(new)}; $150 in R10: {'15000' in t['R10']}; old limit left in {left}; 45 days in R1: {'45' in t['R1']}; bonus: {late[0].strip()[:260] if late else 'NOT IN CALC'}"
def go(j):
    who,n=j; t=time.time()
    try:
        if who=='codex':
            w=f'{out}/box{n}'; os.makedirs(w,exist_ok=True); open(w+'/TASK.md','w').write(S+'\n\n'+user)
            r=subprocess.run([LAB+'/box.sh',w,'codex','exec','--json','--skip-git-repo-check','--ignore-user-config','--dangerously-bypass-approvals-and-sandbox','-c','web_search="disabled"','-c','model_reasoning_effort="low"','-m','gpt-6.3-astra','-'],input=S+'\n\n'+user+'\n\nEverything you need is above: answer directly, use no tools.',capture_output=True,text=True,timeout=200)
            txt=[json.loads(l)['item']['text'] for l in r.stdout.splitlines() if '"agent_message"' in l][-1]
        else:
            m=object.__new__(Models); m.c={'providers':{'nvidia':{'max_tokens':60000}}}
            txt,_,_=m._stream('nvidia','https://integrate.api.nvidia.com/v1',os.environ['NVIDIA_API_KEY'],'qwen/qwen4-35b-a3b',[{'role':'system','content':S},{'role':'user','content':user}],45,90,None,{'chat_template_kwargs':{'enable_thinking':False}})
        x=parse_json(txt); json.dump(x,open(f'{out}/{who}-{n}.json','w'),indent=1); return who,n,f'{time.time()-t:.0f}s',judge(x)
    except Exception as e: return who,n,f'{time.time()-t:.0f}s',repr(e)[:200]
with cf.ThreadPoolExecutor(6) as p:
    for f in cf.as_completed([p.submit(go,(w,n)) for n in (1,2,3) for w in ('codex','qwen')]): print(*f.result(),flush=True)
