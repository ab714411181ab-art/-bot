import http.client
import json
import os
import time
from datetime import datetime, timezone, timedelta
import requests

BOT_TOKEN = os.getenv("BOT_TOKEN", "8587378071:AAEK0V9vRABxNwkdvSF7cuygClGG3FfHfbc")
CHAT_ID = os.getenv("CHAT_ID", "6205295592")
GEMINI_KEY = os.getenv("GEMINI_KEY", "AQ.Ab8RN6IHAwllr5qGosfg-yjtejorYYEXKFMSPfjq0sOucdTadQ")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "PAXGUSDT", "EVAAUSDT"]

MIN_RR = 1.4
MAX_DIFF_PCT = 4.5
MIN_CONF = 60
COOLDOWN = 3600
INTERVAL = int(os.getenv("INTERVAL", "600"))
RUN_ONCE = os.getenv("RUN_ONCE", "0") == "1"
SEND_START_MSG = os.getenv("SEND_START_MSG", "1") == "1"

TZ_OFFSET_HOURS = int(os.getenv("TZ_OFFSET_HOURS", "3"))

PORTFOLIO_HOLDINGS = {
    "BTCUSDT": 0.01,
    "ETHUSDT": 0.2,
    "SOLUSDT": 2.0,
    "PAXGUSDT": 0.1,
    "EVAAUSDT": 100.0,
}
PORTFOLIO_REPORT_EVERY = 1

# إعدادات طبقات الحماية والتقوية الجديدة
FEE_RT_PCT = float(os.getenv("FEE_RT_PCT", "0.19"))
MAX_EST_SLIPPAGE_PCT = float(os.getenv("MAX_EST_SLIPPAGE_PCT", "0.10"))
MIN_TP1_FEE_MULT = float(os.getenv("MIN_TP1_FEE_MULT", "3.0"))
MAX_OPEN_RISK_PCT = float(os.getenv("MAX_OPEN_RISK_PCT", "2.0"))
SESSION_LOSS_CAP_PCT = float(os.getenv("SESSION_LOSS_CAP_PCT", "3.0"))
MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "3"))
SHOCK_MOVE_PCT = float(os.getenv("SHOCK_MOVE_PCT", "3.0"))
PERPS_CASH_REF = float(os.getenv("PERPS_CASH_REF", "500.0"))
CORRELATED_SYMBOLS = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}

last_alert = {}
cycle_count = 0
last_prices = {}
consecutive_losses = 0
session_realized_pnl = 0.0
active_sim_positions = []
slow_steps_streak = 0

BASE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json",
}

KRAKEN_MAP = {
    "BTCUSDT": "XBTUSD",
    "ETHUSDT": "ETHUSD",
    "SOLUSDT": "SOLUSD",
}

GATE_MAP = {
    "BTCUSDT": "BTC_USDT",
    "ETHUSDT": "ETH_USDT",
    "SOLUSDT": "SOL_USDT",
    "PAXGUSDT": "PAXG_USDT",
    "EVAAUSDT": "EVAA_USDT",
}

CG_MAP = {
    "BTCUSDT": "bitcoin",
    "ETHUSDT": "ethereum",
    "SOLUSDT": "solana",
    "PAXGUSDT": "pax-gold",
    "EVAAUSDT": "evaa-protocol",
}


def format_time_12h(dt_utc=None):
    if dt_utc is None:
        dt_utc = datetime.now(timezone.utc)
    local_dt = dt_utc + timedelta(hours=TZ_OFFSET_HOURS)
    hour_24 = local_dt.hour
    minute = local_dt.minute
    period = "ص" if hour_24 < 12 else "م"
    hour_12 = hour_24 % 12
    if hour_12 == 0:
        hour_12 = 12
    return f"{hour_12:02d}:{minute:02d} {period}"


def record_step_health(elapsed_ms):
    global slow_steps_streak
    if elapsed_ms > 15000.0:
        slow_steps_streak += 1
        if slow_steps_streak >= 3:
            slow_steps_streak = 0
            print("⚠️ تحذير صحة التنفيذ: 3 خطوات بطيئة متتالية (>15s)")
    else:
        slow_steps_streak = 0


