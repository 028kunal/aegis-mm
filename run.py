"""One-command, offline AEGIS-MM evaluation. No dependency installation required."""
import os
import json
import re
from pathlib import Path
import subprocess
import sys
from time import monotonic

ROOT=Path(__file__).resolve().parent


def main():
    start=monotonic()
    env=dict(os.environ, PYTHONPATH=str(ROOT/'src'))
    print(f'AEGIS-MM | Python {sys.version.split()[0]} | offline sample evaluation',flush=True)
    completed=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests'],cwd=ROOT,env=env,capture_output=True,text=True,timeout=175)
    output=completed.stdout+'\n'+completed.stderr
    print(output,flush=True)
    completed.check_returncode()
    match=re.search(r'Ran (\d+) tests? in ([0-9.]+)s',output)
    if match is None or int(match.group(1))<=0: raise RuntimeError('test count unavailable')
    env['AEGIS_SAMPLE_RECEIPT']=json.dumps({'tests':int(match.group(1)),'test_seconds':float(match.group(2)), 'all_passed':bool(re.search(r'^OK\s*$',output,re.M)), 'started':start})
    remaining=175-(monotonic()-start)
    if remaining<=0: raise TimeoutError('sample evaluation exceeded budget')
    subprocess.run([sys.executable,'benchmarks/dashboard.py'],cwd=ROOT,env=env,check=True,timeout=remaining)
    print(f'PASS | {monotonic()-start:.3f}s | {ROOT / "results" / "dashboard.html"}',flush=True)

if __name__=='__main__': main()
