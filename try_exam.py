"""One examiner question, several settings."""
import json,os,sys,time,urllib.request,concurrent.futures as cf
sys.path.insert(0,'.')
from harness import prompts
from harness.pipeline import parse_checks,worked_out
R='~/trp2-week2-handoff/reference/saved-clean/'; L=lambda n:json.load(open(R+n)); J=lambda x:json.dumps(x,ensure_ascii=False,indent=1)
B='~/trp2-week2-lab/work/fast2/data/work/bench/ord-2/'; mold=json.load(open(B+'mold.json'))
tools=[t for t in L('tools.json') if t['name'] not in("view","ask_person","mark_build_complete","report_change_live")]
def user(r): return f"MOLD\n{J(mold)}\n\nTOOLS\n{J(tools)}\n\nREAL SAMPLES FROM THE PRACTICE COPY\n{J(L('shapes.json'))[:12000]}\n\nTHE CHANGE TOOK EFFECT AT 2026-12-14T10:00:00Z. Play every step after that moment, and choose delivery dates to fit. Check each amount against EVERY limit as it is now.\nWRITE CHECKS FOR THESE RULES: {[r]}\n"
N='nvidia/nemotron-3.5-super-vl-120b-a12b'
S={'b5000':dict(chat_template_kwargs=dict(enable_thinking=True,reasoning_budget=5000)),'b5000-json':dict(chat_template_kwargs=dict(enable_thinking=True,reasoning_budget=5000),response_format={"type":"json_object"}),
   'b2000-json':dict(chat_template_kwargs=dict(enable_thinking=True,reasoning_budget=2000),response_format={"type":"json_object"}),'b2000':dict(chat_template_kwargs=dict(enable_thinking=True,reasoning_budget=2000))}
os.makedirs('../work/exam',exist_ok=True)
def go(j):
    s,r=j; t=time.time(); txt=''; u={}; first=None
    try:
        body={"model":N,"messages":[{"role":"system","content":prompts.EXAMINE},{"role":"user","content":user(r)}],"temperature":0,"stream":True,"stream_options":{"include_usage":True},"max_tokens":60000,**S[s]}
        with urllib.request.urlopen(urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json","Authorization":"Bearer "+os.environ['NVIDIA_API_KEY']}),timeout=90) as f:
            for l in f:
                l=l.decode().strip()
                if l.startswith('data:') and 'DONE' not in l:
                    o=json.loads(l[5:]); u=o.get('usage') or u
                    for c in o.get('choices') or []:
                        d=(c.get('delta') or {}).get('content') or ''; first=first or (d and time.time()-t); txt+=d
        open(f'../work/exam/{s}-{r}.txt','w').write(txt)
        try: json.loads(txt[txt.find('{'):txt.rfind('}')+1]); clean='clean JSON'
        except ValueError as e: clean='BROKEN '+str(e)[-60:]
        try: n=len(worked_out(parse_checks(txt))['checks'])
        except Exception as e: n=repr(e)[:60]
        return s,r,f'{time.time()-t:.0f}s (answer starts {first or 0:.0f}s)',u.get('completion_tokens'),clean,'checks',n
    except Exception as e: return s,r,f'{time.time()-t:.0f}s',repr(e)[:150]
with cf.ThreadPoolExecutor(12) as p:
    for f in cf.as_completed([p.submit(go,(s,r)) for s in S for r in ('R1','R2','R10')]): print(*f.result(),flush=True)
