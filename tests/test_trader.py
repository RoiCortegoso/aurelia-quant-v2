import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bot"))

import trader  # noqa: E402


def make_config():
    return {
        "fund_name": "Aurelia Quant II Test",
        "currency": "EUR",
        "initial_capital": 1000.0,
        "commission_per_trade": 1.0,
        "strategy": {
            "min_order_eur": 140.0,
            "target_position_eur": 195.0,
            "max_position_weight_pct": 24.0,
            "max_open_positions": 5,
            "max_per_sector": 1,
            "allow_add_to_existing": False,
            "max_trades_per_run": 2,
            "max_annualized_vol_pct": 42.0,
            "min_rsi": 38.0,
            "max_rsi": 66.0,
            "min_trend_r2": 0.35,
            "min_alpha_score": 0.45,
            "atr_trailing_multiplier": 2.8,
            "min_trailing_stop_pct": 5.0,
            "hard_stop_loss_pct": 8.5,
            "min_hold_hours_for_signal_exit": 72,
            "rebuy_cooldown_hours": 168,
            "safe_haven_tickers": ["GLD", "IEF", "SHY"],
        },
    }


def make_metric(ticker, sector, price=100.0, alpha=0.72, eligible=True, safe_haven=False):
    return {
        "ticker": ticker,
        "name": f"{ticker} Corp",
        "sector": sector,
        "region": "US",
        "currency": "USD",
        "native_price": price * 1.08,
        "price_eur": price,
        "change_1d_pct": 1.0,
        "ret_1m": 5.0,
        "ret_3m": 15.0,
        "ret_6m": 25.0,
        "rel_strength_spy": 8.0,
        "sma_20": price * 0.97,
        "sma_50": price * 0.93,
        "sma_200": price * 0.85,
        "vol_20d": 20.0,
        "vol_60d": 20.0,
        "atr_14_pct": 2.0,
        "rsi_14": 52.0,
        "trend_r2": 0.80,
        "ann_slope": 40.0,
        "alpha_score": alpha,
        "eligible": eligible,
        "eligible_safe_haven": safe_haven,
        "is_safe_haven": safe_haven,
        "above_sma50": True,
        "above_sma200": True,
    }


class TestAureliaQuantII(unittest.TestCase):
    def test_enforces_one_per_sector_and_no_double_buy(self):
        cfg = make_config()
        now_iso = "2026-12-08T16:00:00Z"  # Tuesday US market open
        p = trader.init_portfolio(cfg, now_iso, 1000)
        h = trader.init_history(1000.0, now_iso)
        macro = {"regime": "BULL", "exposure_cap_pct": 96.0, "vix": 15.0}

        # Both V and MA are Financials -> must buy only V (higher alpha) + NVDA (IT)
        metrics = {
            "V": make_metric("V", "Financials", 200.0, alpha=0.80),
            "MA": make_metric("MA", "Financials", 300.0, alpha=0.78),
            "NVDA": make_metric("NVDA", "Information Technology", 120.0, alpha=0.75),
        }
        trades = trader.execute_trading_cycle(p, h, metrics, macro, cfg, now_iso)
        tickers = [t["ticker"] for t in trades]
        self.assertEqual(tickers, ["V", "NVDA"])
        self.assertEqual(p["total_commissions"], 2.0)

        # Running again 10 minutes later must NOT double-buy V or MA
        trades2 = trader.execute_trading_cycle(p, h, metrics, macro, cfg, "2026-12-08T16:10:00Z")
        self.assertEqual(len(trades2), 0)

    def test_atr_trailing_stop_ratchets_up_and_protects_profit(self):
        cfg = make_config()
        now_iso = "2026-12-08T16:00:00Z"
        p = trader.init_portfolio(cfg, now_iso, 1000)
        p["cash"] = 800.0
        p["positions"] = [
            {
                "ticker": "MSFT",
                "name": "Microsoft",
                "sector": "Information Technology",
                "region": "US",
                "currency": "USD",
                "quantity": 2.0,
                "avg_buy_price": 100.0,
                "current_price": 100.0,
                "native_price": 108.0,
                "peak_price": 130.0,
                "atr_14_pct": 2.0,
                "trailing_stop_price": 122.72,  # 130 * (1 - 0.056)
                "market_value": 200.0,
                "cost_basis": 200.0,
                "unrealized_pnl_eur": 0.0,
                "unrealized_pnl_pct": 0.0,
                "weight_pct": 20.0,
                "opened_at": "2026-12-01T15:00:00Z",
            }
        ]
        h = trader.init_history(1000.0, now_iso)
        macro = {"regime": "BULL", "exposure_cap_pct": 96.0, "vix": 16.0}

        # Price drops from 130 peak to 121 -> triggers ATR trailing stop while locking in +20% profit!
        metrics = {"MSFT": make_metric("MSFT", "Information Technology", price=121.0, alpha=0.2, eligible=False)}
        trades = trader.execute_trading_cycle(p, h, metrics, macro, cfg, now_iso)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["type"], "VENTA")
        self.assertIn("ATR Trailing Stop", trades[0]["reason"])
        # 2 * 121 = 242 - 1 commission = 241 vs 200 cost => +41 EUR profit
        self.assertAlmostEqual(trades[0]["realized_pnl_eur"], 41.0, places=2)
        self.assertEqual(p["winning_trades"], 1)

    def test_bear_regime_buys_only_safe_havens(self):
        cfg = make_config()
        now_iso = "2026-12-08T16:00:00Z"
        p = trader.init_portfolio(cfg, now_iso, 1000)
        h = trader.init_history(1000.0, now_iso)
        macro = {"regime": "BEAR", "exposure_cap_pct": 45.0, "vix": 31.0}

        metrics = {
            "NVDA": make_metric("NVDA", "Information Technology", 120.0, alpha=0.85, eligible=True, safe_haven=False),
            "GLD": make_metric("GLD", "Safe Haven", 220.0, alpha=0.55, eligible=False, safe_haven=True),
        }
        trades = trader.execute_trading_cycle(p, h, metrics, macro, cfg, now_iso)
        self.assertEqual([t["ticker"] for t in trades], ["GLD"])

    def test_news_veto_blocks_buy_even_with_high_alpha(self):
        cfg = make_config()
        now_iso = "2026-12-08T16:00:00Z"
        p = trader.init_portfolio(cfg, now_iso, 1000)
        h = trader.init_history(1000.0, now_iso)
        macro = {"regime": "BULL", "exposure_cap_pct": 96.0, "vix": 15.0}

        metrics = {
            "NVDA": make_metric("NVDA", "Information Technology", 120.0, alpha=0.90),
            "LLY": make_metric("LLY", "Health Care", 300.0, alpha=0.70),
        }
        news_intel = {
            "ticker_sentiment": {"NVDA": -0.75, "LLY": 0.45},
            "sector_sentiment": {},
            "ticker_vetoes": {"NVDA": "Breaking: SEC investigation and profit warning"},
            "macro_shock_active": False,
        }
        trades = trader.execute_trading_cycle(p, h, metrics, macro, cfg, now_iso, news_intel=news_intel)
        # NVDA must be vetoed; LLY bought instead
        self.assertEqual([t["ticker"] for t in trades], ["LLY"])


if __name__ == "__main__":
    unittest.main()
