import argparse,csv,json,os,pathlib,subprocess,time,re,math,sys,statistics,hashlib
from generate import ROOT,CASES,generate
from judge import compare,sha
SUITES=json.loads((ROOT/'benchmark/suites.json').read_text())
def command(exe,c,inp,out,mode):return [str(exe),c['op'],*map(str,c['dims']),str(c['steps']),str(inp),str(out),mode]
def reference(c,exe,data,timeout):
    inp=data/(c['id']+'.input'); ref=data/(c['id']+'.ref64'); meta=data/(c['id']+'.meta.json'); n=math.prod(c['dims']); key=hashlib.sha256((json.dumps(c,sort_keys=True)+sha(exe)+sha(ROOT/'benchmark/generate.py')+sha(ROOT/'include/stencil.hpp')).encode()).hexdigest()
    im=data/(c['id']+'.input.json')
    if not inp.exists() or inp.stat().st_size!=4*n or not im.exists() or json.loads(im.read_text())!={'key':key,'sha':sha(inp)}:
        generate(c,inp);im.write_text(json.dumps({'key':key,'sha':sha(inp)}))
    key+=sha(inp)
    if not(ref.exists() and ref.stat().st_size==8*n and meta.exists() and json.loads(meta.read_text())=={'key':key,'sha':sha(ref)}):
        tmp=ref.with_suffix('.tmp');subprocess.run(command(exe,c,inp,tmp,'fp64'),check=True,timeout=timeout);os.replace(tmp,ref);meta.write_text(json.dumps({'key':key,'sha':sha(ref)}))
    return inp,ref
p=argparse.ArgumentParser();p.add_argument('action',choices=['list','reference','run','summary']);p.add_argument('--case',choices=CASES);p.add_argument('--suite',choices=SUITES,default='smoke');p.add_argument('--backend',default='serial');p.add_argument('--exe',type=pathlib.Path);p.add_argument('--reference-exe',type=pathlib.Path,default=ROOT/'build/reference');p.add_argument('--data',type=pathlib.Path,default=ROOT/'data');p.add_argument('--results',type=pathlib.Path,default=ROOT/'results/latest.json');p.add_argument('--timeout',type=float,default=300);p.add_argument('--reference-timeout',type=float,default=3600);p.add_argument('--repeat',type=int,default=1);p.add_argument('--devices',type=int,choices=[1,2],default=1);p.add_argument('--include-capacity',action='store_true');a=p.parse_args()
if a.repeat<1:p.error('--repeat must be positive')
if a.action=='summary':print(a.results.read_text());sys.exit()
ids=[a.case] if a.case else SUITES[a.suite]
if a.action=='list':
    for c in CASES.values():print(c)
    sys.exit()
a.data.mkdir(parents=True,exist_ok=True);a.results.parent.mkdir(parents=True,exist_ok=True);rows=[]
exe=(a.exe or ROOT/'build'/('reference' if a.backend=='serial' else a.backend)).resolve();refexe=a.reference_exe.resolve();os.environ['STENCIL_DEVICES']=str(a.devices)
for id in ids:
    c=CASES[id]; row={'case':id,'op':c['op'],'backend':a.backend};out=a.data/(id+'.candidate')
    if c.get('capacity') and not(a.include_capacity or a.case):row['status']='SKIP_CAPACITY'
    else:
        try:
            inp,ref=reference(c,refexe,a.data,a.reference_timeout)
            if a.action=='reference':row['status']='REFERENCE_READY'
            else:
                times=[]
                for _ in range(a.repeat):
                    out.unlink(missing_ok=True);start=time.perf_counter();q=subprocess.run(command(exe,c,inp,out,'fp32'),capture_output=True,text=True,timeout=a.timeout,check=True);wall=(time.perf_counter()-start)*1000
                    m=re.search(r'^TIME_MS=([0-9.eE+-]+)$',q.stdout,re.M);ms=float(m.group(1)) if m else wall
                    if not math.isfinite(ms) or ms<=0:raise ValueError('invalid timing')
                    r=compare(ref,out,math.prod(c['dims']));row.update(r);times.append(ms)
                    if r['status']!='AC':break
                row['time_ms']=statistics.median(times);row['timing']='solver' if m else 'wall';r0=1;row['gstencil_s']=math.prod(d-2*r0 for d in c['dims'])*c['steps']/row['time_ms']/1e6
        except subprocess.TimeoutExpired:row['status']='TIMEOUT'
        except Exception as e:row.update(status='ERROR',reason=str(e))
        finally:out.unlink(missing_ok=True)
    rows.append(row);print(json.dumps(row),flush=True);a.results.write_text(json.dumps(rows,indent=2));
    with a.results.with_suffix('.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=sorted(set().union(*(r.keys() for r in rows))));w.writeheader();w.writerows(rows)
if any(r['status'] not in ('AC','REFERENCE_READY','SKIP_CAPACITY') for r in rows):sys.exit(1)
