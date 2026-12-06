"""Local SQLite write-ahead OMS journal, one cooperating writer per path.

No transport actions are replayed. An opened session is permanently halted;
reconciliation is observational, not authorization to resume trading.
"""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from ..domain import MarketSnapshot, OrderIntent, Side
from .oms import Kind, Limits, OMS, Report

VERSION = 1
ZERO = '0' * 64


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def digest(previous, seq, payload):
    return hashlib.sha256(canonical([previous, seq, payload]).encode('ascii')).hexdigest()


class Journal:
    def __init__(self, path, create=False):
        self.path = Path(path).resolve()
        self.owner = self.db = None
        try:
            # Separate lock DB: hold an exclusive transaction for the lifetime
            # of the cooperating owner; OS releases the lock on process death.
            self.owner = sqlite3.connect(str(self.path)+'.owner', timeout=0, isolation_level=None)
            self.owner.execute('BEGIN EXCLUSIVE')
            if create:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
            self.db = sqlite3.connect(self.path.as_uri()+'?mode=rw', uri=True, timeout=0, isolation_level=None)
            self.db.execute('PRAGMA journal_mode=DELETE')
            self.db.execute('PRAGMA synchronous=FULL')
            if create:
                self.db.executescript('''BEGIN IMMEDIATE;
                    CREATE TABLE events (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL, hash TEXT NOT NULL);
                    CREATE TABLE head (id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL, hash TEXT NOT NULL);
                    INSERT INTO head VALUES (1,0,'%s'); COMMIT;''' % ZERO)
            self.seq, self.hash = 0, ZERO
        except BaseException:
            self.close()
            raise

    def read(self):
        seq, previous = 0, ZERO
        rows = self.db.execute('SELECT seq,payload,hash FROM events ORDER BY seq')
        for n, payload, h in rows:
            seq += 1
            if n != seq or h != digest(previous, n, payload):
                raise ValueError('journal chain mismatch')
            obj = json.loads(payload)
            if canonical(obj) != payload or not isinstance(obj, dict):
                raise ValueError('invalid journal payload')
            previous = h
            yield obj
        if self.db.execute('SELECT id,seq,hash FROM head').fetchall() != [(1,seq,previous)]:
            raise ValueError('journal head mismatch')
        self.seq, self.hash = seq, previous

    def append(self, obj):
        payload = canonical(obj)
        seq = self.seq+1
        h = digest(self.hash, seq, payload)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if self.db.execute('SELECT id,seq,hash FROM head').fetchall() != [(1,self.seq,self.hash)]:
                raise ValueError('journal head changed')
            self.db.execute('INSERT INTO events VALUES (?,?,?)',(seq,payload,h))
            self.db.execute('UPDATE head SET seq=?,hash=? WHERE id=1',(seq,h))
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            raise
        self.seq, self.hash = seq, h

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.owner is not None:
            self.owner.close()
            self.owner = None


def dispatch(oms, event):
    op, args = event['op'], event['args']
    if set(event) != {'op','args'} or not isinstance(args,list):
        raise RuntimeError('invalid journal event schema')
    if op == 'market':
        return oms.market(MarketSnapshot(**args[0]), *args[1:])
    if op == 'submit':
        data = dict(args[0]); data['side'] = Side(data['side'])
        return oms.submit(OrderIntent(**data), *args[1:])
    if op == 'apply':
        data = dict(args[0]); data['kind'] = Kind(data['kind'])
        return oms.apply(Report(**data))
    if op in ('watchdog','cancel','timeout','halt','resolve_mock_absent','recover_mock_cancel'):
        return getattr(oms,op)(*args)
    raise RuntimeError('unknown journal operation')


