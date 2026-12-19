import json,os,sys,time,urllib.request,concurrent.futures as cf
sys.path.insert(0,'.')
from harness import prompts
from harness.models import parse_json
from tests.run_fake_sim import CHANGE
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n)); J=lambda x:json.dumps(x,ensure_ascii=False,indent=1)
old=L('mold.json')
for r in old['rules']: r['source']='earlier:'+r['source']
user=f"THE MOLD NOW\n{J(old)}\n\nCHANGE ORDER\n{CHANGE}\n\nVIRTUAL TIME OF THE ORDER: 2026-12-14T10:00:00Z\n\nPOLICY PAGES NOW\n{J(L('policies.json'))}\n\nQUESTIONS AND ANSWERS\n[]"
P={'nvidia':("https://integrate.api.nvidia.com/v1",os.environ["NVIDIA_API_KEY"]),'gemini':("https://generativelanguage.googleapis.com/v1beta/openai",os.environ["GEMINI_API_KEY"])}
Q,N='qwen/qwen4-35b-a3b','nvidia/nemotron-3.5-super-vl-120b-a12b'
tk=lambda **k:{"max_tokens":60000,"chat_template_kwargs":k}
JOBS=[('qwen-off','nvidia',Q,tk(enable_thinking=False)),('qwen-think','nvidia',Q,{"max_tokens":60000}),('nemo-off','nvidia',N,tk(enable_thinking=False)),('nemo-2000','nvidia',N,tk(enable_thinking=True,reasoning_budget=2000)),
 ('lite','gemini','gemini-3.5-flash-lite',{}),('lite-high','gemini','gemini-3.5-flash-lite',{"reasoning_effort":"high"})]
os.makedirs('../work/mold',exist_ok=True)
def go(j):
    name,prov,model,extra=j; b,k=P[prov]; t=time.time(); txt='';first=None;u={}
    try:
        body={"model":model,"messages":[{"role":"system","content":prompts.MOLD_CHANGE},{"role":"user","content":user}],"temperature":0,"stream":True,"stream_options":{"include_usage":True},**extra}
        with urllib.request.urlopen(urllib.request.Request(b+"/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json","Authorization":"Bearer "+k}),timeout=60) as r:
            for l in r:
                l=l.decode().strip()
                if time.time()-t>200: raise TimeoutError('200s')
                if l.startswith('data:') and 'DONE' not in l:
                    o=json.loads(l[5:]);u=o.get('usage') or u
                    for c in o.get('choices') or []: first=first or time.time()-t; txt+=(c.get('delta') or {}).get('content') or ''
        x=parse_json(txt); json.dump(x,open(f'../work/mold/{name}.json','w'),indent=1)
        return name,f'first {first:.0f}s',f'all {time.time()-t:.0f}s',u.get('completion_tokens'),[r['id'] for r in x['rules']],x.get('remove')
    except urllib.error.HTTPError as e: return name,f'{time.time()-t:.0f}s',e.code,e.read().decode()[:200]
    except Exception as e: return name,f'{time.time()-t:.0f}s',repr(e)[:200]
with cf.ThreadPoolExecutor(6) as p:
    for f in cf.as_completed([p.submit(go,j) for j in JOBS]): print(*f.result(),flush=True)
