"""Causal, bounded market microstructure features in price-relative basis points."""
from collections import deque
from dataclasses import dataclass
from math import sqrt

@dataclass(frozen=True, slots=True)
class Features:
    timestamp_ns: int
    imbalance: float
    ofi: float
    trade_imbalance: float
    microprice_offset_bps: float
    volatility_bps: float
    spread_bps: float

    def bucket(self, side, rank, queue_ratio):
        pressure = side.sign * (self.imbalance + self.ofi + self.trade_imbalance)/3
        return (side.value, rank, -1 if pressure < -.2 else 1 if pressure > .2 else 0,
                int(self.volatility_bps >= .5), int(queue_ratio >= 1))

class MicroFeatures:
    def __init__(self, horizon_ns=1_000_000_000):
        if horizon_ns <= 0: raise ValueError('invalid horizon')
        self.horizon = horizon_ns
        self.now = -1
        self.old = None
        self.ofis, self.trades, self.returns = deque(), deque(), deque()
        self.ofi_sum = self.trade_signed = self.trade_total = self.return2 = 0

    def _advance(self, ts):
        if ts < self.now: raise ValueError('feature time reversal')
        self.now = ts
        cutoff = ts-self.horizon
        for queue, attr in ((self.ofis,'ofi_sum'),(self.returns,'return2')):
            while queue and queue[0][0] <= cutoff:
                _, x = queue.popleft(); setattr(self,attr,getattr(self,attr)-x)
        while self.trades and self.trades[0][0] <= cutoff:
            _, signed, total = self.trades.popleft()
            self.trade_signed -= signed; self.trade_total -= total

    def trade(self, trade):
        self._advance(trade.timestamp_ns)
        signed=trade.aggressor.sign*trade.quantity
        self.trades.append((self.now,signed,trade.quantity))
        self.trade_signed+=signed; self.trade_total+=trade.quantity

    def depth(self, depth):
        self._advance(depth.timestamp_ns)
        b,qb=depth.bids[0]; a,qa=depth.asks[0]
        mid2=b+a
        if self.old is not None:
            ob,oqb,oa,oqa=self.old
            e=(qb if b>=ob else 0)-(oqb if b<=ob else 0)-(qa if a<=oa else 0)+(oqa if a>=oa else 0)
            normalized=max(-1.,min(1.,2*e/(qb+qa+oqb+oqa)))
            ret=10_000*(mid2-ob-oa)/(ob+oa)
            self.ofis.append((self.now,normalized)); self.ofi_sum+=normalized
            self.returns.append((self.now,ret*ret)); self.return2+=ret*ret
        self.old=(b,qb,a,qa)
        imbalance=(qb-qa)/(qb+qa)
        return Features(self.now,imbalance,self.ofi_sum/max(1,len(self.ofis)),
                        self.trade_signed/max(1,self.trade_total),
                        10_000*(a-b)*imbalance/mid2,
                        sqrt(max(0.,self.return2)),20_000*(a-b)/mid2)
