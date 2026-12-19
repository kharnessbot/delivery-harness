import json,sys,tempfile,shutil,concurrent.futures as cf
from harness import gate
app,checks,mold=sys.argv[1:4]; R='~/trp2-week2-handoff/reference/saved-clean/'
w={t['name'] for t in json.load(open(R+'tools.json')) if 'idempotency_key' in t['inputSchema'].get('properties',{})}
C=json.load(open(checks))['checks']; src=open(app).read()
def one(b):
    d=tempfile.mkdtemp(); [shutil.copy('scaffold/'+x,d) for x in('runtime.py','mcp_client.py')]; open(d+'/app.py','w').write(b[1]); shutil.copy(mold,d+'/mold.json')
    return b[0],next((c['id'] for c in C if gate.play(d,c,w)[0]),None)
with cf.ThreadPoolExecutor(6) as p: r=list(p.map(one,gate.plant_bugs(src)))
print(app[-40:],len(C),'checks caught',sum(bool(x[1]) for x in r),'of',len(r))
for b,c in r:
    if not c: print('  missed line',b['line'],b['bug'],'|',src.splitlines()[b['line']-1].strip()[:110])
