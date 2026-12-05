"""Build a standalone offline HTML trading terminal from real simulator runs."""
import argparse
from pathlib import Path
from aegis_mm.dashboard import generate

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--steps', type=int, default=240)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--fee', type=int, default=1)
    p.add_argument('--output', type=Path, default=ROOT / 'results' / 'dashboard.html')
    args = p.parse_args()
    payload = generate(ROOT, args.output, args.steps, args.seed, args.fee)
    print(f'Generated {sum(len(g) for g in payload["sessions"].values())} synthetic sessions; evidence: {", ".join(payload["evidence"]) or "none"}')
    print(f'Dashboard: {args.output.resolve()}')


if __name__ == '__main__':
    main()
