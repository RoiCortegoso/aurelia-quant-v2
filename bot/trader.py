#!/usr/bin/env python3
"""Aurelia Quant II — Institutional Multi-Factor Autonomous Fund Engine.

Scans 1,000 global liquid assets (S&P 500, S&P 400, Europe, IBEX 35, Global ETFs,
International ADRs, Safe Havens, and 24/7 Crypto EUR), detects macro market regime
(SPY vs SMA50/200 & VIX), scores risk-adjusted momentum + R^2 trend smoothness +
relative strength + pullback timing, and executes strict commission-aware orders
(1.00 EUR fixed fee) with dynamic ATR Chandelier trailing stops and 1-per-sector
diversification.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import math
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from news_engine import gather_realtime_intelligence

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("aurelia_v2")

ROOT_DIR = Path(__file__).resolve().parent.parent
BOT_DIR = ROOT_DIR / "bot"
DATA_DIR = ROOT_DIR / "data"
CONFIG_PATH = BOT_DIR / "config.json"
UNIVERSE_PATH = BOT_DIR / "universe.json"
PORTFOLIO_PATH = DATA_DIR / "portfolio.json"
HISTORY_PATH = DATA_DIR / "history.json"
NEWS_PATH = DATA_DIR / "news.json"

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; AureliaQuantII/2.0; +https://github.com/features/actions)"
}

EU_SUFFIXES = (".MC", ".DE", ".PA", ".AS", ".MI", ".L", ".SW")

KRAKEN_PAIR_MAP = {
    "BTC-EUR": ("XBTEUR", "XXBTZEUR"),
    "ETH-EUR": ("ETHEUR", "XETHZEUR"),
    "SOL-EUR": ("SOLEUR", "SOLEUR"),
    "XRP-EUR": ("XRPEUR", "XXRPZEUR"),
    "ADA-EUR": ("ADAEUR", "ADAEUR"),
    "LINK-EUR": ("LINKEUR", "LINKEUR"),
    "AVAX-EUR": ("AVAXEUR", "AVAXEUR"),
    "DOT-EUR": ("DOTEUR", "DOTEUR"),
    "LTC-EUR": ("LTCEUR", "XLTCZEUR"),
    "ATOM-EUR": ("ATOMEUR", "ATOMEUR"),
}

POSITIVE_WORDS = {
    "surge", "surges", "surged", "rally", "rallies", "gain", "gains", "beat",
    "beats", "record", "growth", "upgrade", "upgraded", "bullish", "profit",
    "profits", "strong", "boost", "outperform", "rebound", "jump", "soar",
    "expand", "expansion", "dividend", "breakthrough", "recovery", "momentum",
    "sube", "suben", "alcista", "récord", "beneficio", "beneficios", "crecimiento",
    "supera", "mejora", "rebote", "fuerte", "máximos", "repunte", "impulso",
}

NEGATIVE_WORDS = {
    "plunge", "plunges", "crash", "crashes", "drop", "drops", "fall", "falls",
    "miss", "misses", "loss", "losses", "downgrade", "downgraded", "bearish",
    "recession", "inflation", "layoffs", "cuts", "slump", "weak", "selloff",
    "sell-off", "decline", "risk", "warning", "warns", "lawsuit", "tariff",
    "tariffs", "deficit", "volatility", "tumble", "sink", "fear", "default",
    "crisis", "cae", "caen", "caída", "bajista", "pérdida", "recesión",
    "desplome", "despidos", "recorte", "débil", "riesgo", "alerta", "aranceles",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("No se pudo leer %s: %s", path, exc)
        return None


def save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


def init_portfolio(config: dict[str, Any], now_iso: str, universe_count: int = 1000) -> dict[str, Any]:
    initial_capital = round(float(config.get("initial_capital", 1000.0)), 2)
    commission = round(float(config.get("commission_per_trade", 1.0)), 2)
    return {
        "fund_name": config.get("fund_name", "Aurelia Quant II"),
        "currency": config.get("currency", "EUR"),
        "initial_capital": initial_capital,
        "commission_per_trade": commission,
        "cash": initial_capital,
        "positions_value": 0.0,
        "total_value": initial_capital,
        "total_return_eur": 0.0,
        "total_return_pct": 0.0,
        "total_commissions": 0.0,
        "total_trades": 0,
        "winning_trades": 0,
        "losing_trades": 0,
        "eur_usd_rate": 1.08,
        "universe_count": universe_count,
        "scanned_count": 0,
        "eligible_count": 0,
        "macro_regime": {
            "regime": "BULL",
            "spy_price": 0.0,
            "spy_above_sma50": True,
            "spy_above_sma200": True,
            "spy_ret_3m": 0.0,
            "vix": 16.0,
            "exposure_cap_pct": 96.0,
            "description": "Inicializado — pendiente de primera evaluación macro.",
        },
        "last_updated": now_iso,
        "last_run_status": "INITIALIZED",
        "last_run_summary": f"Cartera institucional inicializada con {initial_capital:,.2f} € en efectivo. Universo: {universe_count} activos globales.",
        "positions": [],
        "top_screener": [],
    }


def init_history(initial_capital: float, now_iso: str) -> dict[str, Any]:
    return {
        "snapshots": [
            {
                "timestamp": now_iso,
                "total_value": round(initial_capital, 2),
                "cash": round(initial_capital, 2),
                "positions_value": 0.0,
                "benchmark_value": round(initial_capital, 2),
                "return_pct": 0.0,
                "regime": "BULL",
            }
        ],
        "trades": [],
    }


def is_asset_market_open(ticker: str, sector: str, now_dt: datetime) -> bool:
    t = ticker.upper()
    if sector.lower() == "crypto" or t.endswith("-EUR") or t.endswith("-USD"):
        return True
    if now_dt.weekday() >= 5:
        return False
    minutes_utc = now_dt.hour * 60 + now_dt.minute
    if any(t.endswith(sfx) for sfx in EU_SUFFIXES):
        return 7 * 60 <= minutes_utc <= 17 * 60
    return 13 * 60 <= minutes_utc <= 21 * 60 + 15


def active_markets_label(now_dt: datetime) -> str:
    active = ["Cripto 24/7"]
    if now_dt.weekday() < 5:
        m = now_dt.hour * 60 + now_dt.minute
        if 7 * 60 <= m <= 17 * 60:
            active.append("Europa")
        if 13 * 60 <= m <= 21 * 60 + 15:
            active.append("EEUU")
    return ", ".join(active)


def fetch_eur_usd_rate(fallback: float = 1.08) -> float:
    try:
        hist = yf.Ticker("EURUSD=X").history(period="5d", interval="1h")
        if hist is not None and not hist.empty and "Close" in hist:
            val = float(hist["Close"].dropna().iloc[-1])
            if 0.5 < val < 2.5:
                return round(val, 4)
    except Exception as exc:
        logger.warning("EUR/USD fallback %.4f (%s)", fallback, exc)
    return fallback


def fetch_macro_regime(config: dict[str, Any]) -> dict[str, Any]:
    """Detect macro market regime using SPY (SMA50/SMA200) and ^VIX."""
    caps = config["strategy"].get("regime_exposure_caps", {"BULL": 0.96, "CAUTIOUS": 0.65, "BEAR": 0.45})
    regime = "BULL"
    spy_price = 0.0
    spy_above_50 = True
    spy_above_200 = True
    spy_ret_3m = 0.0
    vix_val = 18.0

    try:
        spy_hist = yf.Ticker("SPY").history(period="1y", interval="1d", auto_adjust=True)
        if spy_hist is not None and len(spy_hist) >= 65:
            closes = spy_hist["Close"].dropna()
            spy_price = float(closes.iloc[-1])
            sma50 = float(closes.tail(50).mean())
            sma200 = float(closes.tail(200).mean()) if len(closes) >= 200 else float(closes.mean())
            spy_above_50 = spy_price >= sma50
            spy_above_200 = spy_price >= sma200
            ref_63 = float(closes.iloc[-64]) if len(closes) >= 64 else float(closes.iloc[0])
            spy_ret_3m = ((spy_price - ref_63) / ref_63) * 100.0 if ref_63 > 0 else 0.0
    except Exception as exc:
        logger.warning("Error descargando SPY para régimen macro: %s", exc)

    try:
        vix_hist = yf.Ticker("^VIX").history(period="5d", interval="1d")
        if vix_hist is not None and not vix_hist.empty:
            vix_val = float(vix_hist["Close"].dropna().iloc[-1])
    except Exception as exc:
        logger.warning("Error descargando ^VIX: %s", exc)

    if not spy_above_200 or vix_val >= 28.0:
        regime = "BEAR"
        desc = f"Régimen DEFENSIVO (BEAR): SPY {'<' if not spy_above_200 else '>'} SMA200, VIX {vix_val:.1f}. Prioridad a activos refugio (Oro/Bonos) y liquidez."
    elif not spy_above_50 or vix_val >= 22.0:
        regime = "CAUTIOUS"
        desc = f"Régimen CAUTELOSO: SPY > SMA200 pero {'< SMA50' if not spy_above_50 else 'VIX elevado'} (VIX {vix_val:.1f}). Exposición máx. {caps['CAUTIOUS']*100:.0f}%."
    else:
        regime = "BULL"
        desc = f"Régimen ALCISTA (BULL): SPY > SMA50 y SMA200, VIX {vix_val:.1f}. Exposición plena hasta {caps['BULL']*100:.0f}% en líderes globales."

    logger.info("Macro Regime: %s | SPY=%.2f (3m: %+.2f%%) | VIX=%.2f", regime, spy_price, spy_ret_3m, vix_val)
    return {
        "regime": regime,
        "spy_price": round(spy_price, 2),
        "spy_above_sma50": spy_above_50,
        "spy_above_sma200": spy_above_200,
        "spy_ret_3m": round(spy_ret_3m, 2),
        "vix": round(vix_val, 2),
        "exposure_cap_pct": round(float(caps.get(regime, 0.90)) * 100.0, 1),
        "description": desc,
    }


def compute_rsi(closes: pd.Series, period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    delta = closes.diff().dropna()
    gains = delta.clip(lower=0.0)
    losses = -delta.clip(upper=0.0)
    avg_gain = gains.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().iloc[-1]
    avg_loss = losses.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return float(100.0 - (100.0 / (1.0 + rs)))


def compute_trend_r2(closes: pd.Series, window: int = 90) -> tuple[float, float]:
    """Compute Clenow-style log-price linear regression R^2 and annualized slope."""
    tail = closes.tail(window).dropna()
    if len(tail) < 30 or (tail <= 0).any():
        return 0.0, 0.0
    y = np.log(tail.values.astype(float))
    x = np.arange(len(y), dtype=float)
    x_mean = x.mean()
    y_mean = y.mean()
    ss_xx = np.sum((x - x_mean) ** 2)
    ss_yy = np.sum((y - y_mean) ** 2)
    if ss_xx <= 0 or ss_yy <= 0:
        return 0.0, 0.0
    slope = np.sum((x - x_mean) * (y - y_mean)) / ss_xx
    r = np.sum((x - x_mean) * (y - y_mean)) / math.sqrt(ss_xx * ss_yy)
    r2 = float(r * r)
    ann_slope = float((math.exp(slope * 252) - 1.0) * 100.0)
    signed_r2 = r2 if slope > 0 else -r2
    return round(signed_r2, 4), round(ann_slope, 2)


def compute_atr_pct(highs: pd.Series, lows: pd.Series, closes: pd.Series, period: int = 14) -> float:
    if len(closes) < period + 2:
        return 2.0
    prev_close = closes.shift(1)
    tr = pd.concat(
        [
            (highs - lows).abs(),
            (highs - prev_close).abs(),
            (lows - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = float(tr.tail(period).mean())
    last_close = float(closes.iloc[-1])
    if last_close <= 0 or np.isnan(atr):
        return 2.0
    return round((atr / last_close) * 100.0, 3)


def _extract_ohlc(batch_df: Any, ticker: str, single: bool) -> pd.DataFrame | None:
    if batch_df is None or getattr(batch_df, "empty", True):
        return None
    try:
        if single:
            return batch_df.dropna(subset=["Close"]) if "Close" in batch_df else None
        if isinstance(batch_df.columns, pd.MultiIndex):
            if ticker in batch_df.columns.get_level_values(0):
                sub = batch_df[ticker]
                if "Close" in sub:
                    return sub.dropna(subset=["Close"])
    except Exception:
        return None
    return None


def fetch_kraken_live_crypto_eur() -> dict[str, float]:
    live: dict[str, float] = {}
    pairs_param = ",".join(p[0] for p in KRAKEN_PAIR_MAP.values())
    try:
        resp = requests.get(
            f"https://api.kraken.com/0/public/Ticker?pair={pairs_param}",
            headers=HTTP_HEADERS,
            timeout=8,
        )
        resp.raise_for_status()
        result = resp.json().get("result", {})
        for ticker, (req_pair, resp_key) in KRAKEN_PAIR_MAP.items():
            entry = result.get(resp_key) or result.get(req_pair)
            if entry and entry.get("c"):
                val = float(entry["c"][0])
                if val > 0:
                    live[ticker] = val
    except Exception as exc:
        logger.warning("Kraken live fallback (%s)", exc)
    return live


def fetch_intraday_live_subset(tickers: list[str]) -> dict[str, float]:
    """Fetch 1m live pre/post-market prices for priority tickers (positions + top candidates)."""
    live: dict[str, float] = {}
    if not tickers:
        return live
    unique_tickers = list(dict.fromkeys(tickers))
    try:
        df = yf.download(
            tickers=unique_tickers,
            period="1d",
            interval="1m",
            prepost=True,
            group_by="ticker",
            threads=True,
            progress=False,
            auto_adjust=True,
        )
        single = len(unique_tickers) == 1
        for t in unique_tickers:
            sub = _extract_ohlc(df, t, single)
            if sub is not None and len(sub) > 0:
                val = float(sub["Close"].iloc[-1])
                if val > 0 and not np.isnan(val):
                    live[t] = val
    except Exception as exc:
        logger.warning("Intraday 1m subset warning (%s)", exc)
    return live


def scan_universe(
    universe: list[dict[str, Any]],
    eur_usd_rate: float,
    spy_ret_3m: float,
    config: dict[str, Any],
    priority_tickers: list[str],
) -> dict[str, dict[str, Any]]:
    """Scan all 1,000 assets in fast parallel batches and compute institutional alpha factors."""
    strategy = config["strategy"]
    weights = strategy.get("factor_weights", {})
    w_mom = float(weights.get("risk_adj_momentum", 0.40))
    w_r2 = float(weights.get("trend_smoothness", 0.25))
    w_rs = float(weights.get("relative_strength", 0.20))
    w_tim = float(weights.get("entry_timing", 0.15))

    max_vol = float(strategy.get("max_annualized_vol_pct", 42.0))
    min_rsi = float(strategy.get("min_rsi", 38.0))
    max_rsi = float(strategy.get("max_rsi", 66.0))
    min_r2 = float(strategy.get("min_trend_r2", 0.35))
    safe_havens = set(strategy.get("safe_haven_tickers", ["GLD", "IAU", "IEF", "SHY", "TLT"]))

    all_tickers = [a["ticker"] for a in universe]
    ohlc_map: dict[str, pd.DataFrame] = {}

    chunk_size = 100
    for i in range(0, len(all_tickers), chunk_size):
        chunk = all_tickers[i : i + chunk_size]
        single = len(chunk) == 1
        try:
            batch_df = yf.download(
                tickers=chunk,
                period="1y",
                interval="1d",
                group_by="ticker",
                threads=True,
                progress=False,
                auto_adjust=True,
            )
            for t in chunk:
                sub = _extract_ohlc(batch_df, t, single)
                if sub is not None and len(sub) >= 65:
                    ohlc_map[t] = sub
        except Exception as exc:
            logger.warning("Lote %d/%d falló: %s", i // chunk_size + 1, (len(all_tickers) + chunk_size - 1) // chunk_size, exc)

    logger.info("Universo descargado: %d / %d activos con histórico válido.", len(ohlc_map), len(universe))

    # Real-time crypto prices from Kraken
    kraken_live = fetch_kraken_live_crypto_eur()

    # First pass: compute institutional factors for all scanned assets
    metrics_map: dict[str, dict[str, Any]] = {}
    for asset in universe:
        ticker = asset["ticker"]
        sub = ohlc_map.get(ticker)
        if sub is None or len(sub) < 65:
            continue

        closes = sub["Close"].copy()
        if ticker in kraken_live:
            closes.iloc[-1] = kraken_live[ticker]

        native_price = float(closes.iloc[-1])
        if native_price <= 0 or np.isnan(native_price):
            continue

        currency = asset.get("currency", "EUR").upper()
        price_eur = native_price / eur_usd_rate if currency == "USD" else native_price
        if price_eur <= 0 or np.isnan(price_eur):
            continue

        prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else native_price
        change_1d_pct = ((native_price - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

        ref_21 = float(closes.iloc[-22]) if len(closes) >= 22 else prev_close
        ref_63 = float(closes.iloc[-64]) if len(closes) >= 64 else float(closes.iloc[0])
        ref_126 = float(closes.iloc[-127]) if len(closes) >= 127 else ref_63

        ret_1m = ((native_price - ref_21) / ref_21) * 100.0 if ref_21 > 0 else 0.0
        ret_3m = ((native_price - ref_63) / ref_63) * 100.0 if ref_63 > 0 else 0.0
        ret_6m = ((native_price - ref_126) / ref_126) * 100.0 if ref_126 > 0 else 0.0

        sma_20 = float(closes.tail(20).mean())
        sma_50 = float(closes.tail(50).mean())
        sma_200 = float(closes.tail(200).mean()) if len(closes) >= 200 else float(closes.mean())

        rets = closes.pct_change().dropna()
        vol_20d = float(rets.tail(20).std() * math.sqrt(252) * 100.0) if len(rets) >= 15 else 25.0
        vol_60d = float(rets.tail(60).std() * math.sqrt(252) * 100.0) if len(rets) >= 30 else vol_20d

        highs = sub["High"] if "High" in sub else closes
        lows = sub["Low"] if "Low" in sub else closes
        atr_14_pct = compute_atr_pct(highs, lows, closes, 14)
        rsi_14 = compute_rsi(closes, 14)
        trend_r2, ann_slope = compute_trend_r2(closes, 90)
        rel_strength = ret_3m - spy_ret_3m

        # Factor 1: Risk-Adjusted Momentum (Sharpe-like blended 1M/3M/6M return / vol)
        blended_ret = 0.35 * ret_1m + 0.45 * ret_3m + 0.20 * ret_6m
        ram_raw = blended_ret / max(vol_60d, 12.0)
        f_mom = max(-1.0, min(1.0, ram_raw / 1.2))

        # Factor 2: Trend Smoothness (signed R^2 in [-1, 1])
        f_r2 = max(-1.0, min(1.0, trend_r2))

        # Factor 3: Relative Strength vs SPY
        f_rs = max(-1.0, min(1.0, rel_strength / 18.0))

        # Factor 4: Entry Timing (prefer healthy uptrend pullbacks, penalize overbought)
        dist_sma20_pct = ((native_price - sma_20) / sma_20) * 100.0 if sma_20 > 0 else 0.0
        if 42.0 <= rsi_14 <= 56.0 and -1.0 <= dist_sma20_pct <= 4.5:
            f_tim = 0.85
        elif 38.0 <= rsi_14 <= 64.0 and dist_sma20_pct <= 7.0:
            f_tim = 0.45
        elif rsi_14 > 70.0 or dist_sma20_pct > 10.0:
            f_tim = -0.60
        else:
            f_tim = 0.0

        alpha_score = round(
            max(-1.0, min(1.0, w_mom * f_mom + w_r2 * f_r2 + w_rs * f_rs + w_tim * f_tim)),
            3,
        )

        is_safe_haven = ticker in safe_havens
        is_golden_trend = native_price > sma_50 and sma_50 > sma_200
        eligible = (
            is_golden_trend
            and ret_3m > 2.0
            and ret_6m > 0.0
            and rel_strength > 0.0
            and vol_20d <= max_vol
            and min_rsi <= rsi_14 <= max_rsi
            and trend_r2 >= min_r2
        )
        if is_safe_haven and native_price > sma_50 and rsi_14 <= 68.0:
            # Safe havens have relaxed relative strength rule for BEAR defense
            eligible_safe_haven = True
        else:
            eligible_safe_haven = False

        metrics_map[ticker] = {
            "ticker": ticker,
            "name": asset["name"],
            "sector": asset.get("sector", "Diversified"),
            "region": asset.get("region", "Global"),
            "currency": currency,
            "native_price": round(native_price, 4),
            "price_eur": round(price_eur, 4),
            "change_1d_pct": round(change_1d_pct, 2),
            "ret_1m": round(ret_1m, 2),
            "ret_3m": round(ret_3m, 2),
            "ret_6m": round(ret_6m, 2),
            "rel_strength_spy": round(rel_strength, 2),
            "sma_20": round(sma_20, 4),
            "sma_50": round(sma_50, 4),
            "sma_200": round(sma_200, 4),
            "vol_20d": round(vol_20d, 2),
            "vol_60d": round(vol_60d, 2),
            "atr_14_pct": round(atr_14_pct, 2),
            "rsi_14": round(rsi_14, 2),
            "trend_r2": round(trend_r2, 3),
            "ann_slope": ann_slope,
            "alpha_score": alpha_score,
            "eligible": eligible,
            "eligible_safe_haven": eligible_safe_haven,
            "is_safe_haven": is_safe_haven,
            "above_sma50": native_price > sma_50,
            "above_sma200": native_price > sma_200,
        }

    # Second pass: refresh live 1m intraday prices for open positions + top 20 candidates
    top_candidates = [
        m["ticker"]
        for m in sorted(metrics_map.values(), key=lambda x: x["alpha_score"], reverse=True)[:20]
    ]
    live_targets = [
        t for t in dict.fromkeys(priority_tickers + top_candidates)
        if t in metrics_map and t not in kraken_live
    ]
    intraday_live = fetch_intraday_live_subset(live_targets)
    for t, live_px in intraday_live.items():
        m = metrics_map[t]
        m["native_price"] = round(live_px, 4)
        m["price_eur"] = round(live_px / eur_usd_rate if m["currency"] == "USD" else live_px, 4)

    return metrics_map


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def score_text_sentiment(text: str) -> float:
    tokens = re.findall(r"[a-zA-ZáéíóúÁÉÍÓÚñÑüÜ-]+", text.lower())
    if not tokens:
        return 0.0
    pos = sum(1 for tok in tokens if tok in POSITIVE_WORDS)
    neg = sum(1 for tok in tokens if tok in NEGATIVE_WORDS)
    total = pos + neg
    if total == 0:
        return 0.0
    return round(max(-1.0, min(1.0, (pos - neg) / max(total, 2))), 3)


def sentiment_label(score: float) -> str:
    if score >= 0.15:
        return "Positivo"
    if score <= -0.15:
        return "Negativo"
    return "Neutral"


def parse_feed_date(entry: Any, fallback_iso: str) -> str:
    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except (TypeError, ValueError):
                pass
    return fallback_iso


def fetch_news(config: dict[str, Any], now_iso: str) -> dict[str, Any]:
    feeds = config.get("rss_feeds", [])
    max_items = int(config.get("max_news_items", 35))
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    sources_ok = 0

    for feed_cfg in feeds:
        try:
            resp = requests.get(feed_cfg["url"], headers=HTTP_HEADERS, timeout=10)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            sources_ok += 1
            for entry in parsed.entries[:12]:
                title = clean_text(entry.get("title"))
                if not title or title.lower() in seen:
                    continue
                seen.add(title.lower())
                summary = clean_text(entry.get("summary") or entry.get("description"))
                if len(summary) > 220:
                    summary = summary[:217].rstrip() + "..."
                score = score_text_sentiment(f"{title} {summary}")
                items.append(
                    {
                        "title": title,
                        "source": feed_cfg["name"],
                        "published": parse_feed_date(entry, now_iso),
                        "link": entry.get("link", ""),
                        "sentiment_score": score,
                        "sentiment_label": sentiment_label(score),
                        "summary": summary,
                    }
                )
        except Exception as exc:
            logger.warning("Error RSS %s: %s", feed_cfg["name"], exc)

    items.sort(key=lambda x: x["published"], reverse=True)
    items = items[:max_items]
    overall = round(float(np.mean([i["sentiment_score"] for i in items])), 3) if items else 0.0
    return {
        "last_updated": now_iso,
        "overall_sentiment": overall,
        "overall_sentiment_label": sentiment_label(overall),
        "sources_checked": sources_ok,
        "items": items,
    }


def compute_trailing_stop_price(
    entry_price: float,
    peak_price: float,
    atr_pct: float,
    strategy: dict[str, Any],
    tightened: bool = False,
) -> float:
    mult = float(
        strategy.get("crisis_atr_trailing_multiplier", 1.6)
        if tightened
        else strategy.get("atr_trailing_multiplier", 2.8)
    )
    min_trail_pct = float(
        strategy.get("min_trailing_stop_pct", 5.0) * (0.6 if tightened else 1.0)
    )
    hard_stop_pct = float(strategy.get("hard_stop_loss_pct", 8.5))

    trail_dist_pct = max(min_trail_pct, min(hard_stop_pct, atr_pct * mult))
    chandelier_stop = peak_price * (1.0 - trail_dist_pct / 100.0)
    hard_floor = entry_price * (1.0 - hard_stop_pct / 100.0)
    return round(max(chandelier_stop, hard_floor), 4)


def update_positions_valuation(
    portfolio: dict[str, Any],
    metrics_map: dict[str, dict[str, Any]],
    strategy: dict[str, Any],
    news_vetoes: dict[str, str] | None = None,
) -> None:
    vetoes = news_vetoes or {}
    positions_value = 0.0
    for pos in portfolio["positions"]:
        ticker = pos["ticker"]
        m = metrics_map.get(ticker)
        if m:
            pos["current_price"] = round(m["price_eur"], 4)
            pos["native_price"] = round(m["native_price"], 4)
            pos["atr_14_pct"] = m["atr_14_pct"]
            pos["last_alpha_score"] = m["alpha_score"]

        qty = float(pos["quantity"])
        cur_price = float(pos["current_price"])
        avg_price = float(pos["avg_buy_price"])
        peak_price = max(float(pos.get("peak_price", avg_price)), cur_price)
        pos["peak_price"] = round(peak_price, 4)

        atr_pct = float(pos.get("atr_14_pct", 2.0))
        prev_stop = float(pos.get("trailing_stop_price", 0.0))
        has_alert = ticker in vetoes
        pos["news_alert"] = vetoes.get(ticker)
        new_stop = compute_trailing_stop_price(avg_price, peak_price, atr_pct, strategy, tightened=has_alert)
        # Trailing stop only ratchets UP, never down
        pos["trailing_stop_price"] = round(max(prev_stop, new_stop), 4)

        market_value = round(qty * cur_price, 2)
        cost_basis = round(qty * avg_price, 2)
        pnl_eur = round(market_value - cost_basis, 2)
        pnl_pct = round(((cur_price - avg_price) / avg_price) * 100.0, 2) if avg_price > 0 else 0.0
        dist_stop_pct = (
            round(((cur_price - pos["trailing_stop_price"]) / cur_price) * 100.0, 2)
            if cur_price > 0
            else 0.0
        )

        pos["market_value"] = market_value
        pos["cost_basis"] = cost_basis
        pos["unrealized_pnl_eur"] = pnl_eur
        pos["unrealized_pnl_pct"] = pnl_pct
        pos["distance_to_stop_pct"] = dist_stop_pct
        positions_value += market_value

    positions_value = round(positions_value, 2)
    cash = round(float(portfolio["cash"]), 2)
    total_value = round(cash + positions_value, 2)
    initial_capital = float(portfolio["initial_capital"])

    portfolio["cash"] = cash
    portfolio["positions_value"] = positions_value
    portfolio["total_value"] = total_value
    portfolio["total_return_eur"] = round(total_value - initial_capital, 2)
    portfolio["total_return_pct"] = (
        round(((total_value - initial_capital) / initial_capital) * 100.0, 2)
        if initial_capital > 0
        else 0.0
    )

    for pos in portfolio["positions"]:
        pos["weight_pct"] = (
            round((pos["market_value"] / total_value) * 100.0, 2)
            if total_value > 0
            else 0.0
        )


def hours_since(ts_iso: str | None, now_dt: datetime) -> float:
    dt = parse_iso_utc(ts_iso)
    if dt is None:
        return 9999.0
    return (now_dt - dt).total_seconds() / 3600.0


def recently_sold(ticker: str, trades: list[dict[str, Any]], now_dt: datetime, cooldown_hours: float) -> bool:
    for tr in reversed(trades):
        if tr.get("ticker") == ticker and tr.get("type") == "VENTA":
            return hours_since(tr.get("timestamp"), now_dt) < cooldown_hours
    return False


def execute_trading_cycle(
    portfolio: dict[str, Any],
    history: dict[str, Any],
    metrics_map: dict[str, dict[str, Any]],
    macro_regime: dict[str, Any],
    config: dict[str, Any],
    now_iso: str,
    news_intel: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Execute institutional multi-factor + real-time news rules with strict 1 EUR commission control."""
    strategy = config["strategy"]
    commission = round(float(config.get("commission_per_trade", 1.0)), 2)
    min_order_eur = float(strategy.get("min_order_eur", 140.0))
    target_pos_eur = float(strategy.get("target_position_eur", 195.0))
    max_open_positions = int(strategy.get("max_open_positions", 5))
    max_per_sector = int(strategy.get("max_per_sector", 1))
    allow_add = bool(strategy.get("allow_add_to_existing", False))
    max_trades_per_run = int(strategy.get("max_trades_per_run", 2))
    min_alpha = float(strategy.get("min_alpha_score", 0.45))
    min_hold_hours = float(strategy.get("min_hold_hours_for_signal_exit", 72.0))
    rebuy_cooldown = float(strategy.get("rebuy_cooldown_hours", 168.0))
    safe_havens = set(strategy.get("safe_haven_tickers", ["GLD", "IAU", "IEF", "SHY", "TLT"]))
    max_news_adj = float(strategy.get("news_alpha_max_adjustment", 0.12))
    veto_thresh = float(strategy.get("news_veto_threshold", -0.35))
    macro_cut_pct = float(strategy.get("macro_shock_exposure_cut_pct", 15.0))

    intel = news_intel or {}
    ticker_sent = intel.get("ticker_sentiment", {})
    sector_sent = intel.get("sector_sentiment", {})
    ticker_vetoes = intel.get("ticker_vetoes", {})
    macro_shock = bool(intel.get("macro_shock_active", False))

    # Apply real-time news catalyst boost/penalty to alpha scores
    for tk, m in metrics_map.items():
        ts = ticker_sent.get(tk)
        ss = sector_sent.get(m.get("sector", ""))
        blended_news = 0.0
        if ts is not None and ss is not None:
            blended_news = 0.75 * ts + 0.25 * ss
        elif ts is not None:
            blended_news = ts
        elif ss is not None:
            blended_news = 0.5 * ss
        news_adj = round(max(-max_news_adj, min(max_news_adj, blended_news * max_news_adj)), 3)
        m["news_sentiment"] = round(blended_news, 3)
        m["news_veto"] = tk in ticker_vetoes or (ts is not None and ts <= veto_thresh)
        m["alpha_score"] = round(max(-1.0, min(1.0, float(m["alpha_score"]) + news_adj)), 3)

    regime = macro_regime.get("regime", "BULL")
    base_cap_pct = float(macro_regime.get("exposure_cap_pct", 96.0))
    effective_cap_pct = max(25.0, base_cap_pct - (macro_cut_pct if macro_shock else 0.0))
    exposure_cap = effective_cap_pct / 100.0
    now_dt = parse_iso_utc(now_iso) or datetime.now(timezone.utc)

    update_positions_valuation(portfolio, metrics_map, strategy, ticker_vetoes)

    executed_trades: list[dict[str, Any]] = []
    trades_count = len(history["trades"])

    # --- STEP 1: EXITS (ATR Chandelier Trailing Stop, Crisis News Tightening, BEAR Defense, Trend Breakdown) ---
    remaining_positions: list[dict[str, Any]] = []
    for pos in portfolio["positions"]:
        ticker = pos["ticker"]
        m = metrics_map.get(ticker)
        if not m or len(executed_trades) >= max_trades_per_run:
            remaining_positions.append(pos)
            continue

        if not is_asset_market_open(ticker, pos.get("sector", ""), now_dt):
            remaining_positions.append(pos)
            continue

        cur_price = float(m["price_eur"])
        trail_stop = float(pos.get("trailing_stop_price", 0.0))
        pnl_pct = float(pos["unrealized_pnl_pct"])
        held_hours = hours_since(pos.get("opened_at"), now_dt)
        is_safe = ticker in safe_havens
        news_alert = ticker_vetoes.get(ticker)

        sell_reason: str | None = None
        if cur_price <= trail_stop and trail_stop > 0:
            alert_note = f" [Stop ceñido por alerta: {news_alert[:75]}]" if news_alert else ""
            sell_reason = (
                f"ATR Trailing Stop activado ({cur_price:.2f} € <= stop {trail_stop:.2f} €, "
                f"máximo {pos['peak_price']:.2f} €, P&L {pnl_pct:+.2f}%): protección dinámica de capital/beneficios.{alert_note}"
            )
        elif regime == "BEAR" and not is_safe and not m["above_sma50"]:
            sell_reason = (
                f"Protección Macro BEAR (VIX {macro_regime['vix']:.1f}): cierre de activo de riesgo "
                f"bajo SMA50 para rotar a liquidez/refugio."
            )
        elif held_hours >= min_hold_hours and not m["above_sma50"] and m["alpha_score"] < 0.0:
            sell_reason = (
                f"Ruptura de tendencia tras {held_hours:.0f}h: precio < SMA50 y Alpha {m['alpha_score']:+.2f} "
                f"(R² {m['trend_r2']:+.2f}, RS vs SPY {m['rel_strength_spy']:+.1f}%)."
            )

        if sell_reason:
            qty = float(pos["quantity"])
            gross = round(qty * cur_price, 2)
            if gross <= commission:
                remaining_positions.append(pos)
                continue

            net_proceeds = round(gross - commission, 2)
            cost_basis = round(qty * float(pos["avg_buy_price"]), 2)
            realized_pnl_eur = round(net_proceeds - cost_basis, 2)
            realized_pnl_pct = round((realized_pnl_eur / cost_basis) * 100.0, 2) if cost_basis > 0 else 0.0

            portfolio["cash"] = round(float(portfolio["cash"]) + net_proceeds, 2)
            portfolio["total_commissions"] = round(float(portfolio["total_commissions"]) + commission, 2)
            portfolio["total_trades"] = int(portfolio["total_trades"]) + 1
            if realized_pnl_eur >= 0:
                portfolio["winning_trades"] = int(portfolio["winning_trades"]) + 1
            else:
                portfolio["losing_trades"] = int(portfolio["losing_trades"]) + 1

            trades_count += 1
            tr = {
                "id": f"AQ2-{trades_count:04d}",
                "timestamp": now_iso,
                "type": "VENTA",
                "ticker": ticker,
                "name": pos["name"],
                "sector": pos.get("sector", ""),
                "quantity": round(qty, 6),
                "price": round(cur_price, 4),
                "gross_amount": gross,
                "commission": commission,
                "net_cash_flow": net_proceeds,
                "realized_pnl_eur": realized_pnl_eur,
                "realized_pnl_pct": realized_pnl_pct,
                "reason": sell_reason,
                "score": m["alpha_score"],
            }
            history["trades"].append(tr)
            executed_trades.append(tr)
            logger.info("VENTA %s | bruto=%.2f € | P&L=%+.2f €", ticker, gross, realized_pnl_eur)
        else:
            remaining_positions.append(pos)

    portfolio["positions"] = remaining_positions
    update_positions_valuation(portfolio, metrics_map, strategy, ticker_vetoes)

    # --- STEP 2: ENTRIES (Single-Shot High-Conviction, Event-Risk News Veto, 1 Per Sector) ---
    if len(executed_trades) < max_trades_per_run:
        if regime == "BEAR":
            eligible_list = [
                m for m in metrics_map.values()
                if m["eligible_safe_haven"]
                and not m.get("news_veto", False)
                and is_asset_market_open(m["ticker"], m["sector"], now_dt)
            ]
        else:
            eligible_list = [
                m for m in metrics_map.values()
                if m["eligible"]
                and not m.get("news_veto", False)
                and m["alpha_score"] >= min_alpha
                and is_asset_market_open(m["ticker"], m["sector"], now_dt)
            ]

        eligible_list.sort(key=lambda x: x["alpha_score"], reverse=True)

        for cand in eligible_list:
            if len(executed_trades) >= max_trades_per_run:
                break
            if len(portfolio["positions"]) >= max_open_positions:
                break

            ticker = cand["ticker"]
            sector = cand["sector"]
            cash = float(portfolio["cash"])
            total_val = float(portfolio["total_value"])
            current_exposure = float(portfolio["positions_value"]) / total_val if total_val > 0 else 0.0

            if current_exposure >= exposure_cap - 0.03:
                break
            if cash < min_order_eur + commission:
                break
            if recently_sold(ticker, history["trades"], now_dt, rebuy_cooldown):
                continue

            existing = next((p for p in portfolio["positions"] if p["ticker"] == ticker), None)
            if existing is not None and not allow_add:
                continue

            sector_count = sum(1 for p in portfolio["positions"] if p.get("sector") == sector)
            if sector_count >= max_per_sector:
                continue

            max_new_exposure_eur = round((exposure_cap * total_val) - float(portfolio["positions_value"]), 2)
            max_cash_order = round(cash - commission, 2)
            order_eur = round(min(target_pos_eur, max_new_exposure_eur, max_cash_order), 2)

            if order_eur < min_order_eur:
                continue

            price_eur = float(cand["price_eur"])
            if price_eur <= 0:
                continue

            qty = round(order_eur / price_eur, 6)
            gross = round(qty * price_eur, 2)
            if gross + commission > cash:
                qty = round((cash - commission - 0.01) / price_eur, 6)
                gross = round(qty * price_eur, 2)

            if qty <= 0 or gross < min_order_eur or gross + commission > cash:
                continue

            total_debit = round(gross + commission, 2)
            portfolio["cash"] = round(cash - total_debit, 2)
            portfolio["total_commissions"] = round(float(portfolio["total_commissions"]) + commission, 2)
            portfolio["total_trades"] = int(portfolio["total_trades"]) + 1

            init_stop = compute_trailing_stop_price(price_eur, price_eur, cand["atr_14_pct"], strategy)
            portfolio["positions"].append(
                {
                    "ticker": ticker,
                    "name": cand["name"],
                    "sector": sector,
                    "region": cand["region"],
                    "currency": cand["currency"],
                    "quantity": qty,
                    "avg_buy_price": round(price_eur, 4),
                    "current_price": round(price_eur, 4),
                    "native_price": round(cand["native_price"], 4),
                    "peak_price": round(price_eur, 4),
                    "atr_14_pct": cand["atr_14_pct"],
                    "trailing_stop_price": init_stop,
                    "distance_to_stop_pct": round(((price_eur - init_stop) / price_eur) * 100.0, 2),
                    "market_value": gross,
                    "cost_basis": gross,
                    "unrealized_pnl_eur": 0.0,
                    "unrealized_pnl_pct": 0.0,
                    "weight_pct": 0.0,
                    "opened_at": now_iso,
                    "last_alpha_score": cand["alpha_score"],
                    "news_alert": None,
                }
            )

            ns = cand.get("news_sentiment", 0.0)
            reason = (
                f"Líder Multi-Factor [{regime}] (Alpha {cand['alpha_score']:+.2f}): "
                f"Ret 3M {cand['ret_3m']:+.1f}%, RS vs SPY {cand['rel_strength_spy']:+.1f}%, "
                f"R² {cand['trend_r2']:.2f}, Vol {cand['vol_20d']:.1f}%, RSI {cand['rsi_14']:.1f}, "
                f"Noticias {ns:+.2f}. Stop ATR inicial: {init_stop:.2f} €."
            )

            trades_count += 1
            tr = {
                "id": f"AQ2-{trades_count:04d}",
                "timestamp": now_iso,
                "type": "COMPRA",
                "ticker": ticker,
                "name": cand["name"],
                "sector": sector,
                "quantity": qty,
                "price": round(price_eur, 4),
                "gross_amount": gross,
                "commission": commission,
                "net_cash_flow": -total_debit,
                "realized_pnl_eur": None,
                "realized_pnl_pct": None,
                "reason": reason,
                "score": cand["alpha_score"],
            }
            history["trades"].append(tr)
            executed_trades.append(tr)
            logger.info("COMPRA %s (%s) | bruto=%.2f € | Alpha=%+.3f", ticker, sector, gross, cand["alpha_score"])
            update_positions_valuation(portfolio, metrics_map, strategy, ticker_vetoes)

    update_positions_valuation(portfolio, metrics_map, strategy, ticker_vetoes)
    return executed_trades


