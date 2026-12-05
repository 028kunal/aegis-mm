"""One-command, offline AEGIS-MM evaluation. No dependency installation required."""
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

ROOT=Path(__file__).resolve().parent


def main():
    start=monotonic()
    env=dict(os.environ, PYTHONPATH=str(ROOT/'src'))
    print(f'AEGIS-MM | Python {sys.version.split()[0]} | offline sample evaluation',flush=True)
    for args in (['-m','unittest','discover','-s','tests'],['benchmarks/dashboard.py']):
        remaining=175-(monotonic()-start)
        if remaining<=0: raise TimeoutError('sample evaluation exceeded budget')
        subprocess.run([sys.executable,*args],cwd=ROOT,env=env,check=True,timeout=remaining)
    print(f'PASS | {monotonic()-start:.3f}s | {ROOT / "results" / "dashboard.html"}',flush=True)

if __name__=='__main__': main()
