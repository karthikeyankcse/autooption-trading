import time
import math
import threading
import requests
import sys
import os
from datetime import datetime, timedelta, time as dtime
from collections import defaultdict
import pytz

try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init(autoreset=True)
    HAS_COLOR = True
except ImportError:
    HAS_COLOR = False
    class Fore:
        GREEN = YELLOW = RED = CYAN = WHITE = MAGENTA = BLUE = ""
    class Style:
        BRIGHT = RESET_ALL = DIM = ""

IST = pytz.timezone("Asia/Kolkata")

import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from signal_history import SignalHistoryLogger, SignalRecord
    _hist = SignalHistoryLogger()
    HAS_HISTORY = True
    print("  ✅ Signal History tracker loaded")
except Exception:
    HAS_HISTORY = False
    class SignalRecord: pass
    class _HistStub:
        path = "N/A"
        def log_signal(self, *a, **k): pass
        def update_live(self, *a, **k): pass
        def close_signal(self, *a, **k): return None
        def save_all_open(self, *a, **k): pass
    _hist = _HistStub()

# ─────────────────────────────────────────────────────
# ⚙️  TELEGRAM BOT COMMANDS
# ─────────────────────────────────────────────────────
# Supported commands (send from your Telegram chat):
#   /settoken <new_token>   — Update Upstox access token live
#   /setfile                — Reply with this command + attach new .py file to replace script
#   /status                 — Check if scanner is running
#   /restart                — Restart the scanner process
# ─────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────
# ⚙️  CONFIG
# ─────────────────────────────────────────────────────
CONFIG = {
    # ── Upstox credentials ──
    "api_key"       : "YOUR_UPSTOX_API_KEY",
    "api_secret"    : "YOUR_UPSTOX_API_SECRET",
    "access_token"  : os.environ.get("UPSTOX_ACCESS_TOKEN",
                      "eyJ0eXAiOiJKV1QiLCJrZXlfaWQiOiJza192MS4wIiwiYWxnIjoiSFMyNTYifQ.eyJzdWIiOiI1SkNYUTYiLCJqdGkiOiI2YTIwZjNiMWI5ODBmNTJiZTA4NjlmMmYiLCJpc011bHRpQ2xpZW50IjpmYWxzZSwiaXNQbHVzUGxhbiI6ZmFsc2UsImlhdCI6MTc4MDU0NDQzMywiaXNzIjoidWRhcGktZ2F0ZXdheS1zZXJ2aWNlIiwiZXhwIjoxNzgwNjEwNDAwfQ.0JPJFuEJuMSGl4tKB07eRNhnKBmXPUCfbzchoC4wViM"),

    # ── Telegram Primary ──
    "telegram_token"    : "YOUR_TELEGRAM_BOT_TOKEN",
    "telegram_chat_id"  : "YOUR_TELEGRAM_CHAT_ID",

    # ── Telegram Secondary ──
    "telegram_token_2"  : "YOUR_TELEGRAM_BOT_TOKEN_2",
    "telegram_chat_id_2": "YOUR_TELEGRAM_CHAT_ID_2",


    # ── Time windows ──
    "entry_start"     : dtime(9, 15),   # Signals start firing
    "entry_end"       : dtime(14, 0),   # No new entries after this
    "force_exit"      : dtime(15, 15),  # Force close all trades

    # ── Normal EMA ──
    "ema_fast"      : 9,
    "ema_slow"      : 21,

    # ── RSI (FIX 1 applied) ──
    "rsi_period"    : 14,
    "rsi_bull_min"  : 38,
    "rsi_bull_max"  : 70,   # FIX 1: was 75
    "rsi_bear_min"  : 30,   # FIX 1: was 25
    "rsi_bear_max"  : 62,

    # ── Signal filters ──
    "vix_max"             : 20.0,
    "volume_spike_mult"   : 2.0,
    "min_ema_gap_pct"     : 0.03,
    "min_prob_threshold"  : 75,
    "min_prob_block"      : 70,   # Hard block below this

    # ── Cooldown ──
    "signal_cooldown_secs": 300,  # 5 minutes

    # ── Trade levels ──
    "target_pct"  : 50,
    "stoploss_pct": 30,

    # ── Misc ──
    "candle_minutes"     : 5,
    "strike_gap"         : 50,
    "entry_tolerance_pct": 3.0,
}

# ─────────────────────────────────────────────────────
# GLOBAL STATE
# ─────────────────────────────────────────────────────
state = {
    "spot_price"      : 0.0,
    "option_price"    : 0.0,
    "option_oi"       : 0,
    "option_volume"   : 0,
    "india_vix"       : 0.0,
    "pcr"             : 1.0,
    "connected"       : False,
    "last_tick_time"  : None,
    # PDH/PDL
    "pdh"             : 0.0,
    "pdl"             : 0.0,
    "opening_gap_pct" : 0.0,
}

import builtins as _builtins
_builtins._scanner_state = state

# ─────────────────────────────────────────────────────
# MODE DETECTION — single Normal mode
# ─────────────────────────────────────────────────────
MODE_LABELS = {
    "MODE_NORMAL"   : "🎯 Normal Mode   (9:15–14:00)",
}

def get_scanner_mode(current_time: dtime) -> str:
    """Always returns MODE_NORMAL (ORB and FastEMA modes removed)."""
    return "MODE_NORMAL"

# ─────────────────────────────────────────────────────
# TELEGRAM
# ─────────────────────────────────────────────────────
def send_telegram(message: str):
    """Send to all configured Telegram accounts in background thread."""
    recipients = [
        (CONFIG["telegram_token"],   CONFIG["telegram_chat_id"]),
        (CONFIG["telegram_token_2"], CONFIG["telegram_chat_id_2"]),
    ]
    def _send():
        for token, chat_id in recipients:
            try:
                url  = f"https://api.telegram.org/bot{token}/sendMessage"
                data = {"chat_id": chat_id, "text": message, "parse_mode": "HTML"}
                requests.post(url, data=data, timeout=5)
            except Exception:
                pass
    threading.Thread(target=_send, daemon=True).start()


def telegram_signal(contract, direction, spot, opt_px, target, sl, prob,
                    now, vix, rsi, ema_f, ema_s, ladder=None, best=None,
                    mode="MODE_NORMAL", atr_info=None):
    arrow    = "📈" if direction == "CE" else "📉"
    action   = "BUY CALL (CE)" if direction == "CE" else "BUY PUT (PE)"
    prob_bar = "🟢" if prob >= 65 else "🟡" if prob >= 50 else "🔴"
    mode_tag = "Normal"

    # Contract recommendation
    if prob >= CONFIG["min_prob_threshold"]:
        rec_line = "✅ <b>RECOMMENDED — TAKE THIS TRADE</b>"
    else:
        rec_line = "⚠️  <b>BELOW 75% — OBSERVE ONLY</b>"

    # SL/Target labels
    if atr_info:
        sl_pct_s  = f"{atr_info['sl_pct']:.1f}"
        tgt_pct_s = f"{atr_info['tgt_pct']:.1f}"
        atr_line  = (f"📐 Spot ATR: {atr_info['spot_atr']}pts → "
                     f"Opt ATR: {atr_info['opt_atr']}pts  (1:2 RR)")
    else:
        sl_pct_s  = f"{CONFIG['stoploss_pct']}"
        tgt_pct_s = f"{CONFIG['target_pct']}"
        atr_line  = ""

    ladder_text = ""
    if ladder:
        ladder_text = "\n📊 <b>PROBABILITY LADDER</b>\n" + "─" * 35 + "\n"
        for row in ladder:
            marker   = " ←" if row["is_base"] else ""
            time_str = f"{row['min_mins']}–{row['max_mins']}m"
            ladder_text += (f"{row['emoji']} +{row['pct']}%  ₹{row['exit_price']:>8.2f}  "
                            f"{row['prob']:>4}%  {time_str:>8}  {row['deadline']:>8}{marker}\n")
        ladder_text += "─" * 35 + "\n"

    best_text = ""
    if best:
        best_text = (f"💡 <b>Best: +{best['pct']}% → ₹{best['exit_price']} "
                     f"({best['prob']}%) by {best['deadline']}</b>\n")

    msg = (
        f"{arrow} <b>NIFTY SIGNAL [{mode_tag}]</b>\n"
        f"{'─'*30}\n"
        f"⏰ Time      : {now.strftime('%H:%M:%S')}\n"
        f"📋 Contract  : {contract['display']}\n"
        f"🎯 Direction : {action}\n"
        f"{rec_line}\n"
        f"{'─'*30}\n"
        f"📍 NIFTY Spot : ₹{spot:.2f}\n"
        f"💰 Entry      : ₹{opt_px:.2f}\n"
        f"🛑 Stop Loss  : ₹{sl:.2f}  (-{sl_pct_s}%)\n"
        f"🎯 Target     : ₹{target:.2f}  (+{tgt_pct_s}%)\n"
        f"{atr_line}\n"
        f"{'─'*30}\n"
        f"{ladder_text}{best_text}"
        f"{'─'*30}\n"
        f"{prob_bar} Probability : {prob:.1f}%\n"
        f"📊 RSI        : {rsi:.1f}\n"
        f"⚡ VIX        : {vix:.1f}\n"
        f"{'─'*30}\n"
        f"⚡ <b>Open Zerodha NOW</b>\n"
        f"⚡ Accept up to ₹{opt_px * 1.03:.2f} (3% tolerance)"
    )
    send_telegram(msg)


def telegram_exit(reason, opt_px, entry_px, now, contract):
    pnl_pct = (opt_px - entry_px) / entry_px * 100
    emoji   = "✅" if pnl_pct > 0 else "❌"
    sign    = "+" if pnl_pct > 0 else ""
    msg = (
        f"{emoji} <b>EXIT ALERT — {reason}</b>\n"
        f"{'─'*30}\n"
        f"⏰ Time  : {now.strftime('%H:%M:%S')}\n"
        f"📋 Contract : {contract['display']}\n"
        f"💰 Entry : ₹{entry_px:.2f}\n"
        f"💰 Exit  : ₹{opt_px:.2f}\n"
        f"📊 P&L   : {sign}{pnl_pct:.1f}%\n"
    )
    send_telegram(msg)


def telegram_startup(ce_contract, pe_contract, spot, vix):
    msg = (
        f"🚀 <b>NIFTY Dual Scanner v4 Started</b>\n"
        f"{'─'*30}\n"
        f"📈 CE: {ce_contract['display']}  ₹{ce_contract.get('premium', 0):.2f}\n"
        f"📉 PE: {pe_contract['display']}  ₹{pe_contract.get('premium', 0):.2f}\n"
        f"📍 NIFTY: ₹{spot:.2f}  |  VIX: {vix:.1f}\n"
        f"{'─'*30}\n"
        f"🎯 Normal EMA9/21 : 9:15 AM–2:00 PM\n"
        f"{'─'*30}\n"
        f"Scanner is live 👀  (Auto-trade ≥75%)"
    )
    send_telegram(msg)

# ─────────────────────────────────────────────────────
# UPSTOX API
# ─────────────────────────────────────────────────────
def get_upstox_headers():
    return {
        "Authorization": f"Bearer {CONFIG['access_token']}",
        "Accept"       : "application/json",
    }


def fetch_nifty_spot() -> float:
    try:
        url    = "https://api.upstox.com/v2/market-quote/ltp"
        params = {"instrument_key": "NSE_INDEX|Nifty 50"}
        resp   = requests.get(url, headers=get_upstox_headers(), params=params, timeout=8)
        data   = resp.json()
        return float(data["data"]["NSE_INDEX:Nifty 50"]["last_price"])
    except Exception:
        return state["spot_price"]


def fetch_ltp(instrument_key: str) -> float:
    """Fetch single LTP. Returns 0 on failure."""
    try:
        url    = "https://api.upstox.com/v2/market-quote/ltp"
        params = {"instrument_key": instrument_key}
        resp   = requests.get(url, headers=get_upstox_headers(), params=params, timeout=5)
        data   = resp.json()
        if "data" in data and data["data"]:
            return float(list(data["data"].values())[0].get("last_price", 0))
    except Exception:
        pass
    return 0.0


def fetch_option_price(instrument_key: str) -> dict:
    for attempt in range(3):
        try:
            url    = "https://api.upstox.com/v2/market-quote/quotes"
            params = {"instrument_key": instrument_key}
            resp   = requests.get(url, headers=get_upstox_headers(), params=params, timeout=8)
            data   = resp.json()
            if "data" in data and data["data"]:
                item = list(data["data"].values())[0]
                ltp  = float(item.get("last_price", 0))
                if ltp > 0:
                    return {"ltp": ltp,
                            "oi"    : int(item.get("oi", 0)),
                            "volume": int(item.get("volume", 0))}
            # Fallback to ltp endpoint
            ltp = fetch_ltp(instrument_key)
            if ltp > 0:
                return {"ltp": ltp, "oi": 0, "volume": 0}
            return {"ltp": state["option_price"], "oi": 0, "volume": 0}
        except requests.exceptions.Timeout:
            if attempt < 2:
                time.sleep(0.3)
                continue
            return {"ltp": state["option_price"], "oi": 0, "volume": 0}
        except Exception:
            return {"ltp": state["option_price"], "oi": 0, "volume": 0}
    return {"ltp": state["option_price"], "oi": 0, "volume": 0}


def fetch_india_vix() -> float:
    try:
        url    = "https://api.upstox.com/v2/market-quote/ltp"
        params = {"instrument_key": "NSE_INDEX|India VIX"}
        resp   = requests.get(url, headers=get_upstox_headers(), params=params, timeout=5)
        data   = resp.json()
        return float(data["data"]["NSE_INDEX:India VIX"]["last_price"])
    except Exception:
        return state["india_vix"] or 15.0


def fetch_option_chain_pcr(expiry_str: str) -> float:
    try:
        url    = "https://api.upstox.com/v2/option/chain"
        params = {"instrument_key": "NSE_INDEX|Nifty 50", "expiry_date": expiry_str}
        resp   = requests.get(url, headers=get_upstox_headers(), params=params, timeout=10)
        data   = resp.json()
        total_ce = total_pe = 0
        for item in data.get("data", []):
            ce = item.get("call_options", {}).get("market_data", {})
            pe = item.get("put_options",  {}).get("market_data", {})
            total_ce += ce.get("oi", 0)
            total_pe += pe.get("oi", 0)
        if total_ce == 0:
            return 1.0
        return round(total_pe / total_ce, 2)
    except Exception:
        return state["pcr"] or 1.0


