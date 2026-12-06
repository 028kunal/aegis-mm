"""Verify the additive offline extension against its source manifest and smoke tests."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'docs' / 'EXTENSION_MANIFEST.json'
EXPECTED_DISPOSITIONS = {
    'MOCK_SHUTDOWN_VERIFIED': 15,
    'NO_GO_RESIDUAL_INVENTORY': 6,
    'NO_GO_UNRESOLVED_ORDERS_OR_SESSION': 3,
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_files(manifest):
    for name, digest in manifest['files'].items():
        path = ROOT / name
        require(path.is_file(), f'missing: {name}')
        data = path.read_bytes().replace(b'\r\n', b'\n')
        require(hashlib.sha256(data).hexdigest() == digest, f'source mismatch: {name}')
    return len(manifest['files'])


def run_script(*args, timeout=180):
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
    result = subprocess.run([sys.executable, *args], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        print(result.stdout, result.stderr, file=sys.stderr)
        result.check_returncode()
    return result.stdout


def main():
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    count = verify_files(manifest)
    print(f'PASS: {count} expected source and evidence files verified', flush=True)
    output = run_script('run.py', timeout=180)
    print(output, end='', flush=True)
    match = re.search(r'Ran (\d+) tests? in ', output)
    require(match and int(match[1]) == 431 and re.search(r'^OK\s*$', output, re.M),
            'expected 431 passing regression tests')
    require((ROOT / 'results' / 'dashboard.html').is_file(), 'dashboard missing')
    require(re.search(r'^PASS \|', output, re.M), 'sample run incomplete')
    for script in ('mock_session.py', 'mock_recovery.py', 'mock_tournament.py', 'mock_shutdown_recovery.py'):
        output = run_script('benchmarks/' + script)
        require(re.search(r'^PASS:', output, re.M), f'missing PASS: {script}')
        print(f'PASS: {script}', flush=True)
    output = run_script('benchmarks/mock_operational_validation.py', '--observations', '4', '--interval-ms', '0')
    start = output.find('{')
    require(start >= 0, 'missing operational report')
    report, _ = json.JSONDecoder().raw_decode(output[start:])
    require(report['fault_dispositions'] == EXPECTED_DISPOSITIONS, 'unexpected fault matrix')
    require(len(report['trials']) == 24 and all(t['restart_preserved'] for t in report['trials']), 'fault replay failed')
    require(report['extended']['shutdown'] == 'MOCK_SHUTDOWN_VERIFIED' and
            report['extended']['independent_fill_count'] == 4, 'normal workload failed')
    require(report['actual_live_ready'] is False, 'invalid live readiness assertion')
    require(verify_files(manifest) == count, 'source/evidence changed during verification')
    print(json.dumps({'verified_files': count, 'regression_tests': 431, 'mock_demonstrations': 4,
                      'fault_dispositions': report['fault_dispositions'],
                      'operational_smoke': 'PASS', 'actual_live_ready': False,
                      'historical_profitability_proven': False,
                      'scope': 'offline source verification and synthetic mock; no historical data accessed'}, indent=2))
    print('PASS: extension verification; no authorization for actual live trading')


if __name__ == '__main__':
    main()
