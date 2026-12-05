"""Find a real preceding Binance snapshot and audit the contiguous probe tape.
Personal research only; no trading, no holdout access, no publication of data.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
import sys

from l2_acquire import ROOT, BASE, VENUE, SYMBOL, digest, valid_header, fetch
from l2_probe import decoded_file
from aegis_mm.l2_ingest import BOOK_COLUMNS, audit_book

TARGET = datetime(2025, 8, 1, 20, tzinfo=timezone.utc)
HOUR_NS = 3600 * 10**9


def hour_ns(dt):
    return int(dt.timestamp()) * 10**9


def book_path(dt):
    return f'{VENUE}/{dt:%Y-%m-%d/%H}/{SYMBOL}_orderbook.parquet.zst'


def checked_rows(rows, start_ns, expected_rows, stats, *, trim_prefix=False):
    """Only trim unknown state before the first real snapshot in the warmup hour."""
    anchored = not trim_prefix
    for row in rows:
        stats['rows'] += 1
        ts = row['received_time']
        if type(ts) is not int or not start_ns <= ts < start_ns + HOUR_NS:
            raise ValueError('row received_time outside its archive hour')
        if row['symbol'] != SYMBOL or row['event_type'] not in ('snapshot', 'update'):
            raise ValueError('unexpected symbol or event type')
        if not anchored:
            if row['event_type'] == 'snapshot':
                anchored = True
                stats['anchor_received_ns'] = ts
            else:
                stats['warmup_prefix_rows'] += 1
                continue
        stats['replayed_rows'] += 1
        yield row
    if stats['rows'] != expected_rows or not stats['replayed_rows']:
        raise ValueError('empty archive, missing snapshot or metadata row-count mismatch')


def new_stats():
    return dict(rows=0, replayed_rows=0, warmup_prefix_rows=0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lookback-hours', type=int, default=6)
    p.add_argument('--max-mib', type=int, default=256)
    p.add_argument('--max-decoded-mib', type=int, default=512)
    p.add_argument('--accept-personal-research-terms', action='store_true')
    a = p.parse_args()
    if not 1 <= a.lookback_hours <= 20 or not 1 <= a.max_mib <= 4096 or not 1 <= a.max_decoded_mib <= 4096:
        p.error('lookback 1–20 hours; caps 1–4096 MiB')
    if not a.accept_personal_research_terms:
        p.error('Read https://www.cryptohftdata.com/terms and accept personal research terms.')
    import pyarrow as pa
    import pyarrow.parquet as pq
    root = ROOT / 'data' / 'raw' / 'crypto_l2'
    manifest = root / 'manifest.json'
    records = json.loads(manifest.read_text(encoding='utf-8'))
    total = sum(f.stat().st_size for f in root.rglob('*.parquet.zst') if f.is_file())
    cap = a.max_mib * 1024**2
    report = {'scope':'local continuous order book audit; no execution or PnL',
              'target_utc': TARGET.isoformat(), 'lookback_hours':a.lookback_hours,
              'scanned_hours':{}, 'replay_hours':{}, 'strict_anchor_pass':False}

    def get(dt):
        nonlocal total
        key = book_path(dt)
        path = root / key
        if total > cap:
            raise ValueError('cache already exceeds configured cap')
        if not path.exists():
            url = BASE + '?' + urlencode({'file':key})
            print('Downloading', key, flush=True)
            n = fetch(url,path,cap-total)
            total += n
            records[key] = {'url':url,'bytes':n,'sha256':digest(path)}
            tmp = manifest.with_suffix('.tmp')
            tmp.write_text(json.dumps(records,indent=2,sort_keys=True),encoding='utf-8')
            os.replace(tmp,manifest)
        rec = records[key]
        if rec['bytes'] != path.stat().st_size or rec['sha256'] != digest(path) or not valid_header(path):
            raise ValueError(f'archive hash/size/header mismatch: {key}')
        return path

    @contextmanager
    def parquet(dt):
        source = get(dt)
        with TemporaryDirectory(prefix='anchor-', dir=root) as temp:
            decoded = decoded_file(source,Path(temp)/'data.parquet',pa,a.max_decoded_mib*1024**2)
            pf = pq.ParquetFile(decoded)
            try:
                if set(BOOK_COLUMNS)-set(pf.schema_arrow.names):
                    raise ValueError('missing book columns')
                yield pf
            finally:
                pf.close()

    try:
        # Select by availability only. Never inspect holdout or choose by returns.
        anchor = None
        for i in range(1,a.lookback_hours+1):
            dt = TARGET - timedelta(hours=i)
            with parquet(dt) as pf:
                found = False
                for batch in pf.iter_batches(batch_size=65536,columns=['event_type'],use_threads=False):
                    if 'snapshot' in batch.column(0).to_pylist():
                        found = True
                        break
                report['scanned_hours'][dt.isoformat()] = {'snapshot_found':found,'metadata_rows':pf.metadata.num_rows}
            print(dt.isoformat(), 'snapshot found' if found else 'updates only', flush=True)
            if found:
                anchor = dt
                break
        if anchor is None:
            raise ValueError('no preceding snapshot found within bounded search; no replay permitted')
        report['anchor_hour_utc'] = anchor.isoformat()

        def rows():
            dt = anchor
            while dt <= TARGET:
                stats = new_stats()
                report['replay_hours'][dt.isoformat()] = stats
                print('Auditing',dt.isoformat(),flush=True)
                with parquet(dt) as pf:
                    stream = (row for batch in pf.iter_batches(batch_size=16384,columns=list(BOOK_COLUMNS),use_threads=False)
                              for row in batch.to_pylist())
                    yield from checked_rows(stream,hour_ns(dt),pf.metadata.num_rows,stats,trim_prefix=(dt==anchor))
                dt += timedelta(hours=1)
        audit = audit_book(rows(),hour_ns(anchor),hour_ns(TARGET)+HOUR_NS)
        report['audit'] = audit
        report['strict_anchor_pass'] = bool(audit['strict_probe_pass'] and
            report['replay_hours'][TARGET.isoformat()]['replayed_rows'] > 0 and
            audit['first_received_ns'] < hour_ns(TARGET))
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    report['cached_bytes'] = total
    out = root/'anchor_audit.json'
    out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    print('Local audit:',out)
    print('PASS: continuous anchored book probe only' if report['strict_anchor_pass'] else 'BLOCKED: no training or holdout acquisition')
    return 0 if report['strict_anchor_pass'] else 2


if __name__=='__main__':
    sys.exit(main())