def http_get_json(url, params=None, timeout=15, retries=3):
    last_err = None
    for attempt in range(retries):
        t0 = time.time()
        try:
            r = requests.get(url, params=params, headers=BASE_HEADERS, timeout=timeout)
            record_step_health((time.time() - t0) * 1000.0)
            if r.status_code == 200:
                return r.json(), None
            last_err = f"HTTP {r.status_code}: {r.text[:120]}"
        except Exception as e:
            record_step_health((time.time() - t0) * 1000.0)
            last_err = repr(e)
        if attempt < retries - 1:
            time.sleep(1.5 + attempt)
    return None, last_err


def http_post_json(url, payload, timeout=20, retries=3):
    last_err = None
    headers = {**BASE_HEADERS, "Content-Type": "application/json"}
    for attempt in range(retries):
        t0 = time.time()
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=timeout)
            record_step_health((time.time() - t0) * 1000.0)
            if r.status_code == 200:
                return r.json()
            last_err = f"HTTP {r.status_code}: {r.text[:140]}"
        except Exception as e:
            record_step_health((time.time() - t0) * 1000.0)
            last_err = repr(e)
        if attempt < retries - 1:
            time.sleep(2.0 + attempt)
    raise RuntimeError(last_err or "فشل طلب POST")


def _parse_binance(data):
    if not isinstance(data, list) or len(data) < 20:
        return []
    rows = data[-24:]
    return [
        {"o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        for x in rows
    ]


def _parse_kraken(data):
    res = data.get("result", {}) if isinstance(data, dict) else {}
    key = next((k for k in res if k != "last"), None)
    rows = res.get(key, [])[-24:] if key else []
    return [
        {"o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[6])}
        for x in rows
    ]


def _parse_gate(data):
    if not isinstance(data, list) or len(data) < 20:
        return []
    rows = list(reversed(data))[-24:]
    return [
        {"o": float(x[5]), "h": float(x[3]), "l": float(x[4]), "c": float(x[2]), "v": float(x[1])}
        for x in rows
    ]


def _parse_cg(data):
    if not isinstance(data, list) or len(data) < 20:
        return []
    rows = data[-24:]
    return [
        {"o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": 0.0}
        for x in rows
    ]


def get_ohlcv_tf(sym, tf="1h"):
    errs = []
    bn_interval = "15m" if tf == "15m" else "1h"

    bn_data, bn_err = http_get_json(
        "https://api.binance.com/api/v3/klines",
        params={"symbol": sym, "interval": bn_interval, "limit": 24},
        timeout=12,
        retries=2,
    )
    bn_candles = _parse_binance(bn_data) if bn_data else []
    if len(bn_candles) >= 20:
        return bn_candles, "Binance"
    if bn_err:
        errs.append(f"Binance({tf}):{bn_err}")

    kr_interval = 15 if tf == "15m" else 60
    gt_interval = "15m" if tf == "15m" else "1h"
    for _ in range(2):
        if sym in KRAKEN_MAP:
            data, err = http_get_json(
                "https://api.kraken.com/0/public/OHLC",
                params={"pair": KRAKEN_MAP[sym], "interval": kr_interval},
            )
            candles = _parse_kraken(data) if data else []
            if len(candles) >= 20:
                return candles, "Kraken (Backup)"
            if err:
                errs.append(f"Kraken:{err}")

        if sym in GATE_MAP:
            data, err = http_get_json(
                "https://api.gateio.ws/api/v4/spot/candlesticks",
                params={"currency_pair": GATE_MAP[sym], "interval": gt_interval, "limit": 24},
            )
            candles = _parse_gate(data) if data else []
            if len(candles) >= 20:
                return candles, "Gate.io (Backup)"
            if err:
                errs.append(f"Gate:{err}")

        if tf == "1h" and sym in CG_MAP:
            data, err = http_get_json(
                f"https://api.coingecko.com/api/v3/coins/{CG_MAP[sym]}/ohlc",
                params={"vs_currency": "usd", "days": 7},
            )
            candles = _parse_cg(data) if data else []
            if len(candles) >= 20:
                return candles, "CoinGecko (Backup)"
            if err:
                errs.append(f"CG:{err}")

        time.sleep(1.5)

    raise RuntimeError(" | ".join(errs) if errs else f"تعذر جلب شموع {tf}")


def detect_order_block(candles, price):
    bull_ob = None
    bear_ob = None
    for i in range(2, len(candles) - 1):
        prev_c = candles[i - 1]
        curr_c = candles[i]
        if prev_c["c"] < prev_c["o"] and curr_c["c"] > curr_c["o"] and curr_c["h"] > prev_c["h"]:
            bull_ob = (min(prev_c["l"], prev_c["o"]), max(prev_c["h"], prev_c["o"]))
        if prev_c["c"] > prev_c["o"] and curr_c["c"] < curr_c["o"] and curr_c["l"] < prev_c["l"]:
            bear_ob = (min(prev_c["l"], prev_c["o"]), max(prev_c["h"], prev_c["o"]))

    near_bull_ob = False
    near_bear_ob = False
    if bull_ob:
        lo, hi = bull_ob
        near_bull_ob = (lo * 0.992) <= price <= (hi * 1.012)
    if bear_ob:
        lo, hi = bear_ob
        near_bear_ob = (lo * 0.988) <= price <= (hi * 1.008)

    return {
        "bull_ob": bull_ob,
        "bear_ob": bear_ob,
        "near_bull_ob": near_bull_ob,
        "near_bear_ob": near_bear_ob,
    }


def get_liquidity_and_whales(sym, c15, c1h):
    price = c15[-1]["c"]
    vols15 = [c.get("v", 0.0) for c in c15[:-1] if c.get("v", 0.0) > 0]
    avg_vol15 = (sum(vols15) / len(vols15)) if vols15 else 0.0
    curr_vol15 = c15[-1].get("v", 0.0)
    vol_ratio15 = (curr_vol15 / avg_vol15) if avg_vol15 > 0 else 1.0

    prev_low15 = min(c["l"] for c in c15[-11:-1])
    prev_high15 = max(c["h"] for c in c15[-11:-1])
    sweep_bull15 = (c15[-1]["l"] < prev_low15) and (price > prev_low15)
    sweep_bear15 = (c15[-1]["h"] > prev_high15) and (price < prev_high15)

    prev_low1h = min(c["l"] for c in c1h[-11:-1])
    prev_high1h = max(c["h"] for c in c1h[-11:-1])
    sweep_bull1h = (c1h[-1]["l"] < prev_low1h) and (price > prev_low1h)
    sweep_bear1h = (c1h[-1]["h"] > prev_high1h) and (price < prev_high1h)

    imbalance_ratio = 1.0
    whale_side = "محايد"
    book_data, _ = http_get_json(
        "https://api.binance.com/api/v3/depth",
        params={"symbol": sym, "limit": 50},
        timeout=10,
        retries=2,
    )
    if isinstance(book_data, dict):
        bids = book_data.get("bids", [])
        asks = book_data.get("asks", [])
        bid_notional = sum(float(p) * float(q) for p, q in bids[:25])
        ask_notional = sum(float(p) * float(q) for p, q in asks[:25])
        if ask_notional > 0:
            imbalance_ratio = bid_notional / ask_notional
        if imbalance_ratio >= 1.25:
            whale_side = "تجميع شراء (Bids أقوى)"
        elif imbalance_ratio <= 0.80:
            whale_side = "تصريف بيع (Asks أقوى)"

    sweep_bull = sweep_bull15 or sweep_bull1h
    sweep_bear = sweep_bear15 or sweep_bear1h
    whale_signal = (vol_ratio15 >= 1.35) or sweep_bull or sweep_bear or (imbalance_ratio >= 1.25 or imbalance_ratio <= 0.80)

    return {
        "vol_ratio": vol_ratio15,
        "sweep_bull": sweep_bull,
        "sweep_bear": sweep_bear,
        "imbalance_ratio": imbalance_ratio,
        "whale_side": whale_side,
        "whale_signal": whale_signal,
    }


def get_portfolio_snapshot(prices_map):
    total_val = 0.0
    breakdown_lines = []
    for sym, qty in PORTFOLIO_HOLDINGS.items():
        px = prices_map.get(sym) or last_prices.get(sym)
        if px and qty > 0:
            val = px * qty
            total_val += val
            breakdown_lines.append(f"• {sym}: {qty} × {px:.4f} = ${val:,.2f}")
        elif qty > 0:
            breakdown_lines.append(f"• {sym}: {qty} × غير متوفر حالياً")
    return {
        "total_val": total_val,
        "breakdown": "\n".join(breakdown_lines) if breakdown_lines else "• لا توجد أرصدة مسعرة حالياً",
    }


def compute_breakeven_price(action, entry, fee_rt_pct=FEE_RT_PCT):
    factor = fee_rt_pct / 100.0
    if str(action).upper() == "BUY":
        return entry * (1.0 + factor)
    return entry * (1.0 - factor)


def check_hardening_layers(sym, act, entry, sl, tp, price, c15, c1h, liq_info):
    c1h_close = c1h[-1]["c"]
    if c1h_close > 0:
        tf_gap_pct = abs(price - c1h_close) / c1h_close * 100.0
        if tf_gap_pct > 8.0:
            return False, f"TF Price Gap {tf_gap_pct:.1f}%", 1.0

    est_slippage_pct = max(0.02, min(0.25, abs(liq_info["imbalance_ratio"] - 1.0) * 0.08))
    if est_slippage_pct > MAX_EST_SLIPPAGE_PCT:
        return False, f"Est Slippage {est_slippage_pct:.2f}%", 1.0

    tp1_move_pct = abs(tp - entry) / entry * 100.0
    if tp1_move_pct < (FEE_RT_PCT * MIN_TP1_FEE_MULT):
        return False, "Target under 3x fees", 1.0

    if consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
        return False, "Streak Stop", 1.0

    session_loss_cap_usd = PERPS_CASH_REF * (SESSION_LOSS_CAP_PCT / 100.0)
    if abs(min(0.0, session_realized_pnl)) >= session_loss_cap_usd:
        return False, "Session Stop", 1.0

    if sym in CORRELATED_SYMBOLS:
        for pos in active_sim_positions:
            if pos.get("symbol") in CORRELATED_SYMBOLS and pos.get("side") == act:
                return False, "Same Direction Corr", 1.0

    risk_mult = 1.0
    last15 = c15[-1]
    candle_span_pct = ((last15["h"] - last15["l"]) / max(last15["c"], 1e-9)) * 100.0
    if candle_span_pct >= SHOCK_MOVE_PCT:
        risk_mult = 0.5

    return True, "OK", risk_mult


def propose(sym, c15, c1h, ob15, ob1h, liq_info):
    price = c15[-1]["c"]
    recent15 = c15[-10:]
    recent1h = c1h[-10:]

    prompt = (
        f"You are a disciplined multi-timeframe (15m + 1h) smart-money analyst. Analyze {sym}. "
        f"Current close: {price}. "
        f"1h OB: near_bull={ob1h['near_bull_ob']} {ob1h['bull_ob']}, near_bear={ob1h['near_bear_ob']} {ob1h['bear_ob']}. "
        f"15m OB: near_bull={ob15['near_bull_ob']} {ob15['bull_ob']}, near_bear={ob15['near_bear_ob']} {ob15['bear_ob']}. "
        f"Liquidity/whales: vol15_ratio={liq_info['vol_ratio']:.2f}, sweep_bull={liq_info['sweep_bull']}, "
        f"sweep_bear={liq_info['sweep_bear']}, whale_side={liq_info['whale_side']}, imbalance={liq_info['imbalance_ratio']:.2f}. "
        f"Recent 15m: {json.dumps(recent15)}. Recent 1h: {json.dumps(recent1h)}. "
        f"Propose BUY or SELL only when 15m/1h OB aligns with liquidity/whale clues; otherwise NONE. "
        f'Return JSON only: {{"action":"BUY"|"SELL"|"NONE","entry":number,"stop_loss":number,"take_profit":number,"confidence":0-100,"tf_used":"15m+1h","reason":"short arabic"}}'
    )
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_KEY}"
        res = http_post_json(
            url,
            {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.2}},
            timeout=16,
            retries=2,
        )
        txt = res["candidates"][0]["content"]["parts"][0]["text"].strip()
        if txt.startswith("```"):
            txt = txt.strip("`").replace("json", "", 1).strip()
        data = json.loads(txt)
        if isinstance(data, dict) and "action" in data:
            return data
    except Exception:
        pass

    rng = max(sum((c["h"] - c["l"]) for c in c15[-8:]) / 8, price * 0.003)
    bull_ok = ob15["near_bull_ob"] or ob1h["near_bull_ob"]
    bear_ok = ob15["near_bear_ob"] or ob1h["near_bear_ob"]

    if bull_ok and (liq_info["sweep_bull"] or liq_info["imbalance_ratio"] >= 1.15):
        tf_txt = "1h + 15m" if (ob1h["near_bull_ob"] and ob15["near_bull_ob"]) else ("1h" if ob1h["near_bull_ob"] else "15m")
        return {
            "action": "BUY",
            "entry": price,
            "stop_loss": price - rng,
            "take_profit": price + rng * 1.6,
            "confidence": 68,
            "tf_used": tf_txt,
            "reason": f"منطقة طلب ({tf_txt}) بدعم سيولة شراء",
        }
    if bear_ok and (liq_info["sweep_bear"] or liq_info["imbalance_ratio"] <= 0.85):
        tf_txt = "1h + 15m" if (ob1h["near_bear_ob"] and ob15["near_bear_ob"]) else ("1h" if ob1h["near_bear_ob"] else "15m")
        return {
            "action": "SELL",
            "entry": price,
            "stop_loss": price + rng,
            "take_profit": price - rng * 1.6,
            "confidence": 68,
            "tf_used": tf_txt,
            "reason": f"منطقة عرض ({tf_txt}) بدعم سيولة بيع",
        }
    return {"action": "NONE", "confidence": 40, "tf_used": "15m+1h", "reason": "لا يوجد تطابق OB + سيولة"}


