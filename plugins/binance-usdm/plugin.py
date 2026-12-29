#!/usr/bin/env python3
"""OpenTrader public market-data plugin for Binance USDⓈ-M perpetual futures.

Symbols are displayed as BINANCE:BTCUSDT.P. The .P suffix is an OpenTrader/UI
alias only; Binance REST requests always use the native BTCUSDT symbol.
No API key, account permission, or order endpoint is used.
"""
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

PLUGIN_ID = "binance-usdm"
PLUGIN_VERSION = "1.0.0"
API = 12
EXCHANGE = "BINANCE"
DEV_CONNECTION_FILE = "OpenTraderPlugins/binance-usdm-dev.json"
REST = "https://fapi.binance.com"
HTTP_TIMEOUT = 10
MAX_BARS = 1500
TICKER_REFRESH = 3.0
KLINE_REFRESH = 15.0
SYMBOL_REFRESH = 3600.0

INTERVALS = {
    "1": "1m", "3": "3m", "5": "5m", "15": "15m", "30": "30m",
    "60": "1h", "120": "2h", "240": "4h", "360": "6h", "480": "8h",
    "720": "12h", "1D": "1d", "3D": "3d", "1W": "1w", "1M": "1M",
}


class PluginError(Exception):
    def __init__(self, message, code=-32000):
        super().__init__(message)
        self.code = code


def native_symbol(ticker):
    """Convert the chart alias BTCUSDT.P to Binance's native BTCUSDT."""
    value = str(ticker or "").strip().upper()
    if value.endswith(".P"):
        value = value[:-2]
    if not value or not value.isalnum():
        raise PluginError("Invalid Binance perpetual symbol", -32602)
    return value


def app_symbol(ticker):
    return native_symbol(ticker) + ".P"


