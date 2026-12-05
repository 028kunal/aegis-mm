"""Data-quality-only fallback for a calibration pilot; never examines model scores."""
from datetime import timedelta
from .l2_multiday import plan, require_calibration_hour


def candidates(slot):
    if slot not in plan('pilot'):
        raise ValueError('not a pilot slot')
    return tuple(require_calibration_hour(slot + timedelta(hours=i)) for i in range(3))


def recover_slot(slot, load, diagnose, record):
    """Try planned hour, then +1h and +2h only after a confirmed tape rejection.

    load must be the original strict loader. Non-data errors propagate. The caller
    persists each attempt immediately, including rejected and exhausted slots.
    """
    for dt in candidates(slot):
        try:
            result = load(dt)
        except ValueError as exc:
            if str(exc) != 'invalid trade continuity':
                raise
            audit = diagnose(dt)
            if audit.get('strict_probe_pass') is not False:
                raise ValueError('trade failure not explained by diagnostic; investigate') from exc
            record({'slot':slot.isoformat(), 'hour':dt.isoformat(),
                    'status':'rejected_trade_integrity', 'audit':audit})
            continue
        record({'slot':slot.isoformat(), 'hour':dt.isoformat(), 'status':'accepted',
                'cached':bool(result[2])})
        return dt, result
    raise ValueError('all three fixed candidates failed trade integrity: '+slot.isoformat())