def build_auto_key_cache() -> dict:
    cache = {}
    try:
        print("  🔄 Auto-fetching all NIFTY contract keys...")
        url_exp    = "https://api.upstox.com/v2/option/contract"
        params_exp = {"instrument_key": "NSE_INDEX|Nifty 50"}
        resp_exp   = requests.get(url_exp, headers=get_upstox_headers(),
                                  params=params_exp, timeout=10)
        data_exp   = resp_exp.json()
        if "data" not in data_exp or not data_exp["data"]:
            print("  ⚠  Could not fetch expiries")
            return cache
        expiries = sorted(set(item["expiry"] for item in data_exp["data"]))[:4]
        print(f"  📅 Found expiries: {', '.join(expiries)}")
        for expiry_str in expiries:
            for attempt in range(3):
                try:
                    if attempt > 0:
                        time.sleep(2 * attempt)
                        print(f"  🔄 Retry {attempt} for {expiry_str}...")
                    url_chain    = "https://api.upstox.com/v2/option/chain"
                    params_chain = {"instrument_key": "NSE_INDEX|Nifty 50",
                                    "expiry_date"   : expiry_str}
                    resp_chain   = requests.get(url_chain, headers=get_upstox_headers(),
                                                params=params_chain, timeout=15)
                    data_chain   = resp_chain.json()
                    if "data" not in data_chain or not data_chain["data"]:
                        break
                    expiry_dt  = datetime.strptime(expiry_str, "%Y-%m-%d")
                    expiry_fmt = expiry_dt.strftime("%d%b%Y").upper()
                    count      = 0
                    for item in data_chain["data"]:
                        strike = float(item.get("strike_price", 0))
                        if strike == 0:
                            continue
                        ce_key = item.get("call_options", {}).get("instrument_key", "")
                        if ce_key:
                            cache[f"{int(strike)}_CE_{expiry_fmt}"] = ce_key
                            count += 1
                        pe_key = item.get("put_options", {}).get("instrument_key", "")
                        if pe_key:
                            cache[f"{int(strike)}_PE_{expiry_fmt}"] = pe_key
                    print(f"  ✅ {expiry_str}: {count} strikes cached")
                    break
                except Exception as e:
                    if attempt == 2:
                        print(f"  ⚠  {expiry_str}: failed after 3 attempts — {e}")
            time.sleep(0.5)
        print(f"  ✅ Total keys cached: {len(cache)}")
        return cache
    except Exception as e:
        print(f"  ⚠  Auto cache failed: {e}")
        return cache