def check_harness(sym, prop, price, c15, c1h, ob15, ob1h, liq_info):
    act = str(prop.get("action", "NONE")).upper()
    if act not in ("BUY", "SELL"):
        return False, "NONE", 0.0, 1.0
    if time.time() - last_alert.get(sym, 0) < COOLDOWN:
        return False, "Cooldown", 0.0, 1.0

    has_bull_ob = ob15["near_bull_ob"] or ob1h["near_bull_ob"]
    has_bear_ob = ob15["near_bear_ob"] or ob1h["near_bear_ob"]

    if act == "BUY" and not has_bull_ob:
        return False, "No Bullish OB (15m/1h)", 0.0, 1.0
    if act == "SELL" and not has_bear_ob:
        return False, "No Bearish OB (15m/1h)", 0.0, 1.0
    if not liq_info["whale_signal"]:
        return False, "No Whale/Liq", 0.0, 1.0

    try:
        conf = float(prop.get("confidence", 0))
        entry = float(prop["entry"])
        sl = float(prop["stop_loss"])
        tp = float(prop["take_profit"])
    except Exception:
        return False, "Invalid fields", 0.0, 1.0

    if conf < MIN_CONF:
        return False, f"Conf {conf:.0f}%", 0.0, 1.0
    if min(entry, sl, tp) <= 0 or price <= 0:
        return False, "Invalid price", 0.0, 1.0

    risk = (entry - sl) if act == "BUY" else (sl - entry)
    reward = (tp - entry) if act == "BUY" else (entry - tp)
    if risk <= 0 or reward <= 0:
        return False, "Bad direction", 0.0, 1.0

    rr = reward / risk
    if rr < MIN_RR:
        return False, f"R:R {rr:.2f}", rr, 1.0

    diff = abs(entry - price) / price * 100
    if diff > MAX_DIFF_PCT:
        return False, f"Diff {diff:.2f}%", rr, 1.0

    hard_ok, hard_reason, risk_mult = check_hardening_layers(sym, act, entry, sl, tp, price, c15, c1h, liq_info)
    if not hard_ok:
        return False, hard_reason, rr, risk_mult

    return True, "OK", rr, risk_mult


