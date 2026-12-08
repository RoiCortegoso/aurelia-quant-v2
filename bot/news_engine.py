#!/usr/bin/env python3
"""Real-Time Global News & Catalyst Intelligence Engine for Aurelia Quant II.

Concurrently ingests 15+ live financial, central bank (Fed/ECB), geopolitical,
Spanish/European, crypto, and dynamic per-ticker breaking news feeds (Google News,
Yahoo Finance, MarketWatch, Investing.com, Expansión, Cinco Días, BBC, Cointelegraph).

Computes recency-weighted sentiment, detects high-severity catalysts (earnings misses,
fraud/SEC probes, guidance cuts, M&A, rate decisions, geopolitical shocks), maps
headlines to the 1,000-asset universe, and outputs actionable veto/boost signals.
"""

from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote_plus

import feedparser
import numpy as np
import requests

logger = logging.getLogger("aurelia_v2.news")

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

# Weighted financial & event-risk phrases / tokens (EN + ES)
STRONG_NEGATIVE_PHRASES = {
    "profit warning": -0.95,
    "cuts guidance": -0.90,
    "slashes guidance": -0.95,
    "lowers outlook": -0.85,
    "misses estimates": -0.85,
    "earnings miss": -0.85,
    "sec investigation": -0.95,
    "sec probe": -0.95,
    "accounting fraud": -1.0,
    "bankruptcy": -1.0,
    "chapter 11": -1.0,
    "fda rejects": -0.95,
    "fda rejection": -0.95,
    "clinical trial fails": -0.95,
    "massive layoffs": -0.75,
    "ceo resigns": -0.75,
    "ceo fired": -0.85,
    "data breach": -0.75,
    "cyberattack": -0.75,
    "protocol hack": -0.95,
    "banking crisis": -0.95,
    "emergency rate hike": -0.90,
    "nuclear threat": -0.95,
    "missile strike": -0.85,
    "full-scale war": -0.95,
    "trade war": -0.75,
    "sweeping tariffs": -0.80,
    "recession fears": -0.75,
    "market crash": -0.90,
    "desplome bursátil": -0.90,
    "recorta previsiones": -0.85,
    "alerta de beneficios": -0.90,
    "quiebra": -1.0,
    "fraude contable": -1.0,
    "crisis bancaria": -0.95,
    "guerra comercial": -0.75,
    "subida de tipos": -0.65,
}

STRONG_POSITIVE_PHRASES = {
    "beats estimates": 0.85,
    "earnings beat": 0.85,
    "raises guidance": 0.90,
    "boosts outlook": 0.85,
    "record revenue": 0.85,
    "record profit": 0.85,
    "fda approves": 0.95,
    "fda approval": 0.95,
    "buyout offer": 0.90,
    "acquisition deal": 0.80,
    "share buyback": 0.70,
    "dividend hike": 0.70,
    "rate cut": 0.75,
    "inflation cools": 0.80,
    "soft landing": 0.75,
    "ceasefire": 0.80,
    "trade deal": 0.80,
    "supera previsiones": 0.85,
    "mejora previsiones": 0.85,
    "beneficio récord": 0.85,
    "recorte de tipos": 0.75,
    "recompra de acciones": 0.70,
    "opa amistosa": 0.85,
}

POSITIVE_WORDS = {
    "surge": 0.55, "surges": 0.55, "surged": 0.55, "rally": 0.55, "rallies": 0.55,
    "gain": 0.40, "gains": 0.40, "beat": 0.55, "beats": 0.55, "record": 0.45,
    "growth": 0.40, "upgrade": 0.65, "upgraded": 0.65, "bullish": 0.55,
    "profit": 0.40, "profits": 0.40, "strong": 0.40, "boost": 0.45, "boosts": 0.45,
    "outperform": 0.60, "rebound": 0.45, "jump": 0.50, "jumps": 0.50, "soar": 0.60,
    "soars": 0.60, "expand": 0.35, "expansion": 0.40, "dividend": 0.35,
    "breakthrough": 0.65, "recovery": 0.45, "optimism": 0.45, "approval": 0.55,
    "sube": 0.45, "suben": 0.45, "alcista": 0.55, "récord": 0.50, "beneficio": 0.40,
    "beneficios": 0.40, "crecimiento": 0.40, "supera": 0.50, "mejora": 0.45,
    "rebote": 0.45, "fuerte": 0.35, "máximos": 0.50, "repunte": 0.45, "impulso": 0.40,
}