def get_next_tuesday(from_date=None):
    """NIFTY weekly expiry is Tuesday from Sep 2025."""
    if from_date is None:
        from_date = datetime.now()
    days_ahead = (1 - from_date.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return from_date + timedelta(days=days_ahead)


def estimate_premium(spot, strike, option_type, dte_days=5):
    iv        = 0.13
    T         = max(dte_days, 1) / 252
    intrinsic = max(0, spot - strike) if option_type == "CE" else max(0, strike - spot)
    time_val  = 0.4 * spot * iv * math.sqrt(T)
    return round(intrinsic + time_val, 2)

# ─────────────────────────────────────────────────────
# BACKGROUND REFRESH — VIX every 60s, PCR+OI every 5min
# ─────────────────────────────────────────────────────
def background_refresh(contract: dict):
    pcr_counter = 0
    expiry_str  = contract["expiry"].strftime("%Y-%m-%d")
    strike      = contract["strike"]
    otype       = contract["option_type"]
    while True:
        try:
            vix = fetch_india_vix()
            if vix > 0:
                state["india_vix"] = vix
            pcr_counter += 1
            if pcr_counter >= 5:
                pcr = fetch_option_chain_pcr(expiry_str)
                if pcr > 0:
                    state["pcr"] = pcr
                try:
                    url    = "https://api.upstox.com/v2/option/chain"
                    params = {"instrument_key": "NSE_INDEX|Nifty 50",
                              "expiry_date"   : expiry_str}
                    resp   = requests.get(url, headers=get_upstox_headers(),
                                          params=params, timeout=10)
                    data   = resp.json()
                    if "data" in data and data["data"]:
                        for item in data["data"]:
                            if abs(float(item.get("strike_price", 0)) - strike) < 1:
                                key_field = "call_options" if otype == "CE" else "put_options"
                                mkt       = item.get(key_field, {}).get("market_data", {})
                                oi_val    = int(mkt.get("oi", 0))
                                if oi_val > 0:
                                    prev_oi = state.get("option_oi", 0)
                                    state["option_oi"] = oi_val
                                    if prev_oi > 0:
                                        state["oi_change_pct"] = round(
                                            (oi_val - prev_oi) / prev_oi * 100, 2)
                                break
                except Exception:
                    pass
                pcr_counter = 0
        except Exception:
            pass
        time.sleep(60)

# ─────────────────────────────────────────────────────
# CANDLE BUILDER
# ─────────────────────────────────────────────────────
class CandleBuilder:
    def __init__(self, minutes=5):
        self.minutes       = minutes
        self.candles       = []
        self._open         = None
        self._high         = None
        self._low          = None
        self._close        = None
        self._volume       = 0
        self._candle_start = None

    def _get_slot(self, now):
        mins = (now.minute // self.minutes) * self.minutes
        return now.replace(minute=mins, second=0, microsecond=0)

    def push(self, price, volume, now):
        slot = self._get_slot(now)
        if self._candle_start is None:
            self._candle_start = slot
            self._open = self._high = self._low = self._close = price
            self._volume = volume
            return False
        if slot != self._candle_start:
            self.candles.append({
                "time"  : self._candle_start,
                "open"  : self._open,
                "high"  : self._high,
                "low"   : self._low,
                "close" : self._close,
                "volume": self._volume,
            })
            self._candle_start = slot
            self._open = self._high = self._low = self._close = price
            self._volume = volume
            return True
        self._high   = max(self._high, price)
        self._low    = min(self._low,  price)
        self._close  = price
        self._volume += volume
        return False

    def get_closes(self):
        c = [x["close"] for x in self.candles]
        if self._close is not None:
            c.append(self._close)
        return c

    def get_highs(self):
        h = [x["high"] for x in self.candles]
        if self._high is not None:
            h.append(self._high)
        return h

    def get_lows(self):
        l = [x["low"] for x in self.candles]
        if self._low is not None:
            l.append(self._low)
        return l

    def get_volumes(self):
        v = [x["volume"] for x in self.candles]
        if self._volume:
            v.append(self._volume)
        return v

# ─────────────────────────────────────────────────────
# HISTORICAL CANDLE PRELOADER
# ─────────────────────────────────────────────────────
def preload_historical_candles(spot_builder: CandleBuilder,
                                ce_builder : CandleBuilder,
                                ce_ikey    : str,
                                pe_builder : CandleBuilder = None,
                                pe_ikey    : str = "") -> int:
    """
    Load today's 5-min candles from 9:15 AM into builders.
    Whatever time you start the program, candles from 9:15 AM are
    fetched so EMA/RSI have full session history.
    Returns number of spot candles loaded.
    """
    def _load(instrument_key: str, builder: CandleBuilder, label: str) -> int:
        # Upstox V3 intraday endpoint — confirmed working format.
        # Interval must be "/minutes/5" not "/5minute".
        # Pipe character stays raw (not %7C) in the path.
        url = (f"https://api.upstox.com/v3/historical-candle"
               f"/intraday/{instrument_key}/minutes/5")

        for attempt in range(3):
            try:
                resp = requests.get(url, headers=get_upstox_headers(), timeout=10)

                if resp.status_code != 200:
                    print(f"  ⚠  Preload {label}: HTTP {resp.status_code} "
                          f"(attempt {attempt+1}/3)")
                    time.sleep(2)
                    continue

                data        = resp.json()
                candles_raw = data.get("data", {}).get("candles", [])

                if not candles_raw:
                    print(f"  ⚠  Preload {label}: no candles returned")
                    return 0

                # V3 returns newest-first — reverse to oldest-first
                candles_raw = list(reversed(candles_raw))

                loaded = []
                for c in candles_raw:
                    try:
                        ts = datetime.strptime(c[0][:19], "%Y-%m-%dT%H:%M:%S")
                        if ts.time() < dtime(9, 15):
                            continue
                        loaded.append({
                            "time"  : ts,
                            "open"  : float(c[1]),
                            "high"  : float(c[2]),
                            "low"   : float(c[3]),
                            "close" : float(c[4]),
                            "volume": int(c[5]) if len(c) > 5 else 0,
                        })
                    except Exception:
                        continue

                if not loaded:
                    print(f"  ⚠  Preload {label}: 0 candles after 9:15 filter")
                    return 0

                # Completed candles → builder.candles list
                # Last candle (still in-progress) → builder live state only
                # Prevents the last candle being double-counted on first live tick.
                builder.candles       = loaded[:-1]
                current               = loaded[-1]
                builder._candle_start = current["time"]
                builder._open         = current["open"]
                builder._high         = current["high"]
                builder._low          = current["low"]
                builder._close        = current["close"]
                builder._volume       = current["volume"]

                return len(loaded)

            except Exception as e:
                print(f"  ⚠  Preload {label} error (attempt {attempt+1}): {e}")
                if attempt < 2:
                    time.sleep(2)

        return 0

    spot_count = _load("NSE_INDEX|Nifty 50", spot_builder, "SPOT")

    ce_count = 0
    if ce_ikey and "|" in ce_ikey:
        ce_count = _load(ce_ikey, ce_builder, "CE")

    pe_count = 0
    if pe_builder is not None and pe_ikey and "|" in pe_ikey:
        pe_count = _load(pe_ikey, pe_builder, "PE")

    now_str = datetime.now().strftime("%H:%M")
    if spot_count > 0:
        print(f"  ✅ NIFTY spot  : {spot_count} candles loaded (9:15 AM → {now_str})")
    else:
        print("  ⚠  NIFTY spot  : 0 candles — will build live from current tick")
    if ce_count > 0:
        print(f"  ✅ CE option   : {ce_count} candles loaded (9:15 AM → {now_str})")
    if pe_count > 0:
        print(f"  ✅ PE option   : {pe_count} candles loaded (9:15 AM → {now_str})")

    return spot_count

# ─────────────────────────────────────────────────────
# INDICATORS
# ─────────────────────────────────────────────────────
class Indicators:

    @staticmethod
    def ema(values: list, period: int) -> list:
        if len(values) < period:
            return []
        k      = 2 / (period + 1)
        result = [sum(values[:period]) / period]
        for v in values[period:]:
            result.append(v * k + result[-1] * (1 - k))
        return result

    @staticmethod
    def rsi(values: list, period: int = 14) -> float:
        if len(values) < period + 1:
            return 50.0
        gains  = [max(0,  values[i] - values[i-1]) for i in range(1, len(values))]
        losses = [max(0, -values[i] + values[i-1]) for i in range(1, len(values))]
        avg_gain = sum(gains[-period:])  / period
        avg_loss = sum(losses[-period:]) / period
        if avg_loss == 0:
            return 100.0
        return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

    @staticmethod
    def vwap(candles: list) -> float:
        if not candles:
            return 0.0
        total_pv = sum(((c["high"]+c["low"]+c["close"])/3) * c["volume"]
                       for c in candles)
        total_v  = sum(c["volume"] for c in candles)
        return round(total_pv / total_v, 2) if total_v > 0 else 0.0

    @staticmethod
    def smc_pullback(closes, highs, lows, direction) -> bool:
        """SMC pullback — strict + 2 relaxed modes."""
        if len(closes) < 3 or len(highs) < 3 or len(lows) < 3:
            return False
        prev_high = highs[-2]; prev_low = lows[-2]
        curr_high = highs[-1]; curr_low = lows[-1]
        # Inside candle = not valid
        if curr_high <= prev_high and curr_low >= prev_low:
            return False
        if direction == "CE":
            if curr_low <= prev_low:
                return True
            if len(closes) >= 3 and closes[-1] > closes[-2] > closes[-3]:
                return True
            if curr_high > prev_high and closes[-1] > closes[-2]:
                return True
            return False
        else:
            if curr_high >= prev_high:
                return True
            if len(closes) >= 3 and closes[-1] < closes[-2] < closes[-3]:
                return True
            if curr_low < prev_low and closes[-1] < closes[-2]:
                return True
            return False

    @staticmethod
    def volume_spike(volumes: list, multiplier: float = 2.0) -> bool:
        if len(volumes) < 5:
            return False
        avg_vol = sum(volumes[-6:-1]) / 5
        if avg_vol == 0:
            return False
        return volumes[-1] >= avg_vol * multiplier

    @staticmethod
    def consecutive_bearish(closes: list, count: int = 3) -> bool:
        """FIX 3: True if last N closes are all lower than previous."""
        if len(closes) < count + 1:
            return False
        for i in range(len(closes)-count, len(closes)):
            if closes[i] >= closes[i-1]:
                return False
        return True

    @staticmethod
    def consecutive_bullish(closes: list, count: int = 3) -> bool:
        """FIX 3: True if last N closes are all higher than previous."""
        if len(closes) < count + 1:
            return False
        for i in range(len(closes)-count, len(closes)):
            if closes[i] <= closes[i-1]:
                return False
        return True

# ─────────────────────────────────────────────────────
# ATR-BASED DYNAMIC SL / TARGET
# ─────────────────────────────────────────────────────
def calc_atr_levels(entry_px: float, spot_builder: "CandleBuilder",
                    vix: float = 15.0, is_orb: bool = False,
                    orb_range_pts: float = 0.0) -> dict:
    """
    Compute SL and Target using ATR-based dynamic approach.

    Logic:
      1. Spot ATR = average (high - low) of last 5 spot candles
      2. Delta ≈ 0.48 for ATM options
      3. Option ATR = Spot ATR × delta
      4. SL     = entry - 1.0 × option_ATR   (floor 8%, cap 20%)
      5. Target = entry + 2.0 × option_ATR   (floor 15%, cap 40%)
      ORB override: Target = entry + ORB_range × 0.48 × 2
    """
    DELTA = 0.48
    SL_FLOOR_PCT    =  8.0
    SL_CAP_PCT      = 20.0
    TGT_FLOOR_PCT   = 15.0
    TGT_CAP_PCT     = 40.0

    # ── Step 1: Spot ATR from last 5 candles ──
    candles = spot_builder.candles
    if len(candles) >= 5:
        ranges   = [c["high"] - c["low"] for c in candles[-5:]]
        spot_atr = sum(ranges) / len(ranges)
    else:
        # Fallback: estimate from VIX
        # VIX is annualised vol; daily spot move ≈ spot × VIX/100/sqrt(252)
        # For 5-min candle range use ~1/6 of daily estimate
        daily_move = (state.get("spot_price", 24000) * vix / 100
                      / (252 ** 0.5))
        spot_atr   = daily_move / 6

    spot_atr = max(10.0, spot_atr)          # never below 10 pts

    # ── Step 2 & 3: Option ATR ──
    option_atr = spot_atr * DELTA
    option_atr = max(5.0, option_atr)       # minimum 5 pts

    # ── Step 4: SL with floor/cap ──
    sl_raw  = option_atr                    # 1.0 × option_ATR
    sl_min  = entry_px * SL_FLOOR_PCT / 100
    sl_max  = entry_px * SL_CAP_PCT   / 100
    sl_pts  = max(sl_min, min(sl_max, sl_raw))
    sl      = round(entry_px - sl_pts, 2)

    # ── Step 5: Target (always 1:2 RR) ──
    if is_orb and orb_range_pts > 0:
        tgt_pts_raw = orb_range_pts * DELTA * 2   # ORB measured-move
    else:
        tgt_pts_raw = sl_pts * 2                   # 1:2 RR

    tgt_min = entry_px * TGT_FLOOR_PCT / 100
    tgt_max = entry_px * TGT_CAP_PCT   / 100
    tgt_pts = max(tgt_min, min(tgt_max, tgt_pts_raw))
    target  = round(entry_px + tgt_pts, 2)

    sl_pct  = round(sl_pts  / entry_px * 100, 1)
    tgt_pct = round(tgt_pts / entry_px * 100, 1)

    return {
        "sl"       : sl,
        "target"   : target,
        "sl_pct"   : sl_pct,
        "tgt_pct"  : tgt_pct,
        "spot_atr" : round(spot_atr, 1),
        "opt_atr"  : round(option_atr, 1),
    }


# ─────────────────────────────────────────────────────
# ORB LOGIC
# ─────────────────────────────────────────────────────
class ORBLogic:
    """
    Opening Range Breakout logic.
    Range = high and low of first 3 candles (9:15–9:30 AM).
    Signal fires when spot breaks above range high or below range low.
    """

    @staticmethod
    def update_range(spot_builder: CandleBuilder):
        """Build ORB from candles before 9:30 AM.
        FIX 4: Called until orb_built is True (not just before 9:30).
        Falls back to any 1+ candle if 3 are unavailable (avoids staying 0).
        """
        orb_candles = [c for c in spot_builder.candles
                       if c["time"].time() < dtime(9, 30)]
        # Use all available pre-9:30 candles; require at least 1
        if len(orb_candles) >= CONFIG["orb_candles"]:
            state["orb_high"]  = max(c["high"]  for c in orb_candles)
            state["orb_low"]   = min(c["low"]   for c in orb_candles)
            state["orb_built"] = True
        elif len(orb_candles) >= 1 and datetime.now().time() >= dtime(9, 30):
            # Partial ORB: fewer than 3 candles but market is past 9:30 —
            # use what we have rather than leaving range at 0
            state["orb_high"]  = max(c["high"]  for c in orb_candles)
            state["orb_low"]   = min(c["low"]   for c in orb_candles)
            state["orb_built"] = True
            print(f"  ⚠  ORB built from {len(orb_candles)} candle(s) "
                  f"(partial): H={state['orb_high']:.2f}  L={state['orb_low']:.2f}")

    @staticmethod
    def check_signal(spot: float, current_time: dtime) -> str:
        """
        Returns 'CE', 'PE', or None.
        Only fires after 9:30 AM once ORB is built.
        """
        if not state["orb_built"]:
            return None
        if current_time < CONFIG["orb_signal_start"]:
            return None
        orb_high = state["orb_high"]
        orb_low  = state["orb_low"]
        buf      = CONFIG["orb_breakout_pct"] / 100
        if spot > orb_high * (1 + buf):
            return "CE"
        if spot < orb_low  * (1 - buf):
            return "PE"
        return None

    @staticmethod
    def get_prob(direction: str, spot: float, vix: float,
                 rsi_val, current_time: dtime, pcr: float) -> tuple:
        """Probability engine specifically for ORB signals."""
        score   = 55.0
        reasons = []

        orb_high  = state.get("orb_high", spot)
        orb_low   = state.get("orb_low",  spot)
        orb_range = orb_high - orb_low

        # ── Breakout strength ──
        if direction == "CE":
            bp = (spot - orb_high) / orb_high * 100
            if bp >= 0.3:
                score += 10
                reasons.append(f"✅ Strong ORB breakout +{bp:.2f}%       (+10%)")
            elif bp >= 0.15:
                score += 6
                reasons.append(f"✅ ORB breakout +{bp:.2f}%               (+6%)")
            else:
                score += 3
                reasons.append(f"〰️  Weak ORB breakout +{bp:.2f}%          (+3%)")
        else:
            bp = (orb_low - spot) / orb_low * 100
            if bp >= 0.3:
                score += 10
                reasons.append(f"✅ Strong ORB breakdown -{bp:.2f}%      (+10%)")
            elif bp >= 0.15:
                score += 6
                reasons.append(f"✅ ORB breakdown -{bp:.2f}%              (+6%)")
            else:
                score += 3
                reasons.append(f"〰️  Weak ORB breakdown -{bp:.2f}%         (+3%)")

        # ── ORB range width — wide range = more reliable ──
        range_pct = orb_range / spot * 100
        if range_pct >= 0.3:
            score += 5
            reasons.append(f"✅ Wide ORB range {range_pct:.2f}%             (+5%)")
        elif range_pct < 0.1:
            score -= 5
            reasons.append(f"❌ Narrow ORB range {range_pct:.2f}% — weak  (-5%)")

        # ── RSI (FIX 1 — hard cap 70 CE, floor 30 PE) ──
        if rsi_val is not None:
            if direction == "CE":
                if 40 <= rsi_val <= 65:
                    score += 6
                    reasons.append(f"✅ RSI {rsi_val:.1f} — ideal for CE         (+6%)")
                elif rsi_val > CONFIG["rsi_bull_max"]:   # > 70
                    score -= 12
                    reasons.append(f"❌ RSI {rsi_val:.1f} overbought — BLOCKED  (-12%)")
                elif rsi_val > 65:
                    score -= 5
                    reasons.append(f"〰️  RSI {rsi_val:.1f} elevated               (-5%)")
                else:
                    score += 2
                    reasons.append(f"〰️  RSI {rsi_val:.1f} acceptable             (+2%)")
            else:
                if 35 <= rsi_val <= 60:
                    score += 6
                    reasons.append(f"✅ RSI {rsi_val:.1f} — ideal for PE         (+6%)")
                elif rsi_val < CONFIG["rsi_bear_min"]:   # < 30
                    score -= 12
                    reasons.append(f"❌ RSI {rsi_val:.1f} oversold — BLOCKED    (-12%)")
                elif rsi_val < 35:
                    score -= 5
                    reasons.append(f"〰️  RSI {rsi_val:.1f} low                    (-5%)")
                else:
                    score += 2
                    reasons.append(f"〰️  RSI {rsi_val:.1f} acceptable             (+2%)")

        # ── VIX ──
        if vix > 0:
            if vix < 15:
                score += 4
                reasons.append(f"✅ VIX {vix:.1f} calm market            (+4%)")
            elif vix < 18:
                score += 2
                reasons.append(f"✅ VIX {vix:.1f} moderate              (+2%)")
            else:
                score -= 4
                reasons.append(f"❌ VIX {vix:.1f} elevated              (-4%)")

        # ── PCR ──
        if direction == "CE" and pcr > 1.1:
            score += 3
            reasons.append(f"✅ PCR {pcr:.2f} bullish bias           (+3%)")
        elif direction == "PE" and pcr < 0.9:
            score += 3
            reasons.append(f"✅ PCR {pcr:.2f} bearish bias           (+3%)")
        else:
            score += 1
            reasons.append(f"〰️  PCR {pcr:.2f} neutral                (+1%)")

        # ── Time bonus — earlier ORB = stronger ──
        if dtime(9, 30) <= current_time <= dtime(10, 0):
            score += 5
            reasons.append("✅ Early ORB window 9:30–10:00     (+5%)")
        else:
            score += 2
            reasons.append("〰️  Late ORB window 10:00–10:15    (+2%)")

        # ORB mode slight penalty — less confirmation than EMA
        score -= 5
        reasons.append("〰️  ORB mode — less EMA confirmation (-5%)")

        score = max(30.0, min(82.0, score))
        return round(score, 1), reasons

# ─────────────────────────────────────────────────────
# PROBABILITY ENGINE (FIX 1 applied throughout)
# ─────────────────────────────────────────────────────
class ProbabilityEngine:

    @staticmethod
    def calculate(rsi, cross_up, cross_down, iv_pct, oi_change_pct,
                  direction, time_of_day, candle_count, vwap_confirm,
                  vwap_val, vol_spike, smc_valid, vix, pcr,
                  ema_gap_pct=0.0, mode="MODE_NORMAL") -> tuple:
        score   = 50.0
        reasons = []

        # ── SMC pullback ──
        if smc_valid:
            score += 10
            reasons.append("✅ SMC valid pullback confirmed       (+10%)")
        else:
            score -= 5
            reasons.append("⚠️  SMC pullback weak                 (-5%)")

        # ── EMA crossover ──
        if (direction == "CE" and cross_up) or (direction == "PE" and cross_down):
            score += 8
            reasons.append("✅ Fresh EMA crossover                (+8%)")
        else:
            score -= 3
            reasons.append("〰️  Riding existing trend             (-3%)")

        # ── RSI (FIX 1 — harder overbought/oversold penalty) ──
        if direction == "CE":
            if 45 <= rsi <= 65:
                score += 6
                reasons.append(f"✅ RSI {rsi:.1f} ideal bull zone          (+6%)")
            elif rsi > CONFIG["rsi_bull_max"]:  # > 70 — FIX 1
                score -= 12
                reasons.append(f"❌ RSI {rsi:.1f} overbought — BLOCKED    (-12%)")
            elif rsi > 65:
                score -= 5
                reasons.append(f"〰️  RSI {rsi:.1f} elevated                 (-5%)")
            else:
                score += 2
                reasons.append(f"〰️  RSI {rsi:.1f} acceptable               (+2%)")
        else:
            if 35 <= rsi <= 55:
                score += 6
                reasons.append(f"✅ RSI {rsi:.1f} ideal bear zone          (+6%)")
            elif rsi < CONFIG["rsi_bear_min"]:  # < 30 — FIX 1
                score -= 12
                reasons.append(f"❌ RSI {rsi:.1f} oversold — BLOCKED      (-12%)")
            elif rsi < 35:
                score -= 5
                reasons.append(f"〰️  RSI {rsi:.1f} low                      (-5%)")
            else:
                score += 2
                reasons.append(f"〰️  RSI {rsi:.1f} acceptable               (+2%)")

        # ── IV percentile ──
        if iv_pct < 40:
            score += 7
            reasons.append(f"✅ IV% {iv_pct:.0f} cheap premiums           (+7%)")
        elif iv_pct < 55:
            score += 3
            reasons.append(f"〰️  IV% {iv_pct:.0f} moderate                 (+3%)")
        elif iv_pct < 65:
            score -= 6 if direction == "CE" else 4
            reasons.append(f"❌ IV% {iv_pct:.0f} expensive                 (-6%)")
        else:
            score -= 12 if direction == "CE" else 5
            reasons.append(f"❌ IV% {iv_pct:.0f} very expensive           (-12%)")

        # ── OI change ──
        if oi_change_pct >= 8:
            score += 7
            reasons.append(f"✅ OI buildup {oi_change_pct:.1f}% strong          (+7%)")
        elif oi_change_pct >= 4:
            score += 4
            reasons.append(f"✅ OI buildup {oi_change_pct:.1f}%                (+4%)")
        elif oi_change_pct > 0:
            score += 1
            reasons.append(f"〰️  OI change {oi_change_pct:.1f}% weak            (+1%)")
        elif oi_change_pct == 0:
            reasons.append("〰️  OI unavailable — neutral           (0%)")
        else:
            score -= 6
            reasons.append(f"❌ OI declining {oi_change_pct:.1f}%               (-6%)")

        # ── VWAP ──
        if vwap_val > 0 and vwap_confirm:
            score += 6
            reasons.append("✅ Price confirms VWAP direction      (+6%)")
        elif vwap_val > 0 and not vwap_confirm:
            score -= 3
            reasons.append("❌ Price against VWAP                 (-3%)")
        else:
            score -= 2
            reasons.append("〰️  VWAP not available                (-2%)")

        # ── Volume spike ──
        if vol_spike:
            score += 5
            reasons.append("✅ Volume spike detected              (+5%)")
        else:
            score += 1
            reasons.append("〰️  Normal volume                     (+1%)")

        # ── EMA gap strength ──
        if ema_gap_pct >= 0.10:
            score += 5
            reasons.append(f"✅ Strong EMA gap {ema_gap_pct:.2f}%            (+5%)")
        elif ema_gap_pct >= 0.04:
            score += 2
            reasons.append(f"〰️  Moderate EMA gap {ema_gap_pct:.2f}%         (+2%)")
        else:
            score -= 6
            reasons.append(f"❌ Weak EMA gap {ema_gap_pct:.2f}% — choppy     (-6%)")

        # ── VIX ──
        if vix < 13:
            score += 4
            reasons.append(f"✅ VIX {vix:.1f} very calm market         (+4%)")
        elif vix < 17:
            score += 2
            reasons.append(f"✅ VIX {vix:.1f} calm market              (+2%)")
        else:
            score -= 2
            reasons.append(f"〰️  VIX {vix:.1f} slightly elevated        (-2%)")

        # ── PCR ──
        if direction == "CE" and pcr > 1.0:
            score += 3
            reasons.append(f"✅ PCR {pcr:.2f} bullish bias             (+3%)")
        elif direction == "PE" and pcr < 0.9:
            score += 3
            reasons.append(f"✅ PCR {pcr:.2f} bearish bias             (+3%)")
        else:
            score += 1
            reasons.append(f"〰️  PCR {pcr:.2f} neutral                  (+1%)")

        # ── Time of day ──
        if dtime(9, 45) <= time_of_day <= dtime(11, 30):
            score += 5
            reasons.append("✅ Best trading window 9:45–11:30    (+5%)")
        elif time_of_day >= dtime(13, 30):
            score -= 5
            reasons.append("❌ Late entry — theta risk high       (-5%)")
        else:
            score += 2
            reasons.append("〰️  Acceptable entry time             (+2%)")

        # ── Candle count ──
        if candle_count >= 20:
            score += 3
            reasons.append(f"✅ {candle_count} candles — good history      (+3%)")
        elif candle_count < 10:
            score -= 4
            reasons.append(f"❌ Only {candle_count} candles — too early    (-4%)")

        # ── Trend continuation ──
        same_dir_count = state.get("same_dir_signal_count", 0)
        last_dir       = state.get("last_signal_dir", "")
        if last_dir == direction and same_dir_count >= 3:
            score += 8
            reasons.append(f"✅ Strong trend — {same_dir_count}x same dir       (+8%)")
        elif last_dir == direction and same_dir_count == 2:
            score += 4
            reasons.append("✅ Trend confirmed — 2x same dir      (+4%)")
        elif last_dir == direction and same_dir_count == 1:
            score += 2
            reasons.append("〰️  Trend building — 1x same dir      (+2%)")

        score = max(30.0, min(85.0, score))
        return round(score, 1), reasons

# ─────────────────────────────────────────────────────
# DISPLAY
# ─────────────────────────────────────────────────────
def clear_line():
    sys.stdout.write("\r" + " " * 130 + "\r")
    sys.stdout.flush()


def estimate_time_to_target(pct, entry, spot, vix, entry_time):
    required_points = (spot * pct * 0.015) / 100
    vix_factor = 0.5 if vix >= 20 else 0.7 if vix >= 18 else 1.0 if vix >= 15 else 1.5
    t = entry_time.time()
    if dtime(9, 30) <= t <= dtime(11, 30):
        tod_factor = 0.8
    elif dtime(11, 30) < t <= dtime(13, 0):
        tod_factor = 1.0
    elif dtime(13, 0) < t <= dtime(14, 0):
        tod_factor = 1.3
    else:
        tod_factor = 1.8
    base_mins   = required_points * (60 / 50) * vix_factor * tod_factor
    min_mins    = max(5,  round(base_mins * 0.6))
    max_mins    = max(15, round(base_mins * 1.8))
    deadline_dt = entry_time + timedelta(minutes=max_mins)
    force_exit  = entry_time.replace(hour=15, minute=15, second=0)
    is_risky    = deadline_dt >= force_exit
    deadline_str = f">{force_exit.strftime('%H:%M')} ⚠️" if is_risky \
                   else deadline_dt.strftime("%H:%M")
    return min_mins, max_mins, deadline_str, is_risky


def build_probability_ladder(entry, base_prob, spot=0, vix=15, entry_time=None):
    if entry_time is None:
        entry_time = datetime.now()
    if spot == 0:
        spot = entry * 130
    ladder = []
    for pct in [10, 20, 30, 40, 50, 60, 70, 80, 100]:
        exit_price = round(entry * (1 + pct / 100), 2)
        profit     = round(exit_price - entry, 2)
        prob       = round(max(15, min(92, base_prob - (pct - 50) * 0.65)))
        min_m, max_m, deadline, is_risky = estimate_time_to_target(
            pct, entry, spot, vix, entry_time)
        if prob >= 75 and not is_risky:
            emoji = "✅"; rating = "Strong"
        elif prob >= 65 and not is_risky:
            emoji = "✅"; rating = "Good"
        elif is_risky:
            emoji = "⚠️"; rating = "Risky"
        else:
            emoji = "❌"; rating = "Weak"
        ladder.append({
            "pct": pct, "exit_price": exit_price, "profit": profit,
            "prob": prob, "min_mins": min_m, "max_mins": max_m,
            "deadline": deadline, "is_risky": is_risky,
            "rating": rating, "emoji": emoji, "is_base": pct == 50,
        })
    safe = [l for l in ladder if not l["is_risky"] and l["prob"] >= 65]
    best = max(safe, key=lambda x: x["prob"]) if safe else ladder[0]
    return ladder, best


def print_signal_box(contract, now, spot, opt_px, target, sl, prob, reasons,
                     direction, ema_f, ema_s, rsi, vix, pcr, vwap_val, mode,
                     atr_info=None):
    w          = 76
    color      = Fore.GREEN if direction == "CE" else Fore.RED
    mode_label = "Normal"
    ladder, best = build_probability_ladder(opt_px, prob, spot, vix, now)

    # ── ATR display values ──
    if atr_info:
        sl_pct_s   = f"{atr_info['sl_pct']:.1f}"
        tgt_pct_s  = f"{atr_info['tgt_pct']:.1f}"
        atr_label  = (f"Spot ATR:{atr_info['spot_atr']}pts  "
                      f"Opt ATR:{atr_info['opt_atr']}pts  1:2 RR")
    else:
        sl_pct_s  = f"{CONFIG['stoploss_pct']}"
        tgt_pct_s = f"{CONFIG['target_pct']}"
        atr_label = "Fixed levels"

    # ── Contract recommendation line ──
    rec_color  = Fore.GREEN + Style.BRIGHT if prob >= CONFIG["min_prob_threshold"] \
                 else Fore.YELLOW + Style.BRIGHT
    rec_tag    = "✅ RECOMMENDED — TAKE THIS TRADE" \
                 if prob >= CONFIG["min_prob_threshold"] \
                 else "⚠️  BELOW 75% — OBSERVE ONLY"

    print(f"\n\n{color}{Style.BRIGHT}")
    print(f"  ╔{'═'*w}╗")
    print(f"  ║{'  🎯  SIGNAL DETECTED  [' + mode_label + ']  ':^{w}}║")
    print(f"  ╠{'═'*w}╣")
    print(f"  ║  Time       : {now.strftime('%H:%M:%S'):<{w-15}}║")

    # ── CONTRACT RECOMMENDATION (Fix 1) ──
    print(f"  ╠{'─'*w}╣")
    rec_line = f"  📋 TRADE : {contract['display']}"
    print(f"{rec_color}  ╠{'═'*w}╣")
    print(f"  ║  📋 CONTRACT   : {contract['display']:<{w-20}}║")
    dir_txt = "📈 BUY CALL (CE)" if direction == "CE" else "📉 BUY PUT (PE)"
    print(f"  ║  🎯 DIRECTION  : {dir_txt:<{w-20}}║")
    print(f"  ║  {rec_tag:<{w-3}}║{Style.RESET_ALL}{color}{Style.BRIGHT}")
    print(f"  ╠{'─'*w}╣")

    print(f"  ║  NIFTY SPOT : ₹{spot:<{w-16}.2f}║")
    print(f"  ║  ENTRY      : ₹{opt_px:<{w-16}.2f}║")
    print(f"  ║  STOP LOSS  : ₹{sl:<10.2f}  (-{sl_pct_s}%)  "
          f"Risk: ₹{opt_px - sl:.2f}{'':>{w-49}}║")
    print(f"  ║  TARGET     : ₹{target:<10.2f}  (+{tgt_pct_s}%)  "
          f"RR 1:2{'':>{w-44}}║")
    print(f"  ║  {atr_label:<{w-3}}║")
    print(f"  ║  VWAP       : ₹{vwap_val:<{w-16}.2f}║")
    print(f"  ║  VIX        : {vix:<{w-15}.1f}║")
    print(f"  ║  PCR        : {pcr:<{w-15}.2f}║")
    print(f"  ╠{'─'*w}╣")
    bar_len = 30
    filled  = int(bar_len * prob / 100)
    bar     = "█" * filled + "░" * (bar_len - filled)
    p_color = Fore.GREEN if prob >= 65 else Fore.YELLOW if prob >= 50 else Fore.RED
    print(f"  ║  BASE PROB  : {p_color}{prob:>5.1f}%  [{bar}]{color}{'':>{w-54}}║")
    print(f"  ╠{'─'*w}╣")
    print(f"  ║  {'PROBABILITY LADDER + TIME ESTIMATE':^{w}}║")
    print(f"  ╠{'─'*w}╣")
    print(f"  ║  {'Exit':>5}  {'Price':>9}  {'Prob':>5}  {'Est.Time':>10}  "
          f"{'Deadline':>8}  {'Profit':>8}  {'Rating':<10}║")
    print(f"  ║  {'─'*5}  {'─'*9}  {'─'*5}  {'─'*10}  {'─'*8}  {'─'*8}  {'─'*10}║")
    for row in ladder:
        marker = " ←" if row["is_base"] else "  "
        p_c    = Fore.GREEN if row["prob"] >= 75 else \
                 Fore.YELLOW if row["prob"] >= 50 else Fore.RED
        dead_c = Fore.RED if row["is_risky"] else color
        t_str  = f"{row['min_mins']}–{row['max_mins']}m"
        print(f"  ║  {'+'+str(row['pct'])+'%':>5}  ₹{row['exit_price']:>8.2f}  "
              f"{p_c}{row['prob']:>4}%{color}  {t_str:>10}  "
              f"{dead_c}{row['deadline']:>8}{color}  "
              f"₹{row['profit']:>7.2f}  {row['emoji']} {row['rating']:<8}{marker}║")
    print(f"  ╠{'─'*w}╣")
    print(f"  ║  SL -{sl_pct_s}%  ₹{sl:.2f}  Target +{tgt_pct_s}%  ₹{target:.2f}"
          f"  Risk: ₹{opt_px-sl:.2f}{'':>{w-64}}║")
    print(f"  ║  💡 Best: +{best['pct']}% → ₹{best['exit_price']} | "
          f"{best['prob']}% prob | by {best['deadline']}{'':>{w-62}}║")
    print(f"  ╠{'─'*w}╣")
    print(f"  ║  SIGNAL BREAKDOWN:{'':<{w-20}}║")
    for r in reasons[:6]:
        print(f"  ║    {r:<{w-5}}║")
    print(f"  ╠{'─'*w}╣")
    ema_f_s = f"{ema_f:.1f}" if ema_f else "N/A"
    ema_s_s = f"{ema_s:.1f}" if ema_s else "N/A"
    rsi_s   = f"{rsi:.1f}"   if rsi   else "N/A"
    print(f"  ║  EMA_F={ema_f_s}  EMA_S={ema_s_s}  RSI={rsi_s}  "
          f"Mode={mode_label}{'':>{w-50}}║")
    print(f"  ╚{'═'*w}╝{Style.RESET_ALL}")
    tol = opt_px * CONFIG["entry_tolerance_pct"] / 100
    print(f"\n  {Fore.YELLOW}⚡ Open Zerodha NOW and buy {contract['display']}")
    print(f"  ⚡ Accept price up to ₹{opt_px + tol:.2f} (within 3% of signal)")
    print(f"  ⚡ SL: ₹{sl:.2f} (-{sl_pct_s}%)  Target: ₹{target:.2f} (+{tgt_pct_s}%)")
    print(f"  ⚡ Best ladder exit: +{best['pct']}% at ₹{best['exit_price']} "
          f"({best['prob']}% prob){Style.RESET_ALL}\n")
    print("  Continuing to monitor... (Ctrl+C to stop)\n")
    w2 = 76
    print(f"{Fore.CYAN}{'─'*w2}{Style.RESET_ALL}")
    print(f"  {'TIME':<10} {'SPOT':>9} {'CE PX':>8} {'PE PX':>8} "
          f"{'RSI':>5} {'VIX':>5}  SIGNAL")
    print(f"{Fore.CYAN}{'─'*w2}{Style.RESET_ALL}")
    return ladder, best


def print_exit_alert(reason, opt_px, entry_px, now):
    pnl_pct = (opt_px - entry_px) / entry_px * 100
    color   = Fore.GREEN if pnl_pct > 0 else Fore.RED
    sign    = "+" if pnl_pct > 0 else ""
    print(f"\n\n  {color}{Style.BRIGHT}{'='*50}")
    print(f"  ⚡ EXIT ALERT  [{now.strftime('%H:%M:%S')}]")
    print(f"  Reason   : {reason}")
    print(f"  Exit Px  : ₹{opt_px:.2f}")
    print(f"  Entry Px : ₹{entry_px:.2f}")
    print(f"  P&L      : {sign}{pnl_pct:.1f}%")
    print(f"  {'='*50}{Style.RESET_ALL}\n")

# ─────────────────────────────────────────────────────
# EXCEL SIGNAL LOGGER
# ─────────────────────────────────────────────────────
TRADE_LOG_PATH = r"D:\Pactron\Trading\Trade_History.xlsx"

def save_signal_record(record: dict):
    try:
        import openpyxl
        fpath = TRADE_LOG_PATH if os.path.isdir(r"D:\Pactron\Trading") else \
                os.path.join(os.path.expanduser("~"), "Trade_History.xlsx")
        try:
            wb = openpyxl.load_workbook(fpath)
        except Exception:
            wb = openpyxl.Workbook()
            ws1 = wb.active
            ws1.title = "Trade Log"
            ws1.append(["Date","Time","Contract","Direction","Entry","SL","Target",
                        "Exit","Exit Reason","P&L%","P&L₹","Probability",
                        "VIX","RSI","EMA Gap","Bias","NIFTY","Lots"])
        if "Signal Records" not in wb.sheetnames:
            ws2 = wb.create_sheet("Signal Records")
            ws2.append(["Date","Time","Contract","Direction","Mode","Trigger",
                        "Probability","NIFTY","CE Price","PE Price",
                        "VIX","RSI","ADX","MACD Hist","EMA Gap%",
                        "PDH","PDL","VWAP","PCR",
                        "Bias","Action","Signal#","SMC Check"])
        else:
            ws2 = wb["Signal Records"]
        ws2.append([
            record.get("date",""),      record.get("time",""),
            record.get("contract",""),  record.get("direction",""),
            record.get("mode",""),      record.get("trigger",""),
            record.get("prob",0),       record.get("spot",0),
            record.get("ce_px",0),      record.get("pe_px",0),
            record.get("vix",0),        record.get("rsi",0),
            record.get("adx",0),        record.get("macd_hist",0),
            record.get("ema_gap",0),
            record.get("pdh",0),        record.get("pdl",0),
            record.get("vwap",0),       record.get("pcr",0),
            record.get("bias",""),      record.get("action",""),
            record.get("signal_num",0), record.get("smc_check",""),
        ])
        wb.save(fpath)
    except Exception:
        pass  # Never crash scanner for logging

# ─────────────────────────────────────────────────────
# Y/N INPUT WITH TIMEOUT
# ─────────────────────────────────────────────────────
def _get_yn_input(timeout_secs: int) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt
            import time as _t
            deadline = _t.time() + timeout_secs
            chars    = []
            while _t.time() < deadline:
                if msvcrt.kbhit():
                    ch = msvcrt.getwche()
                    if ch in ('\r', '\n'):
                        break
                    chars.append(ch)
                _t.sleep(0.1)
            return "".join(chars).strip().upper() == "Y"
        else:
            import select
            rlist, _, _ = select.select([sys.stdin], [], [], timeout_secs)
            if rlist:
                return sys.stdin.readline().strip().upper() == "Y"
            return False
    except Exception:
        return False

# ─────────────────────────────────────────────────────
# INTRADAY BIAS CALCULATION
# ─────────────────────────────────────────────────────
def calc_intraday_bias(now, spot, ce_px, pe_px, ema_fast_val,
                       ema_slow_val, is_bull, rsi_val, pcr):
    """Returns (bias_str, bias_emoji, bias_color)."""
    if "spot_history" not in state:
        state["spot_history"] = []
    state["spot_history"].append((now, spot))
    cutoff = now - timedelta(minutes=60)
    state["spot_history"] = [(t, p) for t, p in state["spot_history"]
                             if t >= cutoff]

    bias_score = 0

    # 1. Spot movement last 30 min
    history_30m = [(t, p) for t, p in state["spot_history"]
                   if t >= now - timedelta(minutes=30)]
    if len(history_30m) >= 2 and history_30m[0][1] > 0:
        move_pct = (spot - history_30m[0][1]) / history_30m[0][1] * 100
        if move_pct >= 0.5:
            bias_score += 3
        elif move_pct <= -0.5:
            bias_score -= 3

    # 2. CE vs PE momentum
    if ce_px > 0 and pe_px > 0:
        ce_hist = state.get("ce_history", [])
        pe_hist = state.get("pe_history", [])
        ce_hist.append(ce_px); pe_hist.append(pe_px)
        state["ce_history"] = ce_hist[-60:]
        state["pe_history"] = pe_hist[-60:]
        if len(ce_hist) >= 12:
            ce_move = (ce_hist[-1] - ce_hist[-12]) / ce_hist[-12] * 100
            pe_move = (pe_hist[-1] - pe_hist[-12]) / pe_hist[-12] * 100
            if ce_move > 1.0 and ce_move > pe_move:
                bias_score += 2
            elif pe_move > 1.0 and pe_move > ce_move:
                bias_score -= 2

    # 3. EMA direction
    if ema_fast_val and ema_slow_val:
        bias_score += 2 if is_bull else -2

    # 4. RSI
    if rsi_val:
        if rsi_val > 55:
            bias_score += 1
        elif rsi_val < 45:
            bias_score -= 1

    # 5. PCR
    if pcr > 1.1:
        bias_score += 1
    elif pcr < 0.9:
        bias_score -= 1

    if bias_score >= 3:
        return "BULLISH",      "🟢", Fore.GREEN
    elif bias_score >= 1:
        return "MILD BULLISH", "🟡", Fore.GREEN
    elif bias_score <= -3:
        return "BEARISH",      "🔴", Fore.RED
    elif bias_score <= -1:
        return "MILD BEARISH", "🟡", Fore.RED
    else:
        return "NEUTRAL",      "⚪", Fore.YELLOW

# ─────────────────────────────────────────────────────
# DUAL SCANNER — MAIN LOOP
# ─────────────────────────────────────────────────────
def run_dual_scanner(ce_contract: dict, pe_contract: dict):
    spot_builder = CandleBuilder(CONFIG["candle_minutes"])
    ce_builder   = CandleBuilder(CONFIG["candle_minutes"])
    pe_builder   = CandleBuilder(CONFIG["candle_minutes"])
    ind          = Indicators()
    prob_engine  = ProbabilityEngine()

    # FIX 2: Each side has its own trade state
    # CE trade blocks CE signals only
    # PE trade blocks PE signals only
    ce_trade = {"active": False, "entry": 0.0, "target": 0.0, "sl": 0.0}
    pe_trade = {"active": False, "entry": 0.0, "target": 0.0, "sl": 0.0}

    signal_count    = 0
    _global_sig_num = 0

    # ── Initial data fetch ──
    print("\n  Fetching initial market data...")
    spot = fetch_nifty_spot()
    state["spot_price"] = spot

    ce_data = fetch_option_price(ce_contract["instrument_key"])
    pe_data = fetch_option_price(pe_contract["instrument_key"])
    vix     = fetch_india_vix()
    state["india_vix"] = vix
    expiry_str = ce_contract["expiry"].strftime("%Y-%m-%d")
    pcr        = fetch_option_chain_pcr(expiry_str)
    state["pcr"] = pcr

    # ── Fetch PDH/PDL ──
    try:
        r_pdh = requests.get(
            "https://api.upstox.com/v2/historical-candle"
            "/NSE_INDEX%7CNifty%2050/day/1",
            headers=get_upstox_headers(), timeout=8)
        d_pdh       = r_pdh.json()
        candles_pdh = d_pdh.get("data", {}).get("candles", [])
        if candles_pdh:
            prev_idx = 1 if len(candles_pdh) >= 2 else 0
            state["pdh"]             = float(candles_pdh[prev_idx][2])
            state["pdl"]             = float(candles_pdh[prev_idx][3])
            prev_close               = float(candles_pdh[prev_idx][4])
            state["opening_gap_pct"] = round((spot - prev_close) / prev_close * 100, 2)
    except Exception:
        state["pdh"] = state["pdl"] = 0
        state["opening_gap_pct"] = 0

    print(f"  ✅ NIFTY Spot : ₹{spot:.2f}")
    print(f"  ✅ CE Premium : ₹{ce_data['ltp']:.2f}  ({ce_contract['display']})")
    print(f"  ✅ PE Premium : ₹{pe_data['ltp']:.2f}  ({pe_contract['display']})")
    print(f"  ✅ India VIX  : {vix:.2f}")
    print(f"  ✅ PCR        : {pcr:.2f}")
    if state.get("pdh", 0) > 0:
        print(f"  ✅ PDH/PDL    : {state['pdh']:.0f} / {state['pdl']:.0f}  "
              f"Gap:{state['opening_gap_pct']:+.2f}%")

    # ── PRELOAD HISTORICAL CANDLES ──
    # Loads all 5-min candles from 9:15 AM regardless of start time.
    # Start at 10:00 AM → all candles 9:15→10:00 load first automatically.
    print("\n  ⏳ Preloading today's candles from 9:15 AM...")
    spot_loaded = preload_historical_candles(
        spot_builder, ce_builder, ce_contract["instrument_key"],
        pe_builder,   pe_contract["instrument_key"])
    if spot_loaded >= 13:
        print(f"  ✅ {spot_loaded} candles loaded — EMA/RSI ready immediately")
    elif spot_loaded > 0:
        print(f"  ⚠  Only {spot_loaded} candles — need a few more for full indicators")
    else:
        print("  ⚠  No candles yet — will build live from current tick")

    # ── Start background refresh ──
    bg = threading.Thread(target=background_refresh, args=(ce_contract,), daemon=True)
    bg.start()

    time.sleep(1)

    os.system("cls" if os.name == "nt" else "clear")
    w = 76
    print(f"{Fore.CYAN}{Style.BRIGHT}{'─'*w}")
    print(f"  🔴 NIFTY DUAL SCANNER v4  |  NORMAL MODE (EMA9/21)")
    print(f"  📈 CE: {ce_contract['display']}  |  📉 PE: {pe_contract['display']}")
    print(f"{'─'*w}")
    print(f"  🎯 Normal EMA9/21 : 9:15 AM – 2:00 PM  |  Auto-trade ≥{CONFIG['min_prob_threshold']}%")
    print(f"  Force exit: {CONFIG['force_exit'].strftime('%H:%M')}  |  "
          f"SL/Target: ATR-Based (1:2 RR)  |  Min Prob: {CONFIG['min_prob_threshold']}%{Style.RESET_ALL}")
    print(f"{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")
    print(f"  {'TIME':<10} {'SPOT':>8} {'CE PX':>8} {'PE PX':>8} "
          f"{'RSI':>6} {'VIX':>5}  SIGNAL")
    print(f"{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")

    try:
        while True:
            now          = datetime.now(IST).replace(tzinfo=None)
            current_time = now.time()

            # Safe fallback for first iteration
            ce_px = state.get("ce_price", 0)
            pe_px = state.get("pe_price", 0)

            # ── Market closed ──
            if current_time >= CONFIG["force_exit"]:
                print(f"\n\n  {Fore.YELLOW}Market close (3:15 PM). "
                      f"Scanner stopped.{Style.RESET_ALL}\n")
                if ce_trade["active"]:
                    print_exit_alert("Market Close", ce_px, ce_trade["entry"], now)
                    telegram_exit("Market Close", ce_px, ce_trade["entry"],
                                  now, ce_contract)
                    _hist.close_signal("CE", ce_px, spot, "Market Close 3:15PM", now)
                if pe_trade["active"]:
                    print_exit_alert("Market Close", pe_px, pe_trade["entry"], now)
                    telegram_exit("Market Close", pe_px, pe_trade["entry"],
                                  now, pe_contract)
                    _hist.close_signal("PE", pe_px, spot, "Market Close 3:15PM", now)
                time.sleep(1)
                print(f"  📊 Signal history → {_hist.path}")
                break

            # ── Fetch spot ──
            try:
                r   = requests.get("https://api.upstox.com/v2/market-quote/ltp",
                                   headers=get_upstox_headers(),
                                   params={"instrument_key": "NSE_INDEX|Nifty 50"},
                                   timeout=5)
                d   = r.json()
                ltp = list(d["data"].values())[0].get("last_price", 0) \
                      if "data" in d and d["data"] else 0
                if float(ltp) > 0:
                    spot = float(ltp)
                    state["spot_price"] = spot
            except Exception:
                spot = state.get("spot_price", 0)

            # ── Fetch CE ──
            try:
                r   = requests.get("https://api.upstox.com/v2/market-quote/ltp",
                                   headers=get_upstox_headers(),
                                   params={"instrument_key":
                                           ce_contract["instrument_key"]},
                                   timeout=5)
                d   = r.json()
                ltp = list(d["data"].values())[0].get("last_price", 0) \
                      if "data" in d and d["data"] else 0
                if float(ltp) > 0:
                    ce_px = float(ltp)
                    state["ce_price"] = ce_px
            except Exception:
                ce_px = state.get("ce_price", 0)

            # ── Fetch PE ──
            try:
                r   = requests.get("https://api.upstox.com/v2/market-quote/ltp",
                                   headers=get_upstox_headers(),
                                   params={"instrument_key":
                                           pe_contract["instrument_key"]},
                                   timeout=5)
                d   = r.json()
                ltp = list(d["data"].values())[0].get("last_price", 0) \
                      if "data" in d and d["data"] else 0
                if float(ltp) > 0:
                    pe_px = float(ltp)
                    state["pe_price"] = pe_px
            except Exception:
                pe_px = state.get("pe_price", 0)

            # ── Build candles ──
            volume = 50000
            spot_builder.push(spot,  volume, now)
            ce_builder.push(ce_px,   volume, now)
            pe_builder.push(pe_px,   volume, now)

            spot_closes  = spot_builder.get_closes()
            spot_highs   = spot_builder.get_highs()
            spot_lows    = spot_builder.get_lows()
            spot_volumes = spot_builder.get_volumes()
            n_candles    = len(spot_builder.candles)

            # ── Determine mode ──
            mode = get_scanner_mode(current_time)

            # ── Choose EMA periods ──
            ema_f_period = CONFIG["ema_fast"]   # 9
            ema_s_period = CONFIG["ema_slow"]   # 21

            min_needed = ema_s_period + 2

            # ── Compute indicators ──
            ema_fast_val = ema_slow_val = rsi_val = None
            cross_up = cross_down = is_bull = False
            vwap_val    = 0.0
            vol_spike   = False
            ema_gap_pct = 0.0

            if len(spot_closes) >= min_needed:
                fast_ema = ind.ema(spot_closes, ema_f_period)
                slow_ema = ind.ema(spot_closes, ema_s_period)
                if len(fast_ema) >= 2 and len(slow_ema) >= 2:
                    ema_fast_val = fast_ema[-1]
                    ema_slow_val = slow_ema[-1]
                    is_bull      = ema_fast_val > ema_slow_val
                    was_bull     = fast_ema[-2] > slow_ema[-2]
                    cross_up     = is_bull and not was_bull
                    cross_down   = not is_bull and was_bull
                    if ema_slow_val > 0:
                        ema_gap_pct = (abs(ema_fast_val - ema_slow_val)
                                       / ema_slow_val * 100)

            if len(spot_closes) >= CONFIG["rsi_period"] + 2:
                rsi_val = ind.rsi(spot_closes, CONFIG["rsi_period"])

            # ── MACD histogram ──
            macd_hist = 0.0
            if len(spot_closes) >= 35:
                try:
                    ema12 = ind.ema(spot_closes, 12)
                    ema26 = ind.ema(spot_closes, 26)
                    if len(ema12) >= 2 and len(ema26) >= 2:
                        ml        = len(min(ema12, ema26, key=len))
                        macd_line = [ema12[-(ml - i)] - ema26[-(ml - i)]
                                     for i in range(ml)]
                        signal_ln = ind.ema(macd_line, 9) if len(macd_line) >= 9 else []
                        if signal_ln:
                            macd_hist = round(macd_line[-1] - signal_ln[-1], 4)
                except Exception:
                    pass

            # ── ADX ──
            adx_val = 0.0
            adx_period = CONFIG.get("adx_period", 14)
            if (len(spot_closes) >= adx_period * 2 and
                    spot_highs and spot_lows and
                    len(spot_highs) >= adx_period + 2):
                try:
                    h, l, c = spot_highs, spot_lows, spot_closes
                    n = adx_period
                    plus_dm, minus_dm, trs = [], [], []
                    for i in range(1, len(c)):
                        hd = h[i] - h[i - 1]
                        ld = l[i - 1] - l[i]
                        plus_dm.append(hd if hd > ld and hd > 0 else 0)
                        minus_dm.append(ld if ld > hd and ld > 0 else 0)
                        tr = max(h[i] - l[i],
                                 abs(h[i] - c[i - 1]),
                                 abs(l[i] - c[i - 1]))
                        trs.append(tr)
                    if len(trs) >= n:
                        atr_n = sum(trs[-n:]) / n
                        if atr_n > 0:
                            pdi = (sum(plus_dm[-n:])  / n) / atr_n * 100
                            mdi = (sum(minus_dm[-n:]) / n) / atr_n * 100
                            dx  = (abs(pdi - mdi) / (pdi + mdi) * 100
                                   if (pdi + mdi) > 0 else 0)
                            adx_val = round(dx, 1)
                except Exception:
                    pass

            # Persist for SignalRecord lookup
            state["_adx_val"]   = adx_val
            state["_macd_hist"] = macd_hist

            if spot_builder.candles:
                vwap_val  = ind.vwap(spot_builder.candles)
                vol_spike = ind.volume_spike(spot_volumes,
                                             CONFIG["volume_spike_mult"])

            vix    = state["india_vix"]
            pcr    = state["pcr"]
            iv_pct = min(90, max(10, vix * 2.5)) if vix > 0 else 50.0

            # FIX 3: Pre-compute consecutive candle checks
            consec_bear = ind.consecutive_bearish(spot_closes, 3)
            consec_bull = ind.consecutive_bullish(spot_closes, 3)

            oi_change_ce = oi_change_pe = 0.0

            # ── Live tracking for signal history ──
            if ce_px > 0:
                _hist.update_live("CE", ce_px, spot)
            if pe_px > 0:
                _hist.update_live("PE", pe_px, spot)

            # ── Intraday bias ──
            intraday_bias, bias_emoji, bias_color = calc_intraday_bias(
                now, spot, ce_px, pe_px,
                ema_fast_val, ema_slow_val, is_bull, rsi_val, pcr)

            # ── Exit checks (independent per side) ──
            for trade, opt_price, contract, label in [
                (ce_trade, ce_px, ce_contract, "CE"),
                (pe_trade, pe_px, pe_contract, "PE"),
            ]:
                if trade["active"] and opt_price > 0:
                    if opt_price >= trade["target"]:
                        print_exit_alert(f"TARGET HIT ✅ ({label})",
                                         opt_price, trade["entry"], now)
                        telegram_exit("TARGET HIT ✅", opt_price,
                                      trade["entry"], now, contract)
                        _hist.close_signal(label, opt_price, spot,
                                           "Target Hit", now)
                        trade["active"] = False
                    elif opt_price <= trade["sl"]:
                        print_exit_alert(f"STOP LOSS ❌ ({label})",
                                         opt_price, trade["entry"], now)
                        telegram_exit("STOP LOSS HIT ❌", opt_price,
                                      trade["entry"], now, contract)
                        _hist.close_signal(label, opt_price, spot,
                                           "Stop Loss Hit", now)
                        trade["active"] = False

            # ── Cooldown check ──
            in_cooldown = False
            if state.get("last_signal_time"):
                elapsed = (now - state["last_signal_time"]).total_seconds()
                if elapsed < CONFIG["signal_cooldown_secs"]:
                    in_cooldown = True

            # ── Signal initialise ──
            ce_signal = pe_signal = False
            ce_trig   = pe_trig   = ""
            signal_txt = "Scanning..."
            sig_color  = Fore.WHITE + Style.DIM

            # Show trade P&L while in trade
            if ce_trade["active"] and ce_px > 0:
                ce_pnl     = (ce_px - ce_trade["entry"]) / ce_trade["entry"] * 100
                signal_txt = (f"CE IN TRADE "
                              f"{'+' if ce_pnl>=0 else ''}{ce_pnl:.1f}%")
                sig_color  = Fore.GREEN + Style.BRIGHT
            if pe_trade["active"] and pe_px > 0:
                pe_pnl     = (pe_px - pe_trade["entry"]) / pe_trade["entry"] * 100
                signal_txt = (f"PE IN TRADE "
                              f"{'+' if pe_pnl>=0 else ''}{pe_pnl:.1f}%")
                sig_color  = Fore.RED + Style.BRIGHT

            # ── Signal scan — only within entry window ──
            in_entry_window = (CONFIG["entry_start"] <= current_time
                               <= CONFIG["entry_end"])

            # ── If a trade is already active, skip signal scan so terminal
            #    P&L display (set above) is not overwritten ──
            both_in_trade = ce_trade["active"] and pe_trade["active"]
            # Guard: only update signal_txt from scan if no active trade is shown
            _no_active_trade_txt = not (ce_trade["active"] or pe_trade["active"])
            if in_entry_window and not in_cooldown and not both_in_trade:

                # ════════════════════════════════════════
                # NORMAL EMA  (9:15 AM – 2:00 PM)
                # ════════════════════════════════════════
                if ema_fast_val is not None and rsi_val is not None:
                        vix_ok = (vix <= CONFIG["vix_max"]) if vix > 0 else True
                        ema_ok = ema_gap_pct >= CONFIG["min_ema_gap_pct"]

                        if not ema_ok:
                            if _no_active_trade_txt:
                                signal_txt = (f"Weak trend "
                                              f"({ema_gap_pct:.3f}%) — waiting")
                                sig_color  = Fore.WHITE + Style.DIM
                        elif not vix_ok:
                            if _no_active_trade_txt:
                                signal_txt = f"VIX({vix:.1f}) too high — paused"
                                sig_color  = Fore.RED + Style.DIM
                        else:
                            smc_ce = ind.smc_pullback(spot_closes, spot_highs,
                                                       spot_lows, "CE")
                            smc_pe = ind.smc_pullback(spot_closes, spot_highs,
                                                       spot_lows, "PE")

                            ce_classic = (is_bull and
                                          rsi_val >= CONFIG["rsi_bull_min"] and
                                          rsi_val <= CONFIG["rsi_bull_max"] and
                                          not consec_bear and smc_ce)
                            ce_cross   = (cross_up and
                                          rsi_val >= 35 and
                                          rsi_val <= CONFIG["rsi_bull_max"])
                            ce_vwap    = (is_bull and vwap_val > 0 and
                                          spot > vwap_val and
                                          rsi_val >= 40 and
                                          rsi_val <= CONFIG["rsi_bull_max"] and
                                          not consec_bear)

                            pe_classic = (not is_bull and
                                          rsi_val <= CONFIG["rsi_bear_max"] and
                                          rsi_val >= CONFIG["rsi_bear_min"] and
                                          not consec_bull and smc_pe)
                            pe_cross   = (cross_down and
                                          rsi_val <= 65 and
                                          rsi_val >= CONFIG["rsi_bear_min"])
                            pe_vwap    = (not is_bull and vwap_val > 0 and
                                          spot < vwap_val and
                                          rsi_val <= 60 and
                                          rsi_val >= CONFIG["rsi_bear_min"] and
                                          not consec_bull)

                            ce_bias_ok = intraday_bias not in ["BEARISH"]
                            pe_bias_ok = intraday_bias not in ["BULLISH"]

                            if (ce_bias_ok and not ce_trade["active"] and
                                    (ce_classic or ce_cross or ce_vwap)):
                                ce_signal  = True
                                ce_trig    = ("cross" if ce_cross else
                                              "vwap"  if ce_vwap else "classic")
                                signal_txt = f"CE[{ce_trig}]"
                                sig_color  = Fore.GREEN + Style.BRIGHT

                            if (pe_bias_ok and not pe_trade["active"] and
                                    (pe_classic or pe_cross or pe_vwap)):
                                pe_signal  = True
                                pe_trig    = ("cross" if pe_cross else
                                              "vwap"  if pe_vwap else "classic")
                                signal_txt = f"PE[{pe_trig}]"
                                sig_color  = Fore.RED + Style.BRIGHT

                            if ce_signal and pe_signal:
                                signal_txt = f"CE[{ce_trig}] + PE[{pe_trig}]"
                                sig_color  = Fore.YELLOW + Style.BRIGHT

                            if not ce_signal and not pe_signal:
                                if _no_active_trade_txt:
                                    signal_txt = (f"Scanning  "
                                                  f"RSI:{rsi_val:.1f}  "
                                                  f"Gap:{ema_gap_pct:.3f}%")
                                sig_color  = Fore.WHITE + Style.DIM
                else:
                        if _no_active_trade_txt:
                            signal_txt = (f"Warming up...  "
                                          f"{n_candles}/{ema_s_period+2} candles")
                            sig_color  = Fore.WHITE + Style.DIM

            # ── Print tick ──
            rsi_s = f"{rsi_val:.1f}" if rsi_val else "--"
            line = (f"\r{now.strftime('%H:%M:%S')}  {spot:>9.1f} "
                    f"{Fore.GREEN}{ce_px:>8.2f}{Style.RESET_ALL} "
                    f"{Fore.RED}{pe_px:>8.2f}{Style.RESET_ALL} "
                    f" {rsi_s:>5} {vix:>5.1f}  "
                    f"{sig_color}{signal_txt}{Style.RESET_ALL}"
                    f"          ")
            sys.stdout.write(line)
            sys.stdout.flush()

            # ════════════════════════════════════════════
            # PROCESS CE SIGNAL
            # ════════════════════════════════════════════
            if ce_signal and ce_px > 0:
                signal_count += 1
                atr_info = calc_atr_levels(ce_px, spot_builder, vix)
                target = atr_info["target"]
                sl     = atr_info["sl"]

                # Probability calculation
                smc_ce_valid = ind.smc_pullback(spot_closes, spot_highs, spot_lows, "CE")
                prob, reasons = prob_engine.calculate(
                    rsi=rsi_val or 50,
                    cross_up=cross_up, cross_down=cross_down,
                    iv_pct=iv_pct, oi_change_pct=oi_change_ce,
                    direction="CE", time_of_day=current_time,
                    candle_count=n_candles,
                    vwap_confirm=(spot > vwap_val) if vwap_val > 0 else False,
                    vwap_val=vwap_val, vol_spike=vol_spike,
                    smc_valid=smc_ce_valid, vix=vix, pcr=pcr,
                    ema_gap_pct=ema_gap_pct, mode=mode,
                )

                # Bias bonus
                if intraday_bias == "BULLISH":
                    prob = min(85, prob + 6)
                    reasons.append("✅ Real-time bias BULLISH           (+6%)")
                elif intraday_bias == "MILD BULLISH":
                    prob = min(85, prob + 3)
                    reasons.append("✅ Real-time mild bullish            (+3%)")

                # Hard block below 70
                if prob < CONFIG["min_prob_block"]:
                    state["last_signal_time"] = now
                    state["last_signal_dir"]  = "CE"
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    sys.stdout.flush()
                    print(f"  {Fore.RED}CE blocked — prob {prob:.0f}% "
                          f"< {CONFIG['min_prob_block']}%{Style.RESET_ALL}")
                    time.sleep(1)
                    continue

                ladder, best = print_signal_box(
                    ce_contract, now, spot, ce_px, target, sl, prob, reasons,
                    "CE", ema_fast_val, ema_slow_val, rsi_val,
                    vix, pcr, vwap_val, mode, atr_info=atr_info)

                telegram_signal(ce_contract, "CE", spot, ce_px, target, sl,
                                prob, now, vix, rsi_val or 50,
                                ema_fast_val, ema_slow_val, ladder, best, mode,
                                atr_info=atr_info)

                # Auto-take if prob >= 75%, else skip with cooldown
                take = (prob >= CONFIG["min_prob_threshold"])
                _global_sig_num += 1

                if take:
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    print(f"\n  {Fore.GREEN}{Style.BRIGHT}✅ AUTO-TAKING CE trade — "
                          f"prob {prob:.0f}% ≥ {CONFIG['min_prob_threshold']}%"
                          f"{Style.RESET_ALL}")
                else:
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    print(f"\n  {Fore.YELLOW}⚠️  CE skipped — prob {prob:.0f}% "
                          f"< {CONFIG['min_prob_threshold']}% (observe only)"
                          f"{Style.RESET_ALL}")

                # ── Log to Trade_History.xlsx (Signal Records sheet) ──
                save_signal_record({
                    "date"      : now.strftime("%d-%b-%Y"),
                    "time"      : now.strftime("%H:%M"),
                    "contract"  : ce_contract["display"],
                    "direction" : "CE",
                    "mode"      : "Normal",
                    "trigger"   : ce_trig,
                    "prob"      : prob,
                    "spot"      : spot,
                    "ce_px"     : ce_px,
                    "pe_px"     : pe_px,
                    "vix"       : round(vix, 1),
                    "rsi"       : round(rsi_val, 1) if rsi_val else 0,
                    "adx"       : round(state.get("_adx_val", 0), 1),
                    "macd_hist" : round(state.get("_macd_hist", 0), 4),
                    "ema_gap"   : round(ema_gap_pct, 4),
                    "pdh"       : state.get("pdh", 0),
                    "pdl"       : state.get("pdl", 0),
                    "vwap"      : round(vwap_val, 1),
                    "pcr"       : round(pcr, 2),
                    "bias"      : intraday_bias,
                    "action"    : "TAKEN" if take else "SKIPPED",
                    "signal_num": _global_sig_num,
                    "smc_check" : "YES" if smc_ce_valid else "NO",
                })

                # ── Log to SignalHistoryLogger ──
                if take:
                    _ce_rec = SignalRecord(
                        signal_num = _global_sig_num,
                        direction  = "CE",
                        contract   = ce_contract["display"],
                        entry_px   = ce_px,
                        entry_spot = spot,
                        sl         = sl,
                        target     = target,
                        prob       = prob,
                        trigger    = ce_trig,
                        vix        = round(vix, 1),
                        rsi        = round(rsi_val, 1) if rsi_val else 0,
                        ema_gap    = round(ema_gap_pct, 4),
                        adx        = round(state.get("_adx_val", 0), 1),
                        macd       = round(state.get("_macd_hist", 0), 4),
                        vwap       = round(vwap_val, 1),
                        pdh        = state.get("pdh", 0),
                        pdl        = state.get("pdl", 0),
                        bias       = intraday_bias,
                        entry_time = now,
                    )
                    _ce_rec.action = "TAKEN"
                    _hist.log_signal(_ce_rec)

                if take:
                    ce_trade = {"active": True, "entry": ce_px,
                                "target": target, "sl": sl}
                    state["last_signal_time"] = None
                    send_telegram(f"✅ CE AUTO-TAKEN at ₹{ce_px:.2f}  (prob {prob:.0f}%)")
                    print(f"\n  {Fore.GREEN}✅ CE Trade active — "
                          f"CE signals paused, PE signals continue"
                          f"{Style.RESET_ALL}\n")
                else:
                    state["last_signal_time"] = now
                    state["last_signal_dir"]  = "CE"
                    print(f"\n  {Fore.CYAN}CE observe-only — 5 min cooldown"
                          f"{Style.RESET_ALL}\n")

            # ════════════════════════════════════════════
            # PROCESS PE SIGNAL
            # ════════════════════════════════════════════
            if pe_signal and pe_px > 0:
                signal_count += 1
                atr_info = calc_atr_levels(pe_px, spot_builder, vix)
                target = atr_info["target"]
                sl     = atr_info["sl"]

                smc_pe_valid = ind.smc_pullback(spot_closes, spot_highs, spot_lows, "PE")
                prob, reasons = prob_engine.calculate(
                    rsi=rsi_val or 50,
                    cross_up=cross_up, cross_down=cross_down,
                    iv_pct=iv_pct, oi_change_pct=oi_change_pe,
                    direction="PE", time_of_day=current_time,
                    candle_count=n_candles,
                    vwap_confirm=(spot < vwap_val) if vwap_val > 0 else False,
                    vwap_val=vwap_val, vol_spike=vol_spike,
                    smc_valid=smc_pe_valid, vix=vix, pcr=pcr,
                    ema_gap_pct=ema_gap_pct, mode=mode,
                )

                if intraday_bias == "BEARISH":
                    prob = min(85, prob + 6)
                    reasons.append("✅ Real-time bias BEARISH           (+6%)")
                elif intraday_bias == "MILD BEARISH":
                    prob = min(85, prob + 3)
                    reasons.append("✅ Real-time mild bearish            (+3%)")

                if prob < CONFIG["min_prob_block"]:
                    state["last_signal_time"] = now
                    state["last_signal_dir"]  = "PE"
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    sys.stdout.flush()
                    print(f"  {Fore.RED}PE blocked — prob {prob:.0f}% "
                          f"< {CONFIG['min_prob_block']}%{Style.RESET_ALL}")
                    time.sleep(1)
                    continue

                ladder, best = print_signal_box(
                    pe_contract, now, spot, pe_px, target, sl, prob, reasons,
                    "PE", ema_fast_val, ema_slow_val, rsi_val,
                    vix, pcr, vwap_val, mode, atr_info=atr_info)

                telegram_signal(pe_contract, "PE", spot, pe_px, target, sl,
                                prob, now, vix, rsi_val or 50,
                                ema_fast_val, ema_slow_val, ladder, best, mode,
                                atr_info=atr_info)

                # Auto-take if prob >= 75%, else skip with cooldown
                take = (prob >= CONFIG["min_prob_threshold"])
                _global_sig_num += 1

                if take:
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    print(f"\n  {Fore.GREEN}{Style.BRIGHT}✅ AUTO-TAKING PE trade — "
                          f"prob {prob:.0f}% ≥ {CONFIG['min_prob_threshold']}%"
                          f"{Style.RESET_ALL}")
                else:
                    sys.stdout.write("\r" + " " * 130 + "\r")
                    print(f"\n  {Fore.YELLOW}⚠️  PE skipped — prob {prob:.0f}% "
                          f"< {CONFIG['min_prob_threshold']}% (observe only)"
                          f"{Style.RESET_ALL}")

                # ── Log to Trade_History.xlsx (Signal Records sheet) ──
                save_signal_record({
                    "date"      : now.strftime("%d-%b-%Y"),
                    "time"      : now.strftime("%H:%M"),
                    "contract"  : pe_contract["display"],
                    "direction" : "PE",
                    "mode"      : "Normal",
                    "trigger"   : pe_trig,
                    "prob"      : prob,
                    "spot"      : spot,
                    "ce_px"     : ce_px,
                    "pe_px"     : pe_px,
                    "vix"       : round(vix, 1),
                    "rsi"       : round(rsi_val, 1) if rsi_val else 0,
                    "adx"       : round(state.get("_adx_val", 0), 1),
                    "macd_hist" : round(state.get("_macd_hist", 0), 4),
                    "ema_gap"   : round(ema_gap_pct, 4),
                    "pdh"       : state.get("pdh", 0),
                    "pdl"       : state.get("pdl", 0),
                    "vwap"      : round(vwap_val, 1),
                    "pcr"       : round(pcr, 2),
                    "bias"      : intraday_bias,
                    "action"    : "TAKEN" if take else "SKIPPED",
                    "signal_num": _global_sig_num,
                    "smc_check" : "YES" if smc_pe_valid else "NO",
                })

                # ── Log to SignalHistoryLogger ──
                if take:
                    _pe_rec = SignalRecord(
                        signal_num = _global_sig_num,
                        direction  = "PE",
                        contract   = pe_contract["display"],
                        entry_px   = pe_px,
                        entry_spot = spot,
                        sl         = sl,
                        target     = target,
                        prob       = prob,
                        trigger    = pe_trig,
                        vix        = round(vix, 1),
                        rsi        = round(rsi_val, 1) if rsi_val else 0,
                        ema_gap    = round(ema_gap_pct, 4),
                        adx        = round(state.get("_adx_val", 0), 1),
                        macd       = round(state.get("_macd_hist", 0), 4),
                        vwap       = round(vwap_val, 1),
                        pdh        = state.get("pdh", 0),
                        pdl        = state.get("pdl", 0),
                        bias       = intraday_bias,
                        entry_time = now,
                    )
                    _pe_rec.action = "TAKEN"
                    _hist.log_signal(_pe_rec)

                if take:
                    pe_trade = {"active": True, "entry": pe_px,
                                "target": target, "sl": sl}
                    state["last_signal_time"] = None
                    send_telegram(f"✅ PE AUTO-TAKEN at ₹{pe_px:.2f}  (prob {prob:.0f}%)")
                    print(f"\n  {Fore.GREEN}✅ PE Trade active — "
                          f"PE signals paused, CE signals continue"
                          f"{Style.RESET_ALL}\n")
                else:
                    state["last_signal_time"] = now
                    state["last_signal_dir"]  = "PE"
                    print(f"\n  {Fore.CYAN}PE observe-only — 5 min cooldown"
                          f"{Style.RESET_ALL}\n")

            time.sleep(1)

    except KeyboardInterrupt:
        print(f"\n\n  {Fore.YELLOW}Dual scanner stopped.{Style.RESET_ALL}")
        print(f"  Total signals this session: {signal_count}")
        _hist.save_all_open(
            state.get("ce_price", 0), state.get("pe_price", 0),
            state.get("spot_price", 0), state.get("spot_price", 0), now)
        time.sleep(1)
        print(f"  📊 Signal history → {_hist.path}\n")

# ─────────────────────────────────────────────────────
# CONTRACT SELECTION
# ─────────────────────────────────────────────────────
def fetch_contracts_with_prices(spot, key_cache):
    gap       = CONFIG["strike_gap"]
    atm       = round(spot / gap) * gap
    contracts = []
    today     = datetime.now().date()
    expiry_dates = set()
    for k in key_cache:
        parts = k.split("_")
        if len(parts) == 3:
            expiry_dates.add(parts[2])
    if not expiry_dates:
        return contracts
    valid_expiries = []
    for e_str in sorted(expiry_dates):
        try:
            e_dt = datetime.strptime(e_str, "%d%b%Y").date()
            if e_dt >= today:
                valid_expiries.append((e_str, datetime.strptime(e_str, "%d%b%Y")))
        except Exception:
            continue
    if not valid_expiries:
        return contracts
    expiries_to_show = valid_expiries[:2]
    strikes  = [atm + (i * gap) for i in range(-5, 6)]
    all_info = []
    for expiry_str, expiry_dt in expiries_to_show:
        for strike in strikes:
            for otype in ["CE", "PE"]:
                cache_key = f"{int(strike)}_{otype}_{expiry_str}"
                ikey      = key_cache.get(cache_key)
                if ikey:
                    all_info.append({
                        "strike"        : strike,
                        "option_type"   : otype,
                        "expiry"        : expiry_dt,
                        "expiry_str"    : expiry_str,
                        "instrument_key": ikey,
                        "display"       : f"NIFTY {int(strike)} {otype} {expiry_str}",
                        "ltp"           : 0.0,
                        "oi"            : 0,
                    })
    print(f"  Fetching live prices for {len(all_info)} contracts...")
    fetched = 0
    # Batch fetch using full quotes endpoint (returns LTP + OI together)
    BATCH = 20
    for batch_start in range(0, len(all_info), BATCH):
        batch = all_info[batch_start: batch_start + BATCH]
        keys  = ",".join(b["instrument_key"] for b in batch)
        try:
            url    = "https://api.upstox.com/v2/market-quote/quotes"
            params = {"instrument_key": keys}
            resp   = requests.get(url, headers=get_upstox_headers(),
                                  params=params, timeout=10)
            data   = resp.json()
            if "data" in data and data["data"]:
                for info in batch:
                    # Upstox key format: "NSE_FO:NIFTY..." -> normalise lookup
                    matched = None
                    for k, v in data["data"].items():
                        if info["instrument_key"].replace("|", ":") in k or \
                           k.replace(":", "|") == info["instrument_key"]:
                            matched = v
                            break
                    if matched is None:
                        # fallback: match by instrument_token field
                        for k, v in data["data"].items():
                            if v.get("instrument_token", "") == info["instrument_key"]:
                                matched = v
                                break
                    if matched:
                        ltp = float(matched.get("last_price", 0))
                        oi  = int(matched.get("oi", 0))
                        if ltp > 0:
                            info["ltp"] = ltp
                            info["oi"]  = oi
                            fetched += 1
                            contracts.append(info)
        except Exception:
            pass
        time.sleep(0.1)
    print(f"  ✅ Fetched prices for {fetched} contracts")
    by_expiry = defaultdict(list)
    for c in contracts:
        by_expiry[c["expiry_str"]].append(c)
    merged = []
    for exp_str in sorted(by_expiry.keys()):
        group  = by_expiry[exp_str]
        ce     = sorted([c for c in group if c["option_type"] == "CE"],
                        key=lambda x: x["strike"])
        pe     = sorted([c for c in group if c["option_type"] == "PE"],
                        key=lambda x: x["strike"], reverse=True)
        atm_ce = [c for c in ce if c["strike"] >= atm]
        atm_pe = [c for c in pe if c["strike"] <= atm]
        for c, p in zip(atm_ce, atm_pe):
            merged.append(c)
            merged.append(p)
    return merged


def get_contract_recommendation(contracts: list, spot: float, vix: float):
    """
    Analyze contracts and recommend best one aligned with daily sentiment bias.
    Filters CE/PE based on bias direction first, then scores within that direction.
    """
    gap   = CONFIG["strike_gap"]
    atm   = round(spot / gap) * gap
    today = datetime.now().date()

    bias = state.get("daily_bias", "NEUTRAL")
    if "BEARISH" in bias:
        preferred_type = "PE"
    elif "BULLISH" in bias:
        preferred_type = "CE"
    else:
        preferred_type = None  # neutral — consider both

    scored = []
    for c in contracts:
        score  = 0
        strike = c["strike"]
        otype  = c["option_type"]
        ltp    = c["ltp"]
        oi     = c.get("oi", 0)
        exp_dt = c["expiry"].date() if hasattr(c["expiry"], "date") else c["expiry"]
        dte    = (exp_dt - today).days

        if ltp <= 0:
            continue

        # Direction alignment with bias
        if preferred_type:
            if otype == preferred_type:
                score += 40
            else:
                score -= 30

        # ATM distance
        dist = abs(strike - atm)
        if dist == 0:
            score += 30
        elif dist == gap:
            score += 20
        elif dist == 2 * gap:
            score += 10
        else:
            score -= 10

        # DTE sweet spot
        if 4 <= dte <= 8:
            score += 25
        elif 1 <= dte <= 3:
            score += 10
        elif dte == 0:
            score -= 20
        else:
            score += 5

        # OI liquidity
        if oi > 5000000:
            score += 15
        elif oi > 1000000:
            score += 10
        elif oi > 0:
            score += 5

        # Premium range
        if 100 <= ltp <= 400:
            score += 10
        elif ltp < 50:
            score -= 10
        elif ltp > 600:
            score -= 5

        # VIX
        if vix < 15 and dte <= 7:
            score += 5
        elif vix > 20:
            score -= 10

        scored.append((score, c))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def display_contract_menu(contracts, spot, vix=15.0):
    gap   = CONFIG["strike_gap"]
    atm   = round(spot / gap) * gap
    w     = 72
    today = datetime.now().date()

    # Get recommendation
    recommended = get_contract_recommendation(contracts, spot, vix)
    rec_display = recommended["display"] if recommended else None

    print(f"\n{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")
    print(f"  NIFTY Spot: ₹{spot:.2f}  |  ATM: {int(atm)}  |  VIX: {vix:.1f}  "
          f"|  {datetime.now().strftime('%d%b%Y').upper()}")

    # Show recommendation box
    if recommended:
        bias         = state.get("daily_bias", "NEUTRAL")
        bias_aligned = (("BEARISH" in bias and recommended["option_type"] == "PE") or
                        ("BULLISH" in bias and recommended["option_type"] == "CE") or
                        "NEUTRAL" in bias)
        align_txt = "✅ Aligned with today's bias" if bias_aligned else "⚠️ Check bias direction"
        print(f"{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")
        print(f"  {Fore.GREEN}{Style.BRIGHT}💡 RECOMMENDED: {recommended['display']}  "
              f"₹{recommended['ltp']:.2f}{Style.RESET_ALL}")
        print(f"  {Style.DIM}   {align_txt} | Best DTE + liquidity + premium range{Style.RESET_ALL}")

    print(f"{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")
    current_expiry = None
    num = 0
    for c in contracts:
        exp_str = c.get("expiry_str", c["expiry"].strftime("%d%b%Y").upper())
        if exp_str != current_expiry:
            current_expiry = exp_str
            exp_dt    = c["expiry"].date() if hasattr(c["expiry"], "date") \
                        else c["expiry"]
            days_left = (exp_dt - today).days
            if days_left == 0:
                exp_label = f"{Fore.YELLOW}⚡ EXPIRY TODAY{Style.RESET_ALL}"
            elif days_left <= 3:
                exp_label = f"{Fore.YELLOW}({days_left}d left){Style.RESET_ALL}"
            else:
                exp_label = f"{Style.DIM}({days_left}d left){Style.RESET_ALL}"
            print(f"\n  {Fore.CYAN}── {exp_str}  {exp_label}")
            print(f"  {'#':<4} {'CONTRACT':<30} {'LTP':>8}  {'OI':>12}  NOTE{Style.RESET_ALL}")
            print(f"  {'─'*65}")
        num += 1
        c["_num"] = num
        strike  = c["strike"]
        otype   = c["option_type"]
        ltp     = c["ltp"]
        oi      = c.get("oi", 0)
        display = c["display"]

        # Note column
        note = ""
        if display == rec_display:
            note = f"{Fore.GREEN}{Style.BRIGHT}⭐ RECOMMENDED{Style.RESET_ALL}"
        elif strike == atm:
            note = f"{Fore.YELLOW}← ATM{Style.RESET_ALL}"
        elif strike == atm + gap and otype == "CE":
            note = f"{Style.DIM}1 OTM{Style.RESET_ALL}"
        elif strike == atm - gap and otype == "PE":
            note = f"{Style.DIM}1 OTM{Style.RESET_ALL}"

        color = Fore.GREEN if otype == "CE" else Fore.RED
        ltp_s = f"₹{ltp:.2f}" if ltp > 0 else "  --  "
        bg_oi = state.get("option_oi", 0)
        if oi == 0 and bg_oi > 0:
            oi = bg_oi
        oi_s  = f"{oi:,}" if oi > 0 else "  fetching"
        print(f"  {color}{num:<4} {display:<30} {ltp_s:>8}  {oi_s:>12}  {note}{Style.RESET_ALL}")

    print(f"\n{Fore.CYAN}{'─'*w}{Style.RESET_ALL}")
    if recommended:
        rec_num = recommended.get("_num", "?")
        print(f"  {Fore.GREEN}💡 Press {rec_num} for recommended contract{Style.RESET_ALL}")
    while True:
        try:
            choice = input(f"\n  Enter number (1–{num}) to select > ").strip()
            idx    = int(choice)
            for c in contracts:
                if c.get("_num") == idx:
                    is_rec = c["display"] == rec_display
                    if is_rec:
                        print(f"\n  {Fore.GREEN}{Style.BRIGHT}✅ Selected RECOMMENDED: "
                              f"{c['display']}  ₹{c['ltp']:.2f}{Style.RESET_ALL}")
                    else:
                        print(f"\n  ✅ Selected: {c['display']}  ₹{c['ltp']:.2f}")
                    return c
            print(f"  ⚠  Enter 1–{num}")
        except (ValueError, KeyboardInterrupt):
            print("  ⚠  Invalid input — please enter a number")


def fetch_global_sentiment():
    sentiment = {
        "bias"       : "NEUTRAL",
        "bias_color" : Fore.YELLOW,
        "score"      : 0,
        "reasons"    : [],
        "india_vix"  : state.get("india_vix", 0),
        "pcr"        : state.get("pcr", 1.0),
    }
    score = 0; reasons = []
    vix = sentiment["india_vix"]
    if vix > 0:
        if vix < 13:
            score += 2; reasons.append(f"✅ VIX {vix:.1f} — very calm")
        elif vix < 17:
            score += 1; reasons.append(f"✅ VIX {vix:.1f} — calm")
        elif vix < 20:
            score -= 1; reasons.append(f"⚠️  VIX {vix:.1f} — elevated")
        else:
            score -= 3; reasons.append(f"❌ VIX {vix:.1f} — high")
    pcr = sentiment["pcr"]
    if pcr > 1.2:
        score += 2; reasons.append(f"✅ PCR {pcr:.2f} — bullish")
    elif pcr > 1.0:
        score += 1; reasons.append(f"✅ PCR {pcr:.2f} — mild bullish")
    elif pcr < 0.8:
        score -= 2; reasons.append(f"❌ PCR {pcr:.2f} — bearish")
    elif pcr < 1.0:
        score -= 1; reasons.append(f"〰️  PCR {pcr:.2f} — mild bearish")
    weekday = datetime.now().weekday()
    if weekday == 1:
        score -= 2
        reasons.append("⚠️  Tuesday expiry day — careful after 12 PM")
    elif weekday == 0:
        score += 1
        reasons.append("✅ Monday — fresh week, full time value")
    sentiment["score"] = score; sentiment["reasons"] = reasons
    if score >= 3:
        sentiment["bias"] = "BULLISH";      sentiment["bias_color"] = Fore.GREEN
    elif score >= 1:
        sentiment["bias"] = "MILD BULLISH"; sentiment["bias_color"] = Fore.GREEN
    elif score <= -3:
        sentiment["bias"] = "BEARISH";      sentiment["bias_color"] = Fore.RED
    elif score <= -1:
        sentiment["bias"] = "MILD BEARISH"; sentiment["bias_color"] = Fore.RED
    state["daily_bias"] = sentiment["bias"]
    return sentiment


def print_market_sentiment(sentiment, spot):
    w     = 68
    color = sentiment["bias_color"]
    print(f"\n{color}{Style.BRIGHT}{'─'*w}{Style.RESET_ALL}")
    print(f"  {color}{Style.BRIGHT}📊 TODAY'S MARKET SENTIMENT{Style.RESET_ALL}")
    print(f"  NIFTY: ₹{spot:.2f}  |  "
          f"VIX: {sentiment['india_vix']:.1f}  |  "
          f"PCR: {sentiment['pcr']:.2f}")
    print(f"  {color}{Style.BRIGHT}BIAS: {sentiment['bias']}{Style.RESET_ALL}")
    for r in sentiment["reasons"]:
        print(f"    {r}")
    print(f"{color}{'─'*w}{Style.RESET_ALL}\n")

# ─────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────
def main():
    print(f"\n{'═'*68}")
    print("  🔴 NIFTY LIVE OPTIONS SCANNER v4")
    print("  Normal Mode: EMA9/21  |  Auto-trade ≥75%")
    print(f"{'═'*68}")

    print("\n  Connecting to Upstox...")
    spot = fetch_nifty_spot()
    if spot == 0:
        print("\n  ❌ Could not fetch NIFTY spot price.")
        print("  Update access_token in CONFIG and retry.")
        return
    print(f"  ✅ Connected! NIFTY Spot: ₹{spot:.2f}")

    print("  Fetching VIX...")
    vix = fetch_india_vix()
    if vix > 0:
        state["india_vix"] = vix

    print("\n  Building instrument key cache...")
    key_cache = build_auto_key_cache()
    state["key_cache"] = key_cache

    if key_cache:
        expiry_dates = sorted(set(
            k.split("_")[2] for k in key_cache if len(k.split("_")) == 3))
        if expiry_dates:
            try:
                expiry_dt  = datetime.strptime(expiry_dates[0], "%d%b%Y")
                expiry_str = expiry_dt.strftime("%Y-%m-%d")
                pcr = fetch_option_chain_pcr(expiry_str)
                if pcr > 0:
                    state["pcr"] = pcr
            except Exception:
                pass

    sentiment = fetch_global_sentiment()
    print_market_sentiment(sentiment, spot)

    # ── Contract selection ──
    contract = None
    while contract is None:
        if key_cache:
            print("  Fetching contract list with live prices...")
            contracts = fetch_contracts_with_prices(spot, key_cache)
            if contracts:
                selected = display_contract_menu(
                    contracts, spot, state.get("india_vix", 15.0))
                dte      = max(1, (selected["expiry"] - datetime.now()).days + 1)
                contract = {
                    "symbol"        : "NIFTY",
                    "strike"        : selected["strike"],
                    "option_type"   : selected["option_type"],
                    "expiry"        : selected["expiry"],
                    "dte"           : dte,
                    "instrument_key": selected["instrument_key"],
                    "premium"       : selected["ltp"],
                    "display"       : selected["display"],
                }
            else:
                print(f"\n  {Fore.YELLOW}⚠  Contract prices not available "
                      f"yet.{Style.RESET_ALL}")
                try:
                    choice = input("  1=Retry (30s)  2=Manual entry > ").strip()
                except Exception:
                    choice = "2"
                if choice == "1":
                    print("  Retrying in 30 seconds...")
                    time.sleep(30)
                    key_cache = build_auto_key_cache()
                    state["key_cache"] = key_cache
                    continue
                else:
                    key_cache = None

        if not key_cache or contract is None:
            print(f"\n  {Fore.YELLOW}Manual contract entry:{Style.RESET_ALL}")
            print("  Format: NIFTY 24500 CE 03JUN2026  or  24500 CE 03JUN26")
            try:
                user_input = input("  Contract > ").strip().upper()
            except Exception:
                user_input = ""
            parts  = user_input.split()
            strike = None; otype = None; expiry = None
            for part in parts:
                if part in ("CE", "PE"):
                    otype = part
                try:
                    v = float(part)
                    if 5000 <= v <= 99999:
                        strike = v
                except Exception:
                    pass
                if (any(c.isalpha() for c in part) and
                        any(c.isdigit() for c in part) and
                        len(part) > 4):
                    for fmt in ["%d%b%Y", "%d%b%y"]:
                        try:
                            expiry = datetime.strptime(part, fmt)
                            break
                        except Exception:
                            pass
            if not strike:
                strike = round(spot / CONFIG["strike_gap"]) * CONFIG["strike_gap"]
            if not otype:
                otype = "CE"
            if not expiry:
                expiry = get_next_tuesday()
            exp_fmt   = expiry.strftime("%d%b%Y").upper()
            cache_key = f"{int(strike)}_{otype}_{exp_fmt}"
            ikey      = state.get("key_cache", {}).get(cache_key, "")
            dte       = max(1, (expiry - datetime.now()).days + 1)
            contract  = {
                "symbol"        : "NIFTY",
                "strike"        : strike,
                "option_type"   : otype,
                "expiry"        : expiry,
                "dte"           : dte,
                "instrument_key": ikey,
                "premium"       : 0,
                "display"       : f"NIFTY {int(strike)} {otype} {exp_fmt}",
            }

    # Fetch premium if missing
    if contract.get("premium", 0) == 0:
        opt_data = fetch_option_price(contract["instrument_key"])
        contract["premium"] = (opt_data["ltp"] if opt_data["ltp"] > 0 else
                               estimate_premium(spot, contract["strike"],
                                                contract["option_type"],
                                                contract["dte"]))

    # ── Auto-find opposite contract ──
    strike   = contract["strike"]
    expiry   = contract["expiry"]
    otype    = contract["option_type"]
    opposite = "PE" if otype == "CE" else "CE"
    exp_str  = expiry.strftime("%d%b%Y").upper()
    opp_ikey = state.get("key_cache", {}).get(
        f"{int(strike)}_{opposite}_{exp_str}", "")

    if not opp_ikey:
        print(f"\n  ⚠  {opposite} contract not found in cache.")
        print(f"  Enter {opposite} instrument key (or press Enter to skip):")
        try:
            opp_ikey = input(f"  {opposite} key > ").strip()
        except Exception:
            opp_ikey = ""

    opp_data    = fetch_option_price(opp_ikey) if opp_ikey else {"ltp": 0}
    opp_premium = (opp_data["ltp"] if opp_data["ltp"] > 0 else
                   estimate_premium(spot, strike, opposite, contract["dte"]))
    opp_contract = {
        "symbol"        : "NIFTY",
        "strike"        : strike,
        "option_type"   : opposite,
        "expiry"        : expiry,
        "dte"           : contract["dte"],
        "instrument_key": opp_ikey,
        "premium"       : opp_premium,
        "display"       : f"NIFTY {int(strike)} {opposite} {exp_str}",
    }

    ce_contract = contract     if otype == "CE" else opp_contract
    pe_contract = opp_contract if otype == "CE" else contract

    print(f"\n  {'─'*55}")
    print(f"  📈 CE : {ce_contract['display']}  ₹{ce_contract['premium']:.2f}")
    print(f"  📉 PE : {pe_contract['display']}  ₹{pe_contract['premium']:.2f}")
    print(f"  {'─'*55}")
    print(f"\n  {Fore.CYAN}🎯 Normal EMA9/21 mode — 9:15 AM to 2:00 PM")
    print(f"  Auto-takes trade when probability ≥ {CONFIG['min_prob_threshold']}%{Style.RESET_ALL}")
    print(f"\n  {Fore.YELLOW}Starting scanner in 3 seconds...{Style.RESET_ALL}")

    telegram_startup(ce_contract, pe_contract, spot, vix)
    time.sleep(3)
    run_dual_scanner(ce_contract, pe_contract)


# ─────────────────────────────────────────────────────
# 📱 TELEGRAM BOT COMMAND LISTENER
# ─────────────────────────────────────────────────────
ADMIN_CHAT_IDS = {
    CONFIG["telegram_chat_id"],
    CONFIG["telegram_chat_id_2"],
}

_restart_flag = threading.Event()

def _tg_send(token, chat_id, text):
    """Send a Telegram message."""
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10
        )
    except Exception:
        pass

def _tg_send_admin(text):
    """Send message to all admin chats."""
    _tg_send(CONFIG["telegram_token"],   CONFIG["telegram_chat_id"],   text)
    _tg_send(CONFIG["telegram_token_2"], CONFIG["telegram_chat_id_2"], text)

def _save_token_to_env(new_token):
    """Save token to token.env file next to script."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.env")
    with open(env_path, "w") as f:
        f.write(f"UPSTOX_ACCESS_TOKEN={new_token}\n")

def _load_token_from_env():
    """Load token from token.env if it exists."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.env")
    if os.path.exists(env_path):
        with open(env_path, "r") as f:
            for line in f:
                if line.startswith("UPSTOX_ACCESS_TOKEN="):
                    token = line.strip().split("=", 1)[1]
                    if token:
                        CONFIG["access_token"] = token
                        os.environ["UPSTOX_ACCESS_TOKEN"] = token
                        print(f"  ✅ Token loaded from token.env")
                        return