def http_json(path, params=None):
    query = urllib.parse.urlencode(params or {})
    url = REST + path + (("?" + query) if query else "")
    req = urllib.request.Request(url, headers={"User-Agent": "OpenTrader-Binance-USDM/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", "replace")
        try:
            parsed = json.loads(detail)
            detail = parsed.get("msg", detail)
        except Exception:
            pass
        raise PluginError(f"Binance API {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PluginError(f"Binance connection failed: {exc}") from exc


class Source:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = {}
        self.instruments = {}
        self.instrument_at = 0.0
        self.tickers = {}
        self.tickers_at = 0.0
        self.kline_cache = {}
        self.quote_cache = {}

    def configure(self, settings):
        # Binance public market data needs no credentials. Ignore unknown settings.
        self.settings = settings or {}

    def _load_instruments(self, force=False):
        now = time.monotonic()
        if self.instruments and not force and now - self.instrument_at < SYMBOL_REFRESH:
            return
        payload = http_json("/fapi/v1/exchangeInfo")
        found = {}
        for item in payload.get("symbols", []):
            if (item.get("status") != "TRADING"
                    or item.get("contractType") != "PERPETUAL"
                    or item.get("quoteAsset") != "USDT"
                    or item.get("marginAsset") != "USDT"):
                continue
            symbol = item.get("symbol", "")
            if not symbol or not symbol.endswith("USDT"):
                continue
            price_filter = next((f for f in item.get("filters", []) if f.get("filterType") == "PRICE_FILTER"), {})
            tick = Decimal(price_filter.get("tickSize", "0.01"))
            exponent = max(0, -tick.normalize().as_tuple().exponent)
            scale = 10 ** exponent
            minmov = int(tick * scale)
            found[symbol] = {
                "symbol": symbol,
                "base": item.get("baseAsset", symbol[:-4]),
                "quote": item.get("quoteAsset", "USDT"),
                "tick": tick,
                "pricescale": scale,
                "minmov": max(1, minmov),
                "description": f"{item.get('baseAsset', symbol[:-4])} / USDT Perpetual",
            }
        if not found:
            raise PluginError("Binance returned no active USDT perpetual contracts")
        self.instruments = found
        self.instrument_at = now

    def _load_tickers(self, force=False):
        now = time.monotonic()
        if self.tickers and not force and now - self.tickers_at < TICKER_REFRESH:
            return
        rows = http_json("/fapi/v1/ticker/24hr")
        self.tickers = {
            row.get("symbol"): row for row in rows
            if row.get("symbol") in self.instruments
        }
        self.tickers_at = now

    def _instrument(self, ticker):
        self._load_instruments()
        symbol = native_symbol(ticker)
        item = self.instruments.get(symbol)
        if item is None:
            raise PluginError(f"Unknown or inactive Binance USDT perpetual: {symbol}", -32004)
        return item

    def search(self, query):
        self._load_instruments()
        self._load_tickers()
        q = str(query or "").strip().upper()
        rows = []
        for symbol, info in self.instruments.items():
            if q and q not in symbol and q not in info["base"]:
                continue
            stats = self.tickers.get(symbol, {})
            rows.append((
                float(stats.get("quoteVolume", 0) or 0),
                {"ticker": symbol + ".P", "description": info["description"], "type": "futures"},
            ))
        rows.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in rows[:50]]

    def symbol_info(self, ticker):
        info = self._instrument(ticker)
        return {
            "description": info["description"],
            "type": "futures",
            "currency": "USDT",
            "baseCurrency": info["base"],
            "timezone": "Etc/UTC",
            "session": "24x7",
            "pricescale": info["pricescale"],
            "minmov": info["minmov"],
            "pointValue": 1,
            "volumeType": "base",
            "intervals": list(INTERVALS.keys()),
        }

    def bars(self, ticker, resolution, frm, to, count_back):
        info = self._instrument(ticker)
        interval = INTERVALS.get(str(resolution))
        if interval is None:
            raise PluginError(f"Unsupported Binance interval: {resolution}", -32602)
        limit = max(1, min(MAX_BARS, int(count_back or 500)))
        params = {"symbol": info["symbol"], "interval": interval, "limit": limit}
        if int(frm or 0) > 0:
            params["startTime"] = int(frm) * 1000
        if int(to or 0) > 0:
            params["endTime"] = int(to) * 1000
        raw = http_json("/fapi/v1/klines", params)
        result = []
        for row in raw:
            if len(row) < 6:
                continue
            stamp = int(row[0]) // 1000
            if frm and stamp < int(frm):
                continue
            if to and stamp > int(to):
                continue
            result.append([stamp, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])])
        return result

    def _latest_kline(self, symbol, interval):
        now = time.monotonic()
        key = (symbol, interval)
        cached = self.kline_cache.get(key)
        if cached and now - cached[0] < KLINE_REFRESH:
            return list(cached[1])
        rows = http_json("/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": 1})
        if not rows:
            raise PluginError(f"No {interval} candle returned for {symbol}")
        row = rows[-1]
        bar = [int(row[0]) // 1000, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])]
        self.kline_cache[key] = (now, bar)
        return list(bar)

    def quote(self, ticker):
        info = self._instrument(ticker)
        self._load_tickers()
        stats = self.tickers.get(info["symbol"])
        if stats is None:
            self._load_tickers(force=True)
            stats = self.tickers.get(info["symbol"])
        if stats is None:
            raise PluginError(f"No live ticker for {info['symbol']}")
        price = float(stats["lastPrice"])
        minute = self._latest_kline(info["symbol"], "1m")
        day = self._latest_kline(info["symbol"], "1d")
        # Keep the current forming candle aligned to the live last price.
        minute[2] = max(minute[2], price)
        minute[3] = min(minute[3], price)
        minute[4] = price
        day[2] = max(day[2], price)
        day[3] = min(day[3], price)
        day[4] = price
        return {
            "ticker": native_symbol(ticker),
            "time": int(time.time()),
            "price": price,
            "prevClose": float(stats.get("prevClosePrice", price)),
            "minute": minute,
            "day": day,
        }

    def watchlists(self):
        self._load_instruments()
        self._load_tickers()
        ranked = sorted(
            self.tickers.values(),
            key=lambda row: float(row.get("quoteVolume", 0) or 0),
            reverse=True,
        )
        symbols = [row["symbol"] + ".P" for row in ranked[:30] if row.get("symbol") in self.instruments]
        return [{"id": "top-usdt-perps", "name": "Top USDT Perpetuals", "symbols": symbols}]

    def scripts(self):
        return []


def local_app_data():
    if sys.platform == "win32":
        return os.environ["LOCALAPPDATA"]
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support")
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def connection():
    addr = os.environ.get("OPENTRADER_PLUGIN_ADDR")
    if addr:
        host, port = addr.rsplit(":", 1)
        return host, int(port), os.environ["OPENTRADER_PLUGIN_ID"], os.environ["OPENTRADER_PLUGIN_TOKEN"]
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(local_app_data(), DEV_CONNECTION_FILE)
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    return c["host"], int(c["port"]), c["plugin"], c["token"]


class Plugin:
    def __init__(self, source):
        self.source = source
        self.sock = None
        self.send_lock = threading.Lock()
        self.tickers = set()
        self.alive = False

    def send(self, message):
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        with self.send_lock:
            self.sock.sendall(line)

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def log(self, message, level="info"):
        if self.alive:
            self.notify("log", {"level": level, "message": message})
        else:
            print(message, flush=True)

    def handle(self, method, params):
        source = self.source
        with source.lock:
            if method == "data.search":
                return {"symbols": source.search(params.get("query", ""))[:50]}
            if method == "data.symbolInfo":
                return source.symbol_info(params["ticker"])
            if method == "data.bars":
                return {"bars": source.bars(
                    params["ticker"], params["resolution"], int(params["from"]),
                    int(params["to"]), int(params.get("countBack", 500))
                )}
            if method == "data.events":
                return {"events": []}
        raise PluginError(f"Unknown method {method}", -32601)

    def on_request(self, message):
        try:
            result = self.handle(message["method"], message.get("params") or {})
            self.send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        except PluginError as exc:
            self.send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": exc.code, "message": str(exc)}})
        except (KeyError, TypeError, ValueError) as exc:
            self.send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32602, "message": f"Bad parameters: {exc}"}})
        except Exception as exc:
            self.send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": str(exc)}})

    def on_notification(self, method, params):
        if method == "plugin.configure":
            with self.source.lock:
                self.source.configure(params.get("settings", {}))
        elif method == "data.subscribe":
            self.tickers = set(params.get("tickers", []))

    def stream(self):
        while self.alive:
            try:
                if self.tickers:
                    with self.source.lock:
                        self.source._load_tickers()
                        symbols = sorted(self.tickers)
                    for ticker in symbols:
                        if not self.alive:
                            break
                        try:
                            with self.source.lock:
                                quote = self.source.quote(ticker)
                            self.notify("data.quote", quote)
                        except PluginError as exc:
                            self.log(f"{ticker}: {exc}", "warn")
                time.sleep(1)
            except OSError:
                return

    def run_once(self):
        host, port, plugin, token = connection()
        self.sock = socket.create_connection((host, port), timeout=10)
        reader = self.sock.makefile("r", encoding="utf-8", newline="\n")
        self.send({"jsonrpc": "2.0", "id": 1, "method": "hello",
                   "params": {"plugin": plugin, "token": token, "api": API, "version": PLUGIN_VERSION}})
        welcome = json.loads(reader.readline() or "{}")
        if "error" in welcome:
            raise PluginError(welcome["error"].get("message", "OpenTrader refused the plugin"))
        self.sock.settimeout(None)
        self.alive = True
        self.log(f"Connected to {welcome.get('result', {}).get('app', 'OpenTrader')} — Binance USDⓈ-M public data")
        with self.source.lock:
            lists = self.source.watchlists()
        if lists:
            self.notify("data.watchlists", {"watchlists": lists})
        threading.Thread(target=self.stream, daemon=True).start()
        for line in reader:
            if not line.strip():
                continue
            message = json.loads(line)
            if "method" in message and "id" in message:
                threading.Thread(target=self.on_request, args=(message,), daemon=True).start()
            elif "method" in message:
                self.on_notification(message["method"], message.get("params") or {})
        self.alive = False

    def run(self):
        started_by_app = "OPENTRADER_PLUGIN_ADDR" in os.environ
        while True:
            try:
                self.run_once()
                print("OpenTrader closed the connection", flush=True)
            except PluginError as exc:
                print(f"Plugin error: {exc}", flush=True)
            except (OSError, ValueError) as exc:
                print(f"Not connected: {exc}", flush=True)
            self.alive = False
            if started_by_app:
                sys.exit(1)
            time.sleep(3)


if __name__ == "__main__":
    Plugin(Source()).run()