NEGATIVE_WORDS = {
    "plunge": -0.65, "plunges": -0.65, "crash": -0.80, "crashes": -0.80,
    "drop": -0.45, "drops": -0.45, "fall": -0.40, "falls": -0.40, "miss": -0.55,
    "misses": -0.55, "loss": -0.50, "losses": -0.50, "downgrade": -0.65,
    "downgraded": -0.65, "bearish": -0.55, "recession": -0.70, "inflation": -0.35,
    "layoffs": -0.55, "slump": -0.60, "slumps": -0.60, "weak": -0.45,
    "selloff": -0.65, "sell-off": -0.65, "decline": -0.40, "declines": -0.40,
    "warning": -0.55, "warns": -0.55, "lawsuit": -0.55, "tariff": -0.45,
    "tariffs": -0.50, "deficit": -0.35, "tumble": -0.60, "tumbles": -0.60,
    "sink": -0.55, "sinks": -0.55, "fear": -0.45, "fears": -0.45, "default": -0.75,
    "crisis": -0.75, "sanctions": -0.55, "war": -0.65, "strike": -0.45,
    "fraud": -0.85, "probe": -0.55, "investigation": -0.50, "recall": -0.55,
    "cae": -0.45, "caen": -0.45, "caída": -0.50, "bajista": -0.55, "pérdida": -0.50,
    "pérdidas": -0.50, "recesión": -0.70, "desplome": -0.75, "despidos": -0.55,
    "recorte": -0.45, "débil": -0.45, "riesgo": -0.35, "alerta": -0.50,
    "aranceles": -0.50, "guerra": -0.65, "sanciones": -0.55, "fraude": -0.85,
}

MACRO_SHOCK_KEYWORDS = (
    "banking crisis", "emergency rate", "market crash", "nuclear", "missile strike",
    "full-scale war", "oil shock", "sovereign default", "flash crash",
    "crisis bancaria", "desplome bursátil", "guerra total", "corralito",
    "fed emergency", "recession confirmed", "sweeping tariffs",
)

TOPIC_KEYWORDS = {
    "Macro / Fed / BCE": (
        "fed", "federal reserve", "powell", "ecb", "bce", "lagarde", "cpi",
        "inflation", "inflación", "interest rate", "tipos de interés", "payroll",
        "gdp", "pib", "treasury", "bond yield", "bonos", "recession", "recesión",
    ),
    "Geopolítica": (
        "war", "guerra", "tariff", "aranceles", "sanctions", "sanciones", "china",
        "taiwan", "ukraine", "ucrania", "middle east", "oriente medio", "iran",
        "opec", "missile", "nato", "otan", "geopolit", "white house", "trump",
    ),
    "Cripto": (
        "bitcoin", "btc", "ethereum", "eth", "solana", "xrp", "crypto",
        "cripto", "blockchain", "binance", "coinbase", "defi", "stablecoin",
    ),
    "Energía / Materias": (
        "oil", "crude", "brent", "wti", "petróleo", "gold", "oro", "silver",
        "copper", "cobre", "natural gas", "gas natural", "opec", "energy",
    ),
    "Empresas / Resultados": (
        "earnings", "revenue", "guidance", "quarter", "q1", "q2", "q3", "q4",
        "resultados", "beneficio", "dividendo", "opa", "buyback", "merger",
        "acquisition", "ceo", "ipo", "fda", "upgrade", "downgrade",
    ),
}

# Common short tickers that collide with everyday words unless formatted with $ or exact name
AMBIGUOUS_SHORT_TICKERS = {
    "A", "V", "C", "F", "G", "K", "O", "T", "M", "D", "X", "ALL", "NOW", "LOW",
    "ON", "IT", "SO", "ARE", "KEY", "FAST", "POOL", "TECH", "WELL", "BEST",
    "GOLD", "CASH", "LIVE", "OPEN", "PLAY", "REAL", "SAFE", "TRUE", "WORK",
    "CAT", "BALL", "COST", "DE", "HD", "MA", "MO", "NI", "PG", "PM", "RF",
    "ROK", "URI", "WM", "WY", "ICE", "URI", "MAN", "EXP", "SEE", "TWO",
}

LEGAL_SUFFIXES = (
    "inc.", "inc", "corp.", "corp", "corporation", "co.", "co", "ltd.", "ltd",
    "plc", "n.v.", "nv", "s.a.", "sa", "se", "ag", "group", "holdings",
    "holding", "company", "technologies", "international", "systems", "s.p.a.",
    "s.m.e.", "trust", "etf", "fund", "(eur)",
)


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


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


