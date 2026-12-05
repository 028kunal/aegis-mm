"""Development-only comparison: do not use these seeds as holdout evidence."""
from aegis_mm.ledger import MONEY_SCALE
from aegis_mm.market_tape import Regime, TapeConfig
from aegis_mm.simulator import FixedSpread, SimulationConfig, Simulator
from aegis_mm.strategy import AdaptiveMarketMaker, InventoryAware


def main():
    print('Scenario | Strategy | Mean PnL (tick-lots) | Mean max DD | Mean volume')
    for regime in Regime:
        for cls in (FixedSpread, InventoryAware, AdaptiveMarketMaker):
            results = [Simulator(SimulationConfig(TapeConfig(600, seed, regime))).run(cls())
                       for seed in (4, 17)]
            pnl = sum(r.final_pnl_units for r in results)/len(results)/MONEY_SCALE
            dd = sum(r.max_drawdown_units for r in results)/len(results)/MONEY_SCALE
            vol = sum(r.total_agent_volume for r in results)/len(results)
            print(f'{regime.value:12} | {cls.__name__:19} | {pnl:12.1f} | {dd:12.1f} | {vol:8.1f}')


if __name__ == '__main__':
    main()
