import argparse,json,pathlib,numpy as np,os
ROOT=pathlib.Path(__file__).resolve().parents[1]
CASES={c['id']:c for c in json.loads((ROOT/'benchmark/cases.json').read_text())}
def generate(c,path):
    path=pathlib.Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    n=int(np.prod(c['dims'],dtype=np.int64)); tmp=path.with_suffix('.tmp')
    with tmp.open('wb') as f:
        for i in range(0,n,1<<20):
            x=np.arange(i,min(n,i+(1<<20)),dtype=np.uint64)+np.uint64(c['seed'])
            x=(x^(x>>30))*np.uint64(0xbf58476d1ce4e5b9);x=(x^(x>>27))*np.uint64(0x94d049bb133111eb);x=x^(x>>31)
            ((x>>40).astype(np.float32)*np.float32(2**-24)).astype('<f4').tofile(f)
    os.replace(tmp,path)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--case',required=True,choices=CASES);p.add_argument('--output',type=pathlib.Path);a=p.parse_args();generate(CASES[a.case],a.output or ROOT/'data'/f'{a.case}.input');