class DurableOMS:
    """OMS-compatible single-threaded wrapper. Persist intent before send.

    Only public methods below may mutate OMS. A failed journal write poisons
    this wrapper and blocks further commands; restart and venue reconciliation
    are required. Every recovery latches a new-risk halt even on clean replay.
    """
    def __init__(self, journal, oms):
        self._journal, self._oms = journal, oms
        self._poisoned = False

    @classmethod
    def create(cls, path, session_id, cash_units, limits=Limits()):
        oms = OMS(session_id,cash_units,limits)
        j = Journal(path,create=True)
        try:
            j.append({'op':'init','version':VERSION,'session_id':session_id,'cash_units':cash_units,'limits':asdict(limits)})
            return cls(j,oms)
        except BaseException:
            j.close(); raise

    @classmethod
    def recover(cls,path):
        j = Journal(path)
        try:
            events = j.read()
            init = next(events,None)
            if not init or set(init)!={'op','version','session_id','cash_units','limits'} or init['op']!='init' or type(init['version']) is not int or init['version']!=VERSION:
                raise ValueError('unsupported journal genesis')
            oms = OMS(init['session_id'],init['cash_units'],Limits(**init['limits']))
            for event in events:
                # Replaying a rejected intent or invalid authoritative report
                # repeats its deterministic validation and any latched halt.
                try:
                    dispatch(oms,event)
                except ValueError:
                    pass
            out = cls(j,oms)
            out.halt('restart_reconciliation_required')
            return out
        except BaseException:
            j.close(); raise

    def _call(self,op,*args):
        if self._poisoned or self._journal.db is None:
            raise RuntimeError('journal unavailable; stop transport and recover')
        event = {'op':op,'args':list(args)}
        try:
            self._journal.append(event)
        except BaseException:
            self._poisoned = True
            self._oms.halt('journal_write_failure')
            raise
        try:
            return dispatch(self._oms,event)
        except ValueError:
            raise
        except BaseException:
            self._poisoned = True
            self._oms.halt('journal_dispatch_failure')
            raise

    def _invalid(self,reason):
        self.halt(reason)
        raise ValueError(reason)

    def market(self,snapshot,received_ns,now_ns):
        if not isinstance(snapshot,MarketSnapshot) or type(received_ns) is not int or type(now_ns) is not int:
            return self._invalid('invalid_market')
        return self._call('market',asdict(snapshot),received_ns,now_ns)

    def submit(self,intent,now_ns):
        if not isinstance(intent,OrderIntent) or type(now_ns) is not int:
            return self._invalid('invalid_intent_or_clock')
        return self._call('submit',asdict(intent),now_ns)

    def apply(self,report):
        if not isinstance(report,Report):
            return self._invalid('invalid_report')
        return self._call('apply',asdict(report))

    def watchdog(self,now_ns):
        if type(now_ns) is not int:
            return self._invalid('invalid_clock')
        return self._call('watchdog',now_ns)

    def cancel(self,client_id):
        if not isinstance(client_id,str):
            return self._invalid('invalid_client_id')
        return self._call('cancel',client_id)

    def timeout(self,client_id):
        if not isinstance(client_id,str):
            return self._invalid('invalid_client_id')
        return self._call('timeout',client_id)

    def resolve_mock_absent(self,client_id,proof_ns,report_count):
        return self._call('resolve_mock_absent',client_id,proof_ns,report_count)

    def recover_mock_cancel(self,client_id,venue_id,cumulative,proof_ns,report_count):
        return self._call('recover_mock_cancel',client_id,venue_id,cumulative,proof_ns,report_count)

    def halt(self,reason):
        if not isinstance(reason,str) or not reason:
            raise ValueError('invalid halt reason')
        return self._call('halt',reason)

    @property
    def orders(self): return self._oms.orders
    @property
    def cash_units(self): return self._oms.cash_units
    @property
    def position(self): return self._oms.position
    @property
    def fees_units(self): return self._oms.fees_units
    @property
    def peak_equity_units(self): return self._oms.peak_equity_units
    @property
    def halt_reason(self): return self._oms.halt_reason
    @property
    def limits(self): return self._oms.limits
    @property
    def journal_head(self): return self._journal.seq,self._journal.hash
    def reservations(self): return self._oms.reservations()
    def close(self): self._journal.close()
    def __enter__(self): return self
    def __exit__(self,*exc): self.close()
