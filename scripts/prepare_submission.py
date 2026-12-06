"""Fill candidate identity and implementation SHA into the reviewed report template."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--name', required=True)
    p.add_argument('--roll', required=True)
    p.add_argument('--implementation-sha', required=True)
    a = p.parse_args()
    for value in (a.name, a.roll):
        if not value.strip() or any(c in value for c in '\r\n<>@'):
            p.error('enter a valid single-line name and roll number')
    if not re.fullmatch(r'[a-fA-F0-9]{40}', a.implementation_sha):
        p.error('provide full implementation SHA')
    actual = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if actual != a.implementation_sha.lower():
        p.error('implementation SHA must match current HEAD')
    template = (ROOT / 'docs' / 'SUBMISSION_TEMPLATE.md').read_text(encoding='utf-8')
    rendered = template.replace('@NAME@', a.name.strip()).replace('@ROLL@', a.roll.strip()).replace('@SHA@', actual)
    words = len(rendered.split())
    if words > 800 or re.search(r'@[A-Z]+@', rendered):
        p.error(f'report is invalid: {words} words')
    (ROOT / 'SUBMISSION.md').write_text(rendered, encoding='utf-8')
    manifest_path = ROOT / 'docs' / 'EXTENSION_MANIFEST.json'
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['files']['SUBMISSION.md'] = hashlib.sha256(rendered.encode('utf-8')).hexdigest()
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'SUBMISSION.md generated: {words} whitespace-delimited words; implementation SHA {actual}')


if __name__ == '__main__':
    main()