def run_bot(dry_run: bool = False) -> None:
    now_iso = utc_now_iso()
    config = load_json(CONFIG_PATH)
    universe_doc = load_json(UNIVERSE_PATH)
    if not config or not universe_doc:
        raise RuntimeError("Faltan bot/config.json o bot/universe.json")

    universe = universe_doc.get("assets", [])
    portfolio = load_json(PORTFOLIO_PATH) or init_portfolio(config, now_iso, len(universe))
    history = load_json(HISTORY_PATH) or init_history(float(portfolio["initial_capital"]), now_iso)

    eur_usd_rate = fetch_eur_usd_rate(float(portfolio.get("eur_usd_rate", 1.08)))
    portfolio["eur_usd_rate"] = eur_usd_rate

    macro_regime = fetch_macro_regime(config)
    portfolio["macro_regime"] = macro_regime

    priority_tickers = [p["ticker"] for p in portfolio.get("positions", [])]
    metrics_map = scan_universe(
        universe=universe,
        eur_usd_rate=eur_usd_rate,
        spy_ret_3m=float(macro_regime.get("spy_ret_3m", 0.0)),
        config=config,
        priority_tickers=priority_tickers,
    )

    # Build dynamic focus list: open positions + top 12 screener leaders + safe havens
    focus_seen: set[str] = set()
    focus_tickers: list[dict[str, str]] = []
    for p in portfolio.get("positions", []):
        if p["ticker"] not in focus_seen:
            focus_seen.add(p["ticker"])
            focus_tickers.append({"ticker": p["ticker"], "name": p["name"]})

    for m in sorted(metrics_map.values(), key=lambda x: (1 if x["eligible"] else 0, x["alpha_score"]), reverse=True)[:12]:
        if m["ticker"] not in focus_seen:
            focus_seen.add(m["ticker"])
            focus_tickers.append({"ticker": m["ticker"], "name": m["name"]})

    for sh in config["strategy"].get("safe_haven_tickers", ["GLD", "TLT", "SHY"]):
        if sh not in focus_seen and sh in metrics_map:
            focus_seen.add(sh)
            focus_tickers.append({"ticker": sh, "name": metrics_map[sh]["name"]})

    news_bundle = gather_realtime_intelligence(
        config=config,
        universe=universe,
        focus_tickers=focus_tickers,
        now_iso=now_iso,
    )
    news_payload = news_bundle["news_payload"]
    news_intel = news_bundle["intelligence"]

    if not metrics_map:
        portfolio["last_updated"] = now_iso
        portfolio["last_run_status"] = "PARTIAL_NETWORK_ERROR"
        portfolio["last_run_summary"] = "Sin conexión al proveedor de mercado en esta ejecución."
        if not dry_run:
            save_json(PORTFOLIO_PATH, portfolio)
            save_json(NEWS_PATH, news_payload)
        return

    executed_trades = execute_trading_cycle(
        portfolio=portfolio,
        history=history,
        metrics_map=metrics_map,
        macro_regime=macro_regime,
        config=config,
        now_iso=now_iso,
        news_intel=news_intel,
    )

    eligible_count = sum(1 for m in metrics_map.values() if m["eligible"])
    top_size = int(config.get("top_screener_size", 60))
    ranked = sorted(
        metrics_map.values(),
        key=lambda x: (1 if x["eligible"] else 0, x["alpha_score"]),
        reverse=True,
    )[:top_size]

    portfolio["universe_count"] = len(universe)
    portfolio["scanned_count"] = len(metrics_map)
    portfolio["eligible_count"] = eligible_count
    portfolio["top_screener"] = [
        {
            "ticker": m["ticker"],
            "name": m["name"],
            "sector": m["sector"],
            "region": m["region"],
            "price_eur": round(m["price_eur"], 2),
            "change_1d_pct": m["change_1d_pct"],
            "ret_3m": m["ret_3m"],
            "rel_strength_spy": m["rel_strength_spy"],
            "vol_20d": m["vol_20d"],
            "rsi_14": m["rsi_14"],
            "trend_r2": m["trend_r2"],
            "news_sentiment": m.get("news_sentiment", 0.0),
            "news_veto": m.get("news_veto", False),
            "alpha_score": m["alpha_score"],
            "eligible": m["eligible"],
        }
        for m in ranked
    ]

    now_dt = parse_iso_utc(now_iso) or datetime.now(timezone.utc)
    markets_txt = active_markets_label(now_dt)
    shock_txt = " ⚠️ SHOCK MACRO EN NOTICIAS (-15% exp.)" if news_intel.get("macro_shock_active") else ""
    portfolio["last_updated"] = now_iso
    portfolio["last_run_status"] = "OK"

    if executed_trades:
        parts = [f"{t['type']} {t['ticker']} ({t['gross_amount']:.2f} €)" for t in executed_trades]
        portfolio["last_run_summary"] = (
            f"Ejecutadas {len(executed_trades)} operación(es): " + ", ".join(parts)
            + f". Escaneados {len(metrics_map)}/{len(universe)} activos ({eligible_count} aptos) y "
            + f"{news_intel['total_headlines_scanned']} noticias de {news_intel['sources_checked']} fuentes. "
            + f"Régimen: {macro_regime['regime']} · Mercados: {markets_txt}.{shock_txt}"
        )
    else:
        portfolio["last_run_summary"] = (
            f"Escaneados {len(metrics_map)}/{len(universe)} activos ({eligible_count} aptos) y "
            f"{news_intel['total_headlines_scanned']} titulares en tiempo real de {news_intel['sources_checked']} fuentes. "
            f"Régimen: {macro_regime['regime']} · Mercados: {markets_txt}.{shock_txt}"
        )

    history["snapshots"].append(
        {
            "timestamp": now_iso,
            "total_value": portfolio["total_value"],
            "cash": portfolio["cash"],
            "positions_value": portfolio["positions_value"],
            "benchmark_value": portfolio["initial_capital"],
            "return_pct": portfolio["total_return_pct"],
            "regime": macro_regime["regime"],
        }
    )
    max_snaps = int(config.get("max_history_snapshots", 4500))
    if len(history["snapshots"]) > max_snaps:
        history["snapshots"] = history["snapshots"][-max_snaps:]

    if dry_run:
        logger.info("[DRY-RUN] %s", portfolio["last_run_summary"])
        logger.info(
            "[DRY-RUN] Total=%.2f € | Cash=%.2f € | Posiciones=%d | Comisiones=%.2f €",
            portfolio["total_value"], portfolio["cash"], len(portfolio["positions"]), portfolio["total_commissions"]
        )
        return

    save_json(PORTFOLIO_PATH, portfolio)
    save_json(HISTORY_PATH, history)
    save_json(NEWS_PATH, news_payload)
    logger.info("Aurelia Quant II actualizado: %s", portfolio["last_run_summary"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Aurelia Quant II Institutional Bot")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_bot(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
