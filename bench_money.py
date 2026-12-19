"""Isolated test: the money change (10% extra on a late credit), real models, 3 times. Prints the changed money rules."""
import subprocess,sys,os,json,glob,concurrent.futures as cf
def one(i):
    n=f't-money-{i}'; subprocess.run(['rm','-rf',os.path.expanduser('~/trp2-week2-lab/work/'+n)])
    r=subprocess.run(['python3','-u','bench_change.py',n],env={**os.environ,'ONLY':'mold'},capture_output=True,text=True,timeout=480)
    g=glob.glob(os.path.expanduser(f'~/trp2-week2-lab/work/{n}/data/work/bench/ord-2/mold.json'))
    if not g: return i,'NO RULES (stage failed): '+r.stdout[-300:],[]
    m=json.load(open(glob.glob(os.path.expanduser(f'~/trp2-week2-lab/work/{n}/data/work/bench/ord-2/mold.json'))[0]))
    t=[json.loads(l) for l in open(glob.glob(os.path.expanduser(f'~/trp2-week2-lab/work/{n}/data/work/bench/ord-2/talk.jsonl'))[0])]
    print('run',i,'program question:',[ (x['person'],x['answer'][:120]) for x in t if x.get('program_asked')],flush=True)
    return i,r.stdout[-600:],[ (x['id'],x['text']) for x in m['rules'] if not str(x['source']).startswith('earlier') and ('10%' in x['text'] or '10 percent' in x['text'] or 'bonus' in x['text'].lower())]
with cf.ThreadPoolExecutor(3) as p:
    for i,o,rs in p.map(one,range(3)):
        print('=== run',i,o.strip().splitlines()[-2:] if o.strip() else '')
        for rid,t in rs: print('  ',rid,'|',t[:900])
