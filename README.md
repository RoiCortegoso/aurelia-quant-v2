# Aurelia Quant II — Fondo Cuantitativo Institucional (1.000 Activos Globales)

Versión v2 completamente rediseñada de **Aurelia Quant**, construida tras analizar los puntos débiles de la v1 (sobreoperación en micro-órdenes, concentración sectorial, volatilidad sin control y stop-loss fijo).

## Mejoras clave frente a Aurelia Quant 1

1. **Universo de 1.000 activos globales** (`bot/universe.json`): S&P 500, S&P 400 MidCap, 45 ETFs globales/sectoriales/refugio, 67 blue chips europeos e IBEX 35, 30 ADRs internacionales y 10 criptomonedas en EUR (24/7).
2. **Detector de Régimen Macro (`BULL` / `CAUTIOUS` / `BEAR`)**: analiza `SPY` vs `SMA50`/`SMA200` y `^VIX`. En mercados alcistas invierte hasta el 96%; en mercados bajistas/crisis frena renta variable y rota hacia activos refugio (`GLD`, `IEF`, `SHY`) y liquidez.
3. **Motor Multi-Factor Institucional** (`bot/trader.py`):
   - **Momentum ajustado por volatilidad (40%)**: retorno combinado 1M/3M/6M dividido por volatilidad 60d.
   - **Suavidad de tendencia R² (25%)**: regresión log-lineal de 90 días (premia compounders estables, rechaza montañas rusas).
   - **Fuerza relativa vs SPY (20%)**: solo compra activos que baten al índice de referencia.
   - **Timing de entrada (15%)**: exige tendencia dorada (`Precio > SMA50 > SMA200`), volatilidad anualizada `≤ 42%` y `RSI` entre `38` y `66` (evita comprar picos sobrecomprados).
4. **Control estricto de comisiones (1,00 €/op) y riesgo**:
   - **Órdenes de alta convicción (≥ 140 €)** y **prohibido recomprar el mismo activo** en micro-lotes (reduce el impacto de la comisión de 1 € al ~0,5%).
   - **Máximo 1 activo por sector** (evita concentraciones correlacionadas).
   - **Trailing Stop ATR Chandelier (`2.8 × ATR_14`)**: sube automáticamente cuando el activo gana y **no pone techo fijo a las ganancias**.
5. **Precios en tiempo real + Automatización 24/7**: Kraken API para cripto EUR 24/7 + Yahoo 1m (`prepost=True`) para posiciones y candidatos + Cloudflare Worker cron cada 10 minutos + botón **Ejecutar bot ahora** en el dashboard.
