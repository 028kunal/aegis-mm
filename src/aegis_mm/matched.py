"""Matched risk-budget controls for the experimental selective-edge strategy."""
from dataclasses import replace
from .cost_aware import CostAware, CostPolicy, AegisCostAware
from .edge_strategy import SelectiveEdge
from .simulator import FixedSpread
from .strategy import StrategyConfig, InventoryAware

NAMES = ('small_fixed', 'small_inventory', 'small_adaptive', 'selective_edge')


def matched_factory(name, fee, collar=100):
    policy = CostPolicy(maker_bps=fee, price_collar_ticks=collar,
                        allow_reducing_exception=False)
    cfg = StrategyConfig(position_limit=10, size=2, max_order_size=2)
    if name == 'small_fixed':
        return CostAware(FixedSpread(size=2, position_limit=10), policy)
    if name == 'small_inventory':
        return CostAware(InventoryAware(cfg), policy)
    if name == 'small_adaptive':
        return AegisCostAware(policy, cfg)
    if name == 'selective_edge':
        return SelectiveEdge(policy, size=2, soft_limit=10)
    raise ValueError('unknown matched strategy')


def matched_config(config):
    return replace(config, position_limit=10, max_order_size=2)


def normalized(pnl, volume):
    """Return None when no execution; a zero-volume run is not a success."""
    return pnl / volume if volume else None