def telegram_command_listener():
    """
    Polls Telegram for bot commands:
      /settoken <token>  — update Upstox access token live
      /setfile           — send as caption when uploading new .py file to replace script
      /status            — check scanner is alive
      /restart           — restart the process
    """
    bot_token = CONFIG["telegram_token"]
    last_update_id = None
    script_path = os.path.abspath(__file__)

    print("  📱 Telegram command listener started")
    print(f"     Commands: /settoken, /setfile, /status, /restart")

    while True:
        try:
            params = {"timeout": 30, "allowed_updates": ["message"]}
            if last_update_id:
                params["offset"] = last_update_id

            resp = requests.get(
                f"https://api.telegram.org/bot{bot_token}/getUpdates",
                params=params, timeout=35
            )
            data = resp.json()

            if not data.get("ok"):
                time.sleep(10)
                continue

            for update in data.get("result", []):
                last_update_id = update["update_id"] + 1
                msg      = update.get("message", {})
                chat_id  = str(msg.get("chat", {}).get("id", ""))
                text     = (msg.get("text") or msg.get("caption") or "").strip()
                document = msg.get("document")

                # Security: only accept from admin chats
                if chat_id not in ADMIN_CHAT_IDS:
                    continue

                # ── /settoken ──
                if text.lower().startswith("/settoken "):
                    new_token = text.split(" ", 1)[1].strip()
                    if len(new_token) > 20:
                        CONFIG["access_token"] = new_token
                        os.environ["UPSTOX_ACCESS_TOKEN"] = new_token
                        _save_token_to_env(new_token)
                        reply = "✅ Access token updated! Scanner now using new token."
                        print(f"\n  ✅ Token updated via Telegram")
                    else:
                        reply = "❌ Token looks invalid (too short). Try again."
                    _tg_send(bot_token, chat_id, reply)

                # ── /status ──
                elif text.lower() == "/status":
                    import platform
                    uptime_str = ""
                    try:
                        with open("/proc/uptime", "r") as f:
                            secs = float(f.read().split()[0])
                            h, m = divmod(int(secs), 3600)
                            m, s = divmod(m, 60)
                            uptime_str = f"Server uptime: {h}h {m}m"
                    except Exception:
                        uptime_str = ""
                    reply = (
                        f"✅ AutoOption scanner is RUNNING\n"
                        f"🖥 {platform.node()}\n"
                        f"🕐 {datetime.now(IST).strftime('%d-%b %H:%M:%S IST')}\n"
                        f"{uptime_str}"
                    )
                    _tg_send(bot_token, chat_id, reply)

                # ── /restart ──
                elif text.lower() == "/restart":
                    _tg_send(bot_token, chat_id, "🔄 Restarting scanner in 3 seconds...")
                    print("\n  🔄 Restart requested via Telegram")
                    time.sleep(3)
                    os.execv(sys.executable, [sys.executable] + sys.argv)

                # ── /setfile (document upload with caption /setfile) ──
                elif text.lower() == "/setfile" and document:
                    file_name = document.get("file_name", "")
                    if not file_name.endswith(".py"):
                        _tg_send(bot_token, chat_id, "❌ Please send a .py file with caption /setfile")
                        continue
                    try:
                        # Get file path from Telegram
                        file_id   = document["file_id"]
                        file_resp = requests.get(
                            f"https://api.telegram.org/bot{bot_token}/getFile",
                            params={"file_id": file_id}, timeout=10
                        ).json()
                        file_path = file_resp["result"]["file_path"]
                        file_url  = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"

                        # Download new script
                        new_content = requests.get(file_url, timeout=30).content

                        # Backup old script
                        backup_path = script_path + ".bak"
                        with open(backup_path, "wb") as f:
                            with open(script_path, "rb") as orig:
                                f.write(orig.read())

                        # Write new script
                        with open(script_path, "wb") as f:
                            f.write(new_content)

                        _tg_send(bot_token, chat_id,
                                 f"✅ Script updated to {file_name}!\n"
                                 f"Old script backed up as .bak\n"
                                 f"Send /restart to apply changes.")
                        print(f"\n  ✅ Script replaced via Telegram: {file_name}")

                    except Exception as e:
                        _tg_send(bot_token, chat_id, f"❌ File update failed: {e}")

                # ── /help ──
                elif text.lower() == "/help":
                    reply = (
                        "📱 AutoOption Bot Commands:\n\n"
                        "/settoken <token> — Update Upstox token\n"
                        "/status — Check scanner status\n"
                        "/restart — Restart scanner\n"
                        "/setfile — Send .py file with this caption to replace script\n"
                        "/help — Show this message"
                    )
                    _tg_send(bot_token, chat_id, reply)

        except Exception as e:
            print(f"  ⚠️  Telegram listener error: {e}")
            time.sleep(15)


def send_restart_alert():
    """Send startup/restart notification to Telegram."""
    try:
        now = datetime.now(IST).strftime("%d-%b %H:%M IST")
        _tg_send_admin(
            f"🚀 AutoOption scanner started/restarted\n"
            f"⏰ {now}\n"
            f"📱 Send /settoken <token> if token expired\n"
            f"Send /help for all commands"
        )
    except Exception:
        pass


if __name__ == "__main__":
    # Load token from token.env if exists (persists across restarts)
    _load_token_from_env()

    # Send startup alert to Telegram
    send_restart_alert()

    # Start Telegram command listener in background
    _listener = threading.Thread(target=telegram_command_listener, daemon=True)
    _listener.start()

    main()
