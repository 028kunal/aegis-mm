"""Fixed chronological calibration aggregation. No development or holdout access."""
from dataclasses import fields
from datetime import datetime, timezone
from math import isfinite
from collections import defaultdict
from .quote_ev import Stats, HORIZONS

KINDS=('orderbook','trades')
CAL_DAYS=(1,2,3)
PILOT_HOURS=(4,12,20)
COUNTERS=tuple(f.name for f in fields(Stats) if f.name not in ('markout_sum','exit_sum'))

def plan(scope):
    if scope not in ('pilot','full'): raise ValueError('unknown calibration scope')
    return tuple(datetime(2026,11,d,h,tzinfo=timezone.utc) for d in CAL_DAYS for h in (PILOT_HOURS if scope=='pilot' else range(24)))

def require_calibration_hour(dt):
    if dt not in plan('full'): raise ValueError('outside calibration split')
    return dt

def pack_stats(s):
    return {**{k:getattr(s,k) for k in COUNTERS},'markout_sum':dict(s.markout_sum),'exit_sum':dict(s.exit_sum)}

def unpack_stats(d):
    if set(d)!=set(COUNTERS)|{'markout_sum','exit_sum'}: raise ValueError('invalid statistics fields')
    if any(type(d[k]) is not int or d[k]<0 for k in COUNTERS): raise ValueError('invalid statistics count')
    if not 0<=d['labeled']<=d['filled']<=d['offered'] or not 0<=d['fill_attempts']<=d['activated']<=d['attempts'] or max(d['ambiguous'],d['missing'])>d['attempts']:
        raise ValueError('inconsistent statistics counts')
    out=Stats(**{k:d[k] for k in COUNTERS})
    for key in ('markout_sum','exit_sum'):
        mapping=d[key]
        if not isinstance(mapping,dict) or set(mapping)-{str(h) for h in HORIZONS} or any(type(v) not in (int,float) or not isfinite(v) for v in mapping.values()): raise ValueError('invalid markout sums')
        if d['labeled'] and set(mapping)!={str(h) for h in HORIZONS}: raise ValueError('missing markout sum')
        getattr(out,key).update(mapping)
    return out

def merge_stats(target,source):
    for k in COUNTERS: setattr(target,k,getattr(target,k)+getattr(source,k))
    for k in ('markout_sum','exit_sum'):
        for h,v in getattr(source,k).items(): getattr(target,k)[h]+=v

def pack_cells(cells):
    return {'|'.join(map(str,k)):pack_stats(v) for k,v in sorted(cells.items())}

def unpack_cells(data):
    result={}
    for raw,value in data.items():
        parts=raw.split('|')
        if len(parts)!=5 or parts[0] not in ('BUY','SELL'): raise ValueError('invalid bucket')
        k=(parts[0],*(int(x) for x in parts[1:]))
        if k[1] not in (0,1) or k[2] not in (-1,0,1) or k[3] not in (0,1) or k[4] not in (0,1) or '|'.join(map(str,k))!=raw: raise ValueError('invalid bucket')
        result[k]=unpack_stats(value)
    return result

def aggregate(hours):
    """Rebuild priors from cells; retain daily support and never pool holdout."""
    cells=defaultdict(Stats); priors=defaultdict(Stats); days=defaultdict(lambda:defaultdict(Stats)); seen=set()
    for dt,rows in hours:
        require_calibration_hour(dt)
        if dt in seen: raise ValueError('duplicate hour')
        seen.add(dt)
        for k,s in rows.items():
            merge_stats(cells[k],s); merge_stats(priors[k[:2]],s); merge_stats(days[dt.date().isoformat()][k],s)
    return dict(cells),dict(priors),{d:dict(c) for d,c in days.items()}

class Coverage:
    """Bounded independent hourly checkpoint coverage; not proof of lossless venue capture."""
    def __init__(self,start,end,max_edge_ns):
        self.start,self.end,self.max_edge=start,end,max_edge_ns; self.first=self.last=None; self.count=0
    def add(self,ts):
        if not self.start<=ts<self.end or (self.last is not None and ts<self.last): raise ValueError('invalid coverage clock')
        if self.first is None: self.first=ts
        self.last=ts; self.count+=1
    def verify(self):
        if self.first is None or self.first-self.start>self.max_edge or self.end-self.last>self.max_edge: raise ValueError('incomplete hourly edge coverage')
        return {'first_ns':self.first,'last_ns':self.last,'events':self.count}
