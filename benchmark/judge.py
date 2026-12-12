import argparse,json,pathlib,numpy as np,hashlib

def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def compare(ref,out,n,rtol=2e-5,atol=5e-5,ref_dtype='<f8',out_dtype='<f4'):
    if pathlib.Path(ref).stat().st_size!=n*np.dtype(ref_dtype).itemsize or pathlib.Path(out).stat().st_size!=n*np.dtype(out_dtype).itemsize:return dict(status='WA',reason='size')
    ss=rr=mx=scale=0.; finite=True
    with open(ref,'rb') as a,open(out,'rb') as b:
        for i in range(0,n,1<<20):
            k=min(n-i,1<<20);x=np.fromfile(a,dtype=ref_dtype,count=k).astype('f8');y=np.fromfile(b,dtype=out_dtype,count=k).astype('f8')
            if not (np.isfinite(x).all() and np.isfinite(y).all()):return dict(status='WA',reason='nonfinite')
            d=y-x;ss+=float(d@d);rr+=float(x@x);mx=max(mx,float(np.max(abs(d))));scale=max(scale,float(np.max(abs(x))))
    rel=(ss/max(rr,1e-300))**.5; limit=atol+rtol*scale
    return dict(status='AC' if rel<=rtol and mx<=limit else 'WA',relative_l2=rel,max_abs=mx,max_limit=limit,err_tol=max(rel/rtol,mx/limit))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('reference');p.add_argument('output');p.add_argument('--n',type=int,required=True);p.add_argument('--rtol',type=float,default=2e-5);p.add_argument('--atol',type=float,default=5e-5);a=p.parse_args();r=compare(a.reference,a.output,a.n,a.rtol,a.atol);print(json.dumps(r));raise SystemExit(r['status']!='AC')
