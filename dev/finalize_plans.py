import json, glob, os, numpy as np
import sys
# Usage: python dev/finalize_plans.py <raw plans dir from export2.js> <data dir>
# For each speed keep the quickest plan among those made for that speed or faster (a plan for a faster
# mount scans a narrower band, so it stays complete when riding slower); then check coverage like the radar.
src=sys.argv[1]; D=sys.argv[2].rstrip('/')+'/'; out=D+'plans'; os.makedirs(out,exist_ok=True)
TP=25
def eff(v): return np.sqrt(max(0,100**2-(v*15/2)**2))-15
for code in [r['code'] for r in json.load(open(D+'regions.json',encoding='utf-8'))]:
    upm=json.load(open(D+f'{code}_kibo.json',encoding='utf-8'))['unitsPerMeter']
    cl=np.array([[c['lat'],c['lng']] for c in json.load(open(D+f'{code}_kibo.json',encoding='utf-8'))['clusters']])
    P={float(os.path.basename(f).split('_')[1][:-5]):json.load(open(f)) for f in glob.glob(f'{src}/{code}_*.json')}
    sp=sorted(P)
    for s in sp:
        cands=[t for t in sp if t>=s-1e-9]
        tm=lambda t: P[t]['rideMeters']/s+P[t]['teleports']*TP
        b=min(cands,key=tm); p=json.loads(json.dumps(P[b]))
        p['opts']['speed']=s; p['opts']['fromSpeed']=b; p['minutes']=round(tm(b)/60,1)
        # verify like the radar: every habitat within plan effective (+1 m slack) of some leg, optional excepted
        legs=[]
        for i,st in enumerate(p['steps']):
            a=(st['teleport']['lat'],st['teleport']['lng']) if st['mode']=='teleport' else (p['steps'][i-1]['lat'],p['steps'][i-1]['lng'])
            legs.append((np.array(a),np.array([st['lat'],st['lng']])))
        def sd(a,b):
            v=b-a; L=v@v; t=np.clip(((cl-a)@v)/L,0,1) if L else np.zeros(len(cl)); return np.hypot(*(cl-(a+t[:,None]*v)).T)
        d=np.min([sd(a,b) for a,b in legs],axis=0)/upm
        ok=(d<=p['effective']+1.0); miss=[i for i in np.flatnonzero(~ok) if i not in set(p.get('optional',[]))]
        assert p['effective']<=eff(s)+1e-3, (code,s,b)
        json.dump(p,open(f'{out}/{code}_{s:.1f}.json','w'),separators=(',',':'))
        if s in (8.0,8.6,8.8,9.0,9.2) or miss: print(code,s,'from',b,'st',len(p['steps']),'km',p['rideMeters']/1000,'tp',p['teleports'],'min',p['minutes'],'miss',len(miss),'opt',len(p.get('optional',[])))
print(len(glob.glob(out+'/*.json')))
