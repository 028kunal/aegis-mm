"""Audit Binance Spot normalized L2 messages before replay. No optional imports.
Price/quantity atoms (1e-8) are data precision, not tradable instrument increments.
"""
from collections import Counter
from decimal import Decimal, InvalidOperation
from itertools import groupby

BOOK_COLUMNS = ('received_time','event_time','symbol','event_type','first_update_id',
                'final_update_id','last_update_id','side','price','quantity')
TRADE_COLUMNS = ('received_time','event_time','symbol','trade_id','price','quantity',
                 'trade_time','is_buyer_maker')


def integer(value, name, optional=False):
    if value is None and optional:
        return None
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError(f'invalid {name}: {value!r}')
    return value


def atoms(value):
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError('price/size must be exact decimals, not float')
    try:
        d = Decimal(value)
        if not d.is_finite() or d < 0 or d > Decimal('1000000000000'):
            raise ValueError('invalid decimal range')
        # Decimal tuple avoids context rounding before the exact divisibility check.
        _, digits, exponent = d.as_tuple()
        n = int(''.join(map(str, digits)))
        shift = exponent + 8
        if not n:
            return 0
        if shift < -len(digits) or shift > 20:
            raise ValueError('unsupported precision')
        if shift < 0:
            n, r = divmod(n, 10 ** -shift)
            if r:
                raise ValueError('fractional atom')
            return n
        return n * 10 ** shift
    except InvalidOperation as exc:
        raise ValueError('invalid decimal') from exc


def book_key(row):
    return tuple(row[c] for c in ('received_time','event_time','symbol','event_type',
                                   'first_update_id','final_update_id','last_update_id'))


def audit_book(rows, start_ns, end_ns, symbol='BTCUSDT'):
    """Read published row order. A gap invalidates the segment until a fresh snapshot.
    Counts are diagnostics; a clean hour is not evidence of continuous full-day coverage.
    """
    counts = Counter()
    bids, asks = {}, {}
    last_id = previous_time = None
    first_receive = last_receive = None
    valid = False
    first_after_snapshot = False
    max_levels = 0
    for key, group in groupby(rows, book_key):
        counts['messages'] += 1
        ts, exchange_ts, sym, kind, first, final, snapshot_id = key
        ts = integer(ts,'received_time')
        integer(exchange_ts,'event_time')
        if sym != symbol or kind not in ('snapshot','update'):
            raise ValueError('unexpected symbol or event_type')
        first_receive = ts if first_receive is None else min(first_receive, ts)
        last_receive = ts if last_receive is None else max(last_receive, ts)
        if not start_ns <= ts < end_ns:
            counts['outside_hour_messages'] += 1
        if previous_time is not None and ts < previous_time:
            counts['receive_time_reversals'] += 1
            valid = False
        previous_time = ts
        changes = {}
        noop = 0
        for row in group:
            counts['rows'] += 1
            side, price, qty = row['side'], atoms(row['price']), atoms(row['quantity'])
            if side == 'noop' and price == qty == 0:
                noop += 1
                continue
            if side not in ('bid','ask') or price <= 0 or (kind == 'snapshot' and qty <= 0):
                raise ValueError('invalid depth level')
            if (side,price) in changes:
                raise ValueError('duplicate price level within message')
            changes[side,price] = qty
        if noop and (changes or noop != 1):
            raise ValueError('mixed noop and depth levels')
        if kind == 'snapshot':
            counts['snapshots'] += 1
            sid = integer(snapshot_id,'last_update_id',True)
            if sid is None:
                # Some checkpoint rows expose the ID in final_update_id.
                sid = integer(final,'snapshot final_update_id')
            new_bids = {p:q for (s,p),q in changes.items() if s=='bid'}
            new_asks = {p:q for (s,p),q in changes.items() if s=='ask'}
            if valid and sid == last_id:
                if new_bids == bids and new_asks == asks:
                    counts['duplicate_snapshots'] += 1
                else:
                    counts['conflicting_snapshots'] += 1
                    valid = False
                    continue
            if last_id is not None and sid < last_id:
                counts['snapshot_id_reversals'] += 1
                valid = False
                continue
            bids, asks, last_id = new_bids, new_asks, sid
            valid = True
            first_after_snapshot = True
        else:
            counts['updates'] += 1
            u, v = integer(first,'first_update_id'), integer(final,'final_update_id')
            if u > v:
                raise ValueError('reversed exchange update range')
            if not valid or last_id is None:
                counts['unanchored_updates'] += 1
                continue
            if v <= last_id:
                counts['stale_updates'] += 1
                if not first_after_snapshot:
                    counts['post_anchor_stale_updates'] += 1
                    valid = False
                continue
            if (first_after_snapshot and not u <= last_id+1 <= v) or (not first_after_snapshot and u != last_id+1):
                counts['sequence_gaps'] += 1
                valid = False
                continue
            for (side,p),q in changes.items():
                levels = bids if side=='bid' else asks
                if q:
                    levels[p] = q
                else:
                    levels.pop(p,None)
            last_id = v
            first_after_snapshot = False
        if not bids or not asks or max(bids) >= min(asks):
            counts['invalid_bbo'] += 1
            valid = False
            continue
        counts['valid_book_messages'] += 1
        max_levels = max(max_levels,len(bids)+len(asks))
    faults = ('sequence_gaps','receive_time_reversals','snapshot_id_reversals',
              'invalid_bbo','outside_hour_messages','unanchored_updates',
              'conflicting_snapshots','post_anchor_stale_updates')
    result = dict(counts)
    result.update({k:counts[k] for k in faults})
    result.update(first_received_ns=first_receive,last_received_ns=last_receive,
                  max_visible_levels=max_levels, final_book_valid=valid,
                  strict_probe_pass=bool(valid and counts['snapshots'] and counts['updates']
                                         and not any(counts[k] for k in faults)))
    return result