def age_hours(ts_iso: str, now_dt: datetime) -> float:
    try:
        dt = datetime.fromisoformat(ts_iso.replace("Z", "+00:00"))
        return max(0.0, (now_dt - dt).total_seconds() / 3600.0)
    except ValueError:
        return 12.0


def recency_weight(hours_old: float) -> float:
    """Fresh breaking news (<2h) gets 1.5x weight; >24h decays to 0.4x."""
    if hours_old <= 1.0:
        return 1.6
    if hours_old <= 3.0:
        return 1.35
    if hours_old <= 8.0:
        return 1.0
    if hours_old <= 24.0:
        return 0.7
    return 0.4


def score_financial_text(text: str) -> tuple[float, str, list[str]]:
    """Return (score in [-1, 1], impact_level, detected_catalysts)."""
    low = text.lower()
    score_sum = 0.0
    weight_sum = 0.0
    catalysts: list[str] = []

    for phrase, val in STRONG_NEGATIVE_PHRASES.items():
        if phrase in low:
            score_sum += val * 2.5
            weight_sum += 2.5
            catalysts.append(phrase)

    for phrase, val in STRONG_POSITIVE_PHRASES.items():
        if phrase in low:
            score_sum += val * 2.5
            weight_sum += 2.5
            catalysts.append(phrase)

    tokens = re.findall(r"[a-zA-ZáéíóúÁÉÍÓÚñÑüÜ-]+", low)
    for tok in tokens:
        if tok in POSITIVE_WORDS:
            score_sum += POSITIVE_WORDS[tok]
            weight_sum += 1.0
        elif tok in NEGATIVE_WORDS:
            score_sum += NEGATIVE_WORDS[tok]
            weight_sum += 1.0

    if weight_sum == 0.0:
        return 0.0, "NORMAL", []

    score = round(max(-1.0, min(1.0, score_sum / max(weight_sum, 1.5))), 3)

    is_macro_shock = any(kw in low for kw in MACRO_SHOCK_KEYWORDS)
    if is_macro_shock or score <= -0.55 or score >= 0.60:
        impact = "CRITICAL"
    elif abs(score) >= 0.30 or catalysts:
        impact = "HIGH"
    else:
        impact = "NORMAL"

    return score, impact, catalysts[:3]


def sentiment_label(score: float) -> str:
    if score >= 0.18:
        return "Positivo"
    if score <= -0.18:
        return "Negativo"
    return "Neutral"


def classify_topic(text: str, default_topic: str = "Mercados") -> str:
    low = text.lower()
    for topic, kws in TOPIC_KEYWORDS.items():
        if any(kw in low for kw in kws):
            return topic
    return default_topic


def build_asset_matcher(universe: list[dict[str, Any]]) -> dict[str, Any]:
    """Build fast lookup indices for matching news headlines to the 1,000-asset universe."""
    ticker_set: set[str] = set()
    name_to_ticker: list[tuple[str, str]] = []
    ticker_to_sector: dict[str, str] = {}

    for asset in universe:
        t = asset["ticker"].upper()
        base_t = t.split(".")[0].split("-")[0]
        ticker_set.add(t)
        ticker_to_sector[t] = asset.get("sector", "Diversified")

        # Clean company name for substring matching (only >= 5 chars to avoid false positives)
        raw_name = asset.get("name", "").lower().strip()
        cleaned = raw_name
        for sfx in LEGAL_SUFFIXES:
            cleaned = re.sub(rf"\b{re.escape(sfx)}\b", "", cleaned).strip(" ,.-")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) >= 5 and cleaned not in ("united", "american", "first", "general", "national", "global", "energy", "digital", "capital", "financial", "pacific", "southern", "western", "northern", "central"):
            name_to_ticker.append((cleaned, t))

        # Safe unambiguous ticker symbols (length >= 3 and not common English words)
        if len(base_t) >= 3 and base_t not in AMBIGUOUS_SHORT_TICKERS:
            name_to_ticker.append((f"({base_t.lower()})", t))
            name_to_ticker.append((f"${base_t.lower()}", t))

    return {
        "ticker_set": ticker_set,
        "name_to_ticker": name_to_ticker,
        "ticker_to_sector": ticker_to_sector,
    }


def match_tickers(text: str, matcher: dict[str, Any], forced_ticker: str | None = None) -> list[str]:
    found: list[str] = []
    if forced_ticker:
        found.append(forced_ticker)

    # Check explicit $TICKER or (TICKER) patterns
    for sym in re.findall(r"(?:\$|\()([A-Z]{1,5}(?:\.[A-Z]{2})?)(?:\)|\b)", text):
        if sym in matcher["ticker_set"] and sym not in found:
            found.append(sym)

    low = text.lower()
    for needle, t in matcher["name_to_ticker"]:
        if needle in low and t not in found:
            found.append(t)
            if len(found) >= 5:
                break
    return found


