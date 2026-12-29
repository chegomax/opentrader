# Binance USDⓈ-M Futures data plugin

A data-only OpenTrader plugin for Binance USDT-margined perpetual contracts.

- Search and chart symbols as `BINANCE:BTCUSDT.P`, `BINANCE:ETHUSDT.P`, etc.
- The `.P` suffix is only the chart-facing alias. Requests to Binance use native symbols such as `BTCUSDT`.
- Public REST market data only. No API key, account connection, order placement, or trading permission.
- Supports Binance perpetuals whose quote and margin assets are USDT and whose contract status is TRADING.
- Historical candles use Binance Futures `/fapi/v1/klines`; live quotes are polled from the public 24-hour ticker endpoint.

## Develop on Windows

1. Open OpenTrader and go to **Settings → Plugins → Install from file**.
2. Build the development package: `python build.py dev`.
3. Install `dist/binance-usdm-dev.zip` and enable it.
4. Run `python plugin.py` from this folder. The plugin reads the connection file written by OpenTrader.
5. Open Symbol Search and search `BTCUSDT.P` or `ETHUSDT.P`; select the **Futures** category.

Python 3.9+ is sufficient for development. The plugin uses only the Python standard library.

## Build a Windows plugin package

Install PyInstaller once:

```powershell
python -m pip install pyinstaller
python build.py release
```

Install `dist/binance-usdm-1.0.0.zip` in OpenTrader with **Settings → Plugins → Install from file**.

Build a separate executable on each target operating system; the release manifest currently targets Windows.

## Data and rate limits

The plugin refreshes the all-symbol 24-hour ticker snapshot every 3 seconds and caches each symbol's current 1-minute and 1-day candles for 15 seconds. Historical candle requests are capped at Binance's 1,500-bar maximum per request. If Binance returns a rate-limit or network error, the plugin reports it in Settings → Plugins; wait for the public API limit to reset.

This plugin does not provide a broker account, private user-data streams, order-book depth, funding rates, open interest, liquidations, or trade execution.