def audit_trades(rows, start_ns, end_ns, symbol='BTCUSDT'):
    counts = Counter()
    previous_id = previous_time = None
    first_receive = last_receive = None
    for row in rows:
        if row['symbol'] != symbol:
            raise ValueError('unexpected trade symbol')
        ts = integer(row['received_time'],'received_time')
        integer(row['trade_time'],'trade_time')
        integer(row['event_time'],'event_time')
        ident = integer(row['trade_id'],'trade_id')
        if atoms(row['price']) <= 0 or atoms(row['quantity']) <= 0:
            raise ValueError('invalid trade price or quantity')
        maker = row['is_buyer_maker']
        if type(maker) is not bool and not (type(maker) is int and maker in (0,1)):
            raise ValueError('invalid is_buyer_maker')
        counts['rows'] += 1
        counts['sell_aggressor' if maker else 'buy_aggressor'] += 1
        if not start_ns <= ts < end_ns:
            counts['outside_hour_rows'] += 1
        if previous_time is not None and ts < previous_time:
            counts['receive_time_reversals'] += 1
        if previous_id is not None:
            if ident <= previous_id:
                counts['duplicate_or_reversed_ids'] += 1
            elif ident > previous_id+1:
                counts['trade_id_gaps'] += 1
                counts['missing_trade_ids'] += ident-previous_id-1
        previous_id, previous_time = ident, ts
        first_receive = ts if first_receive is None else min(first_receive,ts)
        last_receive = ts if last_receive is None else max(last_receive,ts)
    faults = ('outside_hour_rows','receive_time_reversals','duplicate_or_reversed_ids','trade_id_gaps')
    result = dict(counts)
    result.update({k:counts[k] for k in faults})
    result.update(first_received_ns=first_receive,last_received_ns=last_receive,
                  strict_probe_pass=bool(counts['rows'] and not any(counts[k] for k in faults)))
    return result