def _fetch_single_feed(
    source_name: str,
    url: str,
    default_topic: str,
    forced_ticker: str | None = None,
    limit: int = 15,
) -> tuple[str, list[dict[str, Any]], bool]:
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=8)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        raw_entries = []
        for entry in parsed.entries[:limit]:
            title = clean_text(entry.get("title"))
            if not title:
                continue
            summary = clean_text(entry.get("summary") or entry.get("description"))
            if len(summary) > 220:
                summary = summary[:217].rstrip() + "..."
            raw_entries.append(
                {
                    "title": title,
                    "summary": summary,
                    "link": entry.get("link", ""),
                    "published_raw": entry,
                    "source": source_name,
                    "default_topic": default_topic,
                    "forced_ticker": forced_ticker,
                }
            )
        return source_name, raw_entries, True
    except Exception as exc:
        logger.debug("Feed %s omitido: %s", source_name, exc)
        return source_name, [], False


def gather_realtime_intelligence(
    config: dict[str, Any],
    universe: list[dict[str, Any]],
    focus_tickers: list[dict[str, str]],
    now_iso: str,
) -> dict[str, Any]:
    """Fetch 15+ global feeds + dynamic per-ticker feeds in parallel and compute signals.

    focus_tickers: list of {"ticker": ..., "name": ...} for open positions + top candidates.
    Returns rich news_payload (for data/news.json) + actionable intelligence dict for trader.py.
    """
    now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
    matcher = build_asset_matcher(universe)

    # 1. Core institutional & real-time global feeds
    feed_jobs: list[tuple[str, str, str, str | None, int]] = []
    for f in config.get("rss_feeds", []):
        feed_jobs.append((f["name"], f["url"], f.get("topic", "Mercados"), None, int(f.get("limit", 18))))

    # 2. Dynamic Yahoo Finance RSS for open positions + top candidates (batched)
    focus_symbols = [x["ticker"] for x in focus_tickers[:20]]
    if focus_symbols:
        yf_url = (
            "https://feeds.finance.yahoo.com/rss/2.0/headline?s="
            + ",".join(focus_symbols)
            + "&region=US&lang=en-US"
        )
        feed_jobs.append(("Yahoo Finance Live (Cartera/Top)", yf_url, "Empresas / Resultados", None, 25))

    # 3. Dynamic Google News Breaking (when:1d) for top 8 priority assets (positions + top buys)
    for item in focus_tickers[:8]:
        tk = item["ticker"]
        clean_name = item["name"].split("(")[0].strip()
        query = quote_plus(f'"{clean_name}" OR {tk} stock OR earnings OR news when:1d')
        gn_url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
        feed_jobs.append((f"Breaking {tk}", gn_url, "Empresas / Resultados", tk, 6))

    all_raw: list[dict[str, Any]] = []
    sources_ok = 0
    sources_total = len(feed_jobs)

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_fetch_single_feed, *job) for job in feed_jobs]
        for fut in as_completed(futures):
            _, entries, ok = fut.result()
            if ok:
                sources_ok += 1
                all_raw.extend(entries)

    # Deduplicate by normalized title and enrich
    seen_titles: set[str] = set()
    enriched: list[dict[str, Any]] = []

    for r in all_raw:
        norm_title = re.sub(r"\W+", "", r["title"].lower())[:72]
        if not norm_title or norm_title in seen_titles:
            continue
        seen_titles.add(norm_title)

        published_iso = parse_feed_date(r["published_raw"], now_iso)
        hrs = age_hours(published_iso, now_dt)
        combined = f"{r['title']} {r['summary']}"
        score, impact, catalysts = score_financial_text(combined)
        topic = classify_topic(combined, r["default_topic"])
        tickers = match_tickers(combined, matcher, r["forced_ticker"])
        rw = recency_weight(hrs)

        enriched.append(
            {
                "title": r["title"],
                "source": r["source"],
                "topic": topic,
                "published": published_iso,
                "age_minutes": int(round(hrs * 60)),
                "link": r["link"],
                "sentiment_score": score,
                "sentiment_label": sentiment_label(score),
                "impact": impact,
                "catalysts": catalysts,
                "matched_tickers": tickers,
                "weight": rw,
            }
        )

    # Sort: newest breaking headlines first
    enriched.sort(key=lambda x: x["published"], reverse=True)
    total_scanned = len(enriched)

    # Recency-weighted global sentiment
    if enriched:
        weights = np.array([e["weight"] for e in enriched], dtype=float)
        scores_arr = np.array([e["sentiment_score"] for e in enriched], dtype=float)
        overall_sentiment = round(float(np.sum(weights * scores_arr) / np.sum(weights)), 3)
    else:
        overall_sentiment = 0.0

    # Per-ticker sentiment & event-risk veto detection
    ticker_weighted_scores: dict[str, list[tuple[float, float]]] = {}
    ticker_vetoes: dict[str, str] = {}
    ticker_alerts: dict[str, list[str]] = {}
    sector_scores: dict[str, list[tuple[float, float]]] = {}

    for e in enriched:
        for tk in e["matched_tickers"]:
            ticker_weighted_scores.setdefault(tk, []).append((e["sentiment_score"], e["weight"]))
            sec = matcher["ticker_to_sector"].get(tk)
            if sec:
                sector_scores.setdefault(sec, []).append((e["sentiment_score"], e["weight"]))
            # Event-risk veto on fresh (<18h) severe negative breaking news
            if e["age_minutes"] <= 18 * 60 and (
                (e["impact"] == "CRITICAL" and e["sentiment_score"] <= -0.45)
                or e["sentiment_score"] <= -0.60
            ):
                ticker_vetoes[tk] = f"{e['source']}: {e['title']}"
                ticker_alerts.setdefault(tk, []).append(e["title"])

    ticker_sentiment: dict[str, float] = {}
    for tk, pairs in ticker_weighted_scores.items():
        w_sum = sum(w for _, w in pairs)
        s_val = sum(s * w for s, w in pairs) / w_sum if w_sum > 0 else 0.0
        ticker_sentiment[tk] = round(s_val, 3)

    sector_sentiment: dict[str, float] = {}
    for sec, pairs in sector_scores.items():
        w_sum = sum(w for _, w in pairs)
        sector_sentiment[sec] = round(sum(s * w for s, w in pairs) / w_sum, 3) if w_sum > 0 else 0.0

    # Detect Breaking Alerts & Macro Crisis Shock (last 4 hours, CRITICAL impact)
    breaking_alerts = [
        {
            "title": e["title"],
            "source": e["source"],
            "topic": e["topic"],
            "published": e["published"],
            "age_minutes": e["age_minutes"],
            "sentiment_score": e["sentiment_score"],
            "sentiment_label": e["sentiment_label"],
            "matched_tickers": e["matched_tickers"],
            "link": e["link"],
        }
        for e in enriched
        if e["impact"] == "CRITICAL" and e["age_minutes"] <= 8 * 60
    ][:8]

    recent_macro_shocks = [
        e for e in enriched
        if e["age_minutes"] <= 4 * 60
        and e["impact"] == "CRITICAL"
        and e["sentiment_score"] <= -0.50
        and e["topic"] in ("Macro / Fed / BCE", "Geopolítica", "Mercados")
    ]
    macro_shock_active = len(recent_macro_shocks) >= 2

    # Keep top N diverse items for dashboard (prioritize breaking + ticker-matched + newest)
    max_items = int(config.get("max_news_items", 60))
    display_items = [
        {k: v for k, v in e.items() if k != "weight"}
        for e in enriched[:max_items]
    ]

    news_payload = {
        "last_updated": now_iso,
        "overall_sentiment": overall_sentiment,
        "overall_sentiment_label": sentiment_label(overall_sentiment),
        "sources_checked": sources_ok,
        "sources_total": sources_total,
        "total_headlines_scanned": total_scanned,
        "macro_shock_active": macro_shock_active,
        "macro_shock_count": len(recent_macro_shocks),
        "breaking_alerts": breaking_alerts,
        "vetoed_tickers": list(ticker_vetoes.keys()),
        "items": display_items,
    }

    intelligence = {
        "overall_sentiment": overall_sentiment,
        "ticker_sentiment": ticker_sentiment,
        "sector_sentiment": sector_sentiment,
        "ticker_vetoes": ticker_vetoes,
        "macro_shock_active": macro_shock_active,
        "macro_shock_count": len(recent_macro_shocks),
        "total_headlines_scanned": total_scanned,
        "sources_checked": sources_ok,
    }

    logger.info(
        "Noticias en tiempo real: %d titulares de %d/%d fuentes | Sentimiento: %+.2f | Alertas críticas: %d | Vetos: %d | Shock macro: %s",
        total_scanned, sources_ok, sources_total, overall_sentiment,
        len(breaking_alerts), len(ticker_vetoes), macro_shock_active,
    )
    return {"news_payload": news_payload, "intelligence": intelligence}
