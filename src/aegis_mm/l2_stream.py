"""Stream an anchored Binance Spot hour into a bounded top-N view.
Native sequence IDs are checked before assigning normalized contiguous IDs.
Full visible price maps are retained; lazy heaps avoid sorting all levels per event.
"""
from heapq import heappush, heappop, heapify, merge
from itertools import groupby
from .domain import Side
from .l2 import Depth
from .l2_ingest import atoms, integer, book_key
from .queue_replay import TapeTrade

class Levels:
    def __init__(self, sign):
        self.sign=sign; self.quantities={}; self.heap=[]
    def set(self,p,q):
        if q:
            if p not in self.quantities: heappush(self.heap,p*self.sign)
            self.quantities[p]=q
        else: self.quantities.pop(p,None)
    def top(self,n):
        if len(self.heap)>2*len(self.quantities)+1024:
            self.heap=[p*self.sign for p in self.quantities]; heapify(self.heap)
        kept=[]; seen=set()
        while self.heap and len(kept)<n:
            k=heappop(self.heap); p=k*self.sign
            if p in self.quantities and p not in seen:
                kept.append((p,self.quantities[p])); seen.add(p)
        for p,_ in kept: heappush(self.heap,p*self.sign)
        return tuple(kept)

def depths(rows,start,end,levels=10,symbol='BTCUSDT'):
    if not 2<=levels<=100 or start>=end: raise ValueError('invalid stream bounds')
    bid,ask=Levels(-1),Levels(1)
    last_id=last_ts=None; sequence=0; bridging=False
    for key,group in groupby(rows,book_key):
        ts,ex,sym,kind,first,final,snap=key
        ts=integer(ts,'received_time'); integer(ex,'event_time')
        if sym!=symbol or kind not in ('snapshot','update') or not start<=ts<end or (last_ts is not None and ts<last_ts):
            raise ValueError('invalid book message/time')
        last_ts=ts; changes={}; noop=0
        for row in group:
            s,p,q=row['side'],atoms(row['price']),atoms(row['quantity'])
            if s=='noop' and p==q==0: noop+=1; continue
            if s not in ('bid','ask') or p<=0 or (kind=='snapshot' and q<=0) or (s,p) in changes:
                raise ValueError('invalid depth row')
            changes[s,p]=q
        if noop and (noop!=1 or changes): raise ValueError('invalid noop')
        if kind=='snapshot':
            sid=integer(snap if snap is not None else final,'snapshot id')
            if last_id is not None:
                # Do not silently splice a new, discontinuous segment into a trial.
                if sid!=last_id or {p:q for (s,p),q in changes.items() if s=='bid'}!=bid.quantities or {p:q for (s,p),q in changes.items() if s=='ask'}!=ask.quantities:
                    raise ValueError('discontinuous or conflicting snapshot')
                continue
            last_id=sid; bridging=True
        else:
            if last_id is None: raise ValueError('missing initial snapshot')
            u,v=integer(first,'first update id'),integer(final,'final update id')
            if u>v: raise ValueError('reversed update range')
            if v<=last_id:
                if bridging: continue
                raise ValueError('stale update after anchor')
            if not (u<=last_id+1<=v if bridging else u==last_id+1): raise ValueError('exchange sequence gap')
            last_id=v; bridging=False
        for (s,p),q in changes.items(): (bid if s=='bid' else ask).set(p,q)
        b,a=bid.top(levels),ask.top(levels)
        if not b or not a: raise ValueError('empty depth')
        sequence+=1
        yield Depth(ts,sequence,b,a)
    if last_id is None or bridging: raise ValueError('no anchored updates')

def trades(rows,start,end,symbol='BTCUSDT'):
    prev_id=prev_ts=None
    for row in rows:
        ts=integer(row['received_time'],'received_time'); tid=integer(row['trade_id'],'trade id')
        integer(row['trade_time'],'trade_time'); integer(row['event_time'],'event_time')
        maker=row['is_buyer_maker']
        if row['symbol']!=symbol or type(maker) is not bool or not start<=ts<end or (prev_ts is not None and ts<prev_ts) or (prev_id is not None and tid!=prev_id+1):
            raise ValueError('invalid trade continuity')
        prev_ts,prev_id=ts,tid
        yield TapeTrade(ts,tid,Side.SELL if maker else Side.BUY,atoms(row['price']),atoms(row['quantity']))
    if prev_id is None: raise ValueError('empty trade stream')

def events(book, tape):
    """Collector receive-time merge; at equal timestamps process trades first.
    This is an observation-time approximation, not measured exchange latency.
    """
    return merge(tape,book,key=lambda e:e.timestamp_ns)
