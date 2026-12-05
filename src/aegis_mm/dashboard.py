"""Generate offline, reproducible reviewer dashboard from engine results."""
import hashlib
import json
from pathlib import Path

from .evaluation import factory
from .matched import matched_factory
from .online import OnlineAdaptive
from .cost_aware import CostPolicy
from .ledger import FeeSchedule, MONEY_SCALE
from .market_tape import Regime, TapeConfig
from .simulator import SimulationConfig, Simulator
from .validation import build_validation
import os
from time import monotonic

STRATEGIES = ('fixed', 'inventory', 'aegis_cost', 'selective_edge', 'online_adaptive')


class Observer:
    """Read-only instrumentation. Never modifies strategy inputs or outputs."""
    def __init__(self, strategy):
        self.strategy = strategy
        self.observations = {}

    def quote(self, observation):
        proposals = self.strategy.quote(observation)
        m = observation.market
        self.observations[observation.step] = {
            'bid': m.best_bid, 'ask': m.best_ask,
            'bid_size': m.bid_size, 'ask_size': m.ask_size,
            'proposals': [[o.side.name, o.price_ticks, o.quantity] for o in proposals],
        }
        return proposals


def run_session(regime, strategy, steps=240, seed=42, fee=1):
    config = SimulationConfig(TapeConfig(steps, seed, regime), fees=FeeSchedule(fee, 1))
    if strategy == 'online_adaptive':
        policy = OnlineAdaptive(CostPolicy(maker_bps=fee))
    elif strategy == 'selective_edge':
        policy = matched_factory(strategy, fee)
    else:
        policy = factory(strategy, fee)
    observer = Observer(policy)
    result = Simulator(config).run(observer)
    return {'summary': {'pnl': result.final_pnl_units / MONEY_SCALE,
                        'drawdown': result.max_drawdown_units / MONEY_SCALE,
                        'volume': result.total_agent_volume,
                        'fees': result.fees_units / MONEY_SCALE,
                        'max_position': max(abs(r.position) for r in result.records),
                        'position_limit': config.position_limit,
                        'soft_limit': 10 if strategy == 'selective_edge' else config.position_limit,
                        'halt': result.halt_reason,
                        'rejections': result.total_rejected_orders},
            'records': [{'step': r.step, 'regime': r.regime, 'price': r.next_reference_ticks,
                         'position': r.position, 'pnl': r.pnl_units / MONEY_SCALE,
                         'drawdown': r.drawdown_units / MONEY_SCALE, 'volume': r.agent_volume,
                         'market_volume': r.market_volume, 'quotes': r.quoted_orders,
                         'rejected': r.rejected_orders, 'halt': r.halt_reason,
                         'fees': r.fees_units / MONEY_SCALE,
                         'markout': r.agent_markout_units / MONEY_SCALE,
                         'reasons': dict(r.risk_rejections),
                         'observation': observer.observations.get(r.step)} for r in result.records]}


def read_evidence(root):
    """Do not silently substitute smoke results or fabricated evidence."""
    specs = {'holdout': ('classification', 'summary', 'paired_comparisons', 'ablation_comparisons', 'fee_stress_summary', 'limitations'),
             'performance': ('classification', 'scale_cases', 'ratios', 'confirmation_summary', 'confirmation_paired', 'limitations', 'environment'),
             'historical_replay': ('model', 'datasets', 'selection', 'latency_ns', 'maker_bps'),
             'historical_cost_aware': ('model', 'datasets', 'selection', 'latency_ns', 'maker_bps'),
             'historical_edge_diagnostic': ('classification', 'model', 'runs'),
             'historical_matched': ('classification', 'model', 'runs'),
             'historical_quote_value': ('classification', 'model', 'runs', 'refresh_ns'),
             'historical_terminal_audit': ('classification', 'model', 'runs', 'refresh_ns'),
             'online_evaluation': ('classification', 'summary', 'paired', 'historical')}
    evidence = {}
    for name, fields in specs.items():
        path = root / 'results' / (name + '.json')
        if not path.exists():
            continue
        raw = path.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError(f'invalid report: {name}')
        if data.get('smoke') is True or 'smoke' in str(data.get('classification', '')).lower():
            raise ValueError(f'smoke report is not final evidence: {name}')
        evidence[name] = {k: data[k] for k in fields if k in data}
        evidence[name]['sha256'] = hashlib.sha256(raw).hexdigest()
    return evidence


def build_payload(root, steps=240, seed=42, fee=1):
    if type(steps) is not int or not 1 <= steps <= 1000:
        raise ValueError('steps must be 1..1000')
    if type(fee) is not int or not 0 <= fee <= 3:
        raise ValueError('fee must be 0..3 bps')
    payload = {'config': {'steps': steps, 'seed': seed, 'fee': fee},
            'sessions': {regime.value: {name: run_session(regime, name, steps, seed, fee)
                                       for name in STRATEGIES} for regime in Regime},
            'evidence': read_evidence(root)}
    payload['validation'] = build_validation(root, payload)
    return payload


def render_html(template, payload):
    # Script raw-text context: escape HTML-significant characters before embedding.
    encoded = json.dumps(payload, separators=(',', ':'), allow_nan=False).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    marker = '__AEGIS_PAYLOAD__'
    if template.count(marker) != 1:
        raise ValueError('invalid dashboard template')
    return template.replace(marker, encoded)


def generate(root, output, steps=240, seed=42, fee=1):
    payload = build_payload(root, steps, seed, fee)
    template = (root / 'web' / 'dashboard.html').read_text(encoding='utf-8')
    receipt = os.environ.get('AEGIS_SAMPLE_RECEIPT')
    if receipt:
        receipt = json.loads(receipt)
        elapsed = monotonic() - receipt['started']
        payload['validation']['execution'] = {'tests': receipt['tests'], 'test_seconds': receipt['test_seconds'], 'all_passed': receipt['all_passed'], 'elapsed_before_render': elapsed}
    html = render_html(template, payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix('.tmp')
    tmp.write_text(html, encoding='utf-8')
    tmp.replace(output)
    return payload