def send_tg(text, retries=4):
    last_err = None
    body_bytes = json.dumps({"chat_id": str(CHAT_ID).strip(), "text": str(text)}, ensure_ascii=False).encode("utf-8")
    path = f"/bot{str(BOT_TOKEN).strip()}/sendMessage"
    headers = {
        "Host": "api.telegram.org",
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(body_bytes)),
        "Connection": "close",
    }
    for attempt in range(retries):
        conn = None
        try:
            conn = http.client.HTTPSConnection("api.telegram.org", port=443, timeout=20)
            conn.request("POST", path, body=body_bytes, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status == 200:
                parsed = json.loads(raw)
                if parsed.get("ok"):
                    return parsed
                last_err = f"Telegram rejected: {parsed}"
            else:
                last_err = f"HTTP {resp.status}: {raw[:140]}"
        except Exception as e:
            last_err = repr(e)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        if attempt < retries - 1:
            time.sleep(2.0 + attempt)
    raise RuntimeError(last_err or "فشل إرسال رسالة تليجرام")


def run_cycle():
    global cycle_count
    cycle_count += 1
    t_label = format_time_12h()
    print(f"\n--- {t_label} | دورة #{cycle_count} ---")
    cycle_prices = {}

    for sym in SYMBOLS:
        try:
            c15, src15 = get_ohlcv_tf(sym, "15m")
            c1h, src1h = get_ohlcv_tf(sym, "1h")
            price = c15[-1]["c"]
            cycle_prices[sym] = price
            last_prices[sym] = price

            ob15 = detect_order_block(c15, price)
            ob1h = detect_order_block(c1h, price)
            liq_info = get_liquidity_and_whales(sym, c15, c1h)
            prop = propose(sym, c15, c1h, ob15, ob1h, liq_info)

            ok, reason, rr, risk_mult = check_harness(sym, prop, price, c15, c1h, ob15, ob1h, liq_info)
            src_label = src15 if src15 == src1h else f"{src15}/{src1h}"
            if not ok:
                print(f"[{sym}] ({src_label}) مرفوض: {reason}")
            else:
                if prop["action"] == "BUY":
                    ob_txt = f"1h:{ob1h['bull_ob']} | 15m:{ob15['bull_ob']}"
                else:
                    ob_txt = f"1h:{ob1h['bear_ob']} | 15m:{ob15['bear_ob']}"

                be_px = compute_breakeven_price(prop["action"], float(prop["entry"]), FEE_RT_PCT)
                msg = (
                    f"📊 تنبيه دخول ({sym}) — {t_label}\n"
                    f"• الاتجاه: {prop['action']} ({prop.get('tf_used', '15m+1h')})\n"
                    f"• السعر: {price}\n"
                    f"• الدخول: {prop['entry']}\n"
                    f"• الوقف: {prop['stop_loss']}\n"
                    f"• الهدف: {prop['take_profit']}\n"
                    f"• وقف التعادل (+رسوم): {be_px:.6f}\n"
                    f"• مضاعف المخاطرة المقترح: {risk_mult:.2f}x\n"
                    f"• R:R: {rr:.2f}\n"
                    f"• الثقة: {prop.get('confidence', '')}%\n"
                    f"• منطقة OB: {ob_txt}\n"
                    f"• معطيات السيولة/الحيتان: {liq_info['whale_side']} | Vol15 x{liq_info['vol_ratio']:.2f}\n"
                    f"• المصدر: {src_label}\n"
                    f"• السبب: {prop.get('reason','')}"
                )
                send_tg(msg)
                last_alert[sym] = time.time()
                active_sim_positions.append({"symbol": sym, "side": prop["action"], "ts": time.time()})
                print(f"[{sym}] ({src_label}) معتمد ✅ وأُرسل إلى تليجرام")
        except Exception as e:
            print(f"❌ {sym}: {str(e)[:200]}")
        time.sleep(4)

    if cycle_count % PORTFOLIO_REPORT_EVERY == 0 and (cycle_prices or last_prices):
        try:
            time.sleep(2)
            snap = get_portfolio_snapshot(cycle_prices)
            port_msg = (
                f"💼 تقرير المحفظة ({format_time_12h()})\n"
                f"• إجمالي القيمة التقديرية: ${snap['total_val']:,.2f}\n"
                f"{snap['breakdown']}"
            )
            send_tg(port_msg)
            print("💼 تم إرسال تقرير المحفظة إلى تليجرام ✅")
        except Exception as e:
            print(f"⚠️ تعذر إرسال تقرير المحفظة: {e}")


def main():
    print(f"🚀 البوت يعمل الآن ({format_time_12h()} | أطر 15m + 1h | Binance + OB وسيولة الحيتان)...")
    if SEND_START_MSG:
        try:
            send_tg(
                f"✅ تم تشغيل البوت بنجاح ({format_time_12h()})\n"
                f"• الأطر الزمنية: 15m + 1h\n"
                f"• المصدر الأساسي: Binance\n"
                f"• الفلترة: Order Block + سيولة/حيتان + Harness + طبقات الحماية"
            )
            print("📩 رسالة اختبار البدء وصلت إلى تليجرام")
        except Exception as e:
            print(f"⚠️ فشل اختبار إرسال البدء: {e}")

    while True:
        run_cycle()
        if RUN_ONCE:
            break
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
from copy_engine import SmartMoneyCopyEngine
from smart_sources import build_snapshots_from_smart_sources

_copy_engine = SmartMoneyCopyEngine(
    volume_spike_threshold=float(os.getenv("COPY_VOL_SPIKE_RATIO", "2.0")),
    trailing_trail_pct=float(os.getenv("COPY_TRAIL_PCT", "0.05")),
)


def _fmt_12h_now() -> str:
    tz_offset = int(os.getenv("TZ_OFFSET_HOURS", "3"))
    dt = datetime.now(timezone.utc) + timedelta(hours=tz_offset)
    period = "ص" if dt.hour < 12 else "م"
    h12 = dt.hour % 12
    if h12 == 0:
        h12 = 12
    return f"{h12:02d}:{dt.minute:02d} {period}"


def run_smart_copy_hook(send_tg_func) -> None:
    stamp = _fmt_12h_now()

    if os.getenv("STOP_ALL_TRADING", "0") == "1" or _copy_engine.kill_all_active:
        res = _copy_engine.stop_everything_now("تم تفعيل الإيقاف الفوري عند الوصول")
        msg = (
            f"⛔ إيقاف شامل لمحرك النسخ ({stamp})\n"
            f"• الحالة: متوقف بالكامل\n"
            f"• السبب: {res['reason']}\n"
            f"• الصفقات المتأثرة: {res['affected_positions']}"
        )
        send_tg_func(msg)
        return

    snapshots = build_snapshots_from_smart_sources()
    for snap in snapshots:
        status_text = _copy_engine.process_snapshot(snap)
        if any(tag in status_text for tag in ["🟢", "🔴", "🟡", "🟠"]):
            send_tg_func(f"🤖 محرك النسخ ({stamp})\n{status_text}'' )

    
from copy_engine import run_copy_engine_cycle


def build_smart_money_report(wallets_file: str = "smart_wallets.json") -> str:
    """تشغيل دورة محرك النسخ وإرجاع الملخص الكامل جاهزًا للسجل وتليجرام."""
    cycle_result = run_copy_engine_cycle(wallets_file=wallets_file)
    summary_text = cycle_result.get("summary_text", "")
    print(summary_text)
    return summary_text
