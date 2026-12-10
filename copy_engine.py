import json
import os
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Tuple


@dataclass
class TokenSnapshot:
    symbol: str
    smart_wallet: str
    entry_price: float
    current_price: float
    price_1h_ago: float
    dev_wallet_pct: float
    top10_holders_pct: float
    bundled_buys_detected: bool
    liquidity_locked: bool
    smart_wallet_still_holding: bool
    volume_ratio_vs_avg: float


@dataclass
class CopiedPosition:
    symbol: str
    smart_wallet: str
    entry_price: float
    highest_price: float
    trailing_stop_active: bool = False
    trailing_stop_price: Optional[float] = None
    status: str = "OPEN"


class SmartMoneyCopyEngine:
    def __init__(
        self,
        state_file: str = "copy_engine_state.json",
        kill_switch_file: str = "KILL_SWITCH.flag",
        volume_spike_threshold: float = 2.0,
        trailing_trail_pct: float = 0.05,
    ):
        self.state_file = state_file
        self.kill_switch_file = kill_switch_file
        self.volume_spike_threshold = volume_spike_threshold
        self.trailing_trail_pct = trailing_trail_pct
        self.positions: Dict[str, CopiedPosition] = {}
        self.kill_all_active: bool = False
        self._load_state()

    def _load_state(self) -> None:
        if os.path.exists(self.kill_switch_file) or os.getenv("STOP_ALL_TRADING", "0") == "1":
            self.kill_all_active = True

        if os.path.exists(self.state_file):
            with open(self.state_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
                self.kill_all_active = bool(raw.get("kill_all_active", self.kill_all_active))
                for sym, pos_data in raw.get("positions", {}).items():
                    self.positions[sym] = CopiedPosition(**pos_data)

    def _save_state(self) -> None:
        payload = {
            "kill_all_active": self.kill_all_active,
            "positions": {sym: asdict(pos) for sym, pos in self.positions.items()},
        }
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def stop_everything_now(self, reason: str = "User arrived - Stop All") -> Dict[str, str]:
        self.kill_all_active = True
        with open(self.kill_switch_file, "w", encoding="utf-8") as f:
            f.write(reason)

        closed_symbols = []
        for sym, pos in self.positions.items():
            if pos.status == "OPEN":
                pos.status = "STOPPED_BY_KILL_SWITCH"
                closed_symbols.append(sym)

        self._save_state()
        return {
            "status": "STOPPED",
            "reason": reason,
            "affected_positions": ", ".join(closed_symbols) if closed_symbols else "None",
        }

    def resume_after_arrival(self) -> Dict[str, str]:
        self.kill_all_active = False
        if os.path.exists(self.kill_switch_file):
            os.remove(self.kill_switch_file)
        self._save_state()
        return {"status": "RESUMED", "message": "تم إلغاء الإيقاف الكامل واستئناف المراقبة."}

    def check_six_conditions(self, snap: TokenSnapshot) -> Tuple[bool, List[str]]:
        reasons: List[str] = []

        if snap.dev_wallet_pct >= 5.0:
            reasons.append(f"محفظة المطورين {snap.dev_wallet_pct:.2f}% (يجب أن تكون أقل من 5%)")

        if snap.top10_holders_pct >= 35.0:
            reasons.append(f"أفضل 10 محافظ {snap.top10_holders_pct:.2f}% (يجب أن تكون أقل من 35%)")

        if snap.bundled_buys_detected:
            reasons.append("تم رصد عمليات شراء مجمعة")

        if not snap.liquidity_locked:
            reasons.append("السيولة غير مقفلة")

        price_change_1h_pct = (
            ((snap.current_price - snap.price_1h_ago) / snap.price_1h_ago) * 100.0
            if snap.price_1h_ago > 0
            else 0.0
        )
        if price_change_1h_pct > 100.0:
            reasons.append(f"الصعود خلال ساعة {price_change_1h_pct:.2f}% (يتجاوز 100%)")

        if not snap.smart_wallet_still_holding:
            reasons.append("المحفظة الذكية لم تعد تحتفظ بالصفقة")

        return (len(reasons) == 0), reasons

    def process_snapshot(self, snap: TokenSnapshot) -> str:
        self._load_state()

        if self.kill_all_active:
            return f"⛔ [{snap.symbol}] متوقف بالكامل: تم تفعيل إيقاف الطوارئ (وصول المستخدم)."

        sym = snap.symbol
        existing = self.positions.get(sym)

        if not existing or existing.status != "OPEN":
            passed, failed_reasons = self.check_six_conditions(snap)
            if not passed:
                return f"⏭️ [{sym}] لم يُنسخ الشراء — الأسباب: " + " | ".join(failed_reasons)

            self.positions[sym] = CopiedPosition(
                symbol=sym,
                smart_wallet=snap.smart_wallet,
                entry_price=snap.current_price,
                highest_price=snap.current_price,
                trailing_stop_active=False,
                trailing_stop_price=None,
                status="OPEN",
            )
            self._save_state()
            return (
                f"🟢 [{sym}] تم نسخ الشراء بنجاح (اجتاز الشروط الستة) | "
                f"المحفظة: {snap.smart_wallet} | الدخول: {snap.current_price}"
            )

        if snap.current_price > existing.highest_price:
            existing.highest_price = snap.current_price

        if snap.current_price < existing.entry_price:
            existing.status = "CLOSED"
            self._save_state()
            return (
                f"🔴 [{sym}] خروج فوري بسبب انخفاض السعر عن الدخول "
                f"({snap.current_price} < {existing.entry_price})"
            )

        if snap.volume_ratio_vs_avg >= self.volume_spike_threshold:
            existing.trailing_stop_active = True
            new_trail = existing.highest_price * (1.0 - self.trailing_trail_pct)
            if existing.trailing_stop_price is None or new_trail > existing.trailing_stop_price:
                existing.trailing_stop_price = new_trail

        if existing.trailing_stop_active and existing.trailing_stop_price is not None:
            if snap.current_price <= existing.trailing_stop_price:
                existing.status = "CLOSED"
                self._save_state()
                return (
                    f"🟡 [{sym}] خروج عبر إيقاف الخسارة المتحرك عند {snap.current_price} "
                    f"(مستوى الوقف المتحرك: {existing.trailing_stop_price:.6f})"
                )

        if not snap.smart_wallet_still_holding:
            existing.status = "CLOSED"
            self._save_state()
            return f"🟠 [{sym}] خروج لأن المحفظة الذكية ({snap.smart_wallet}) لم تعد تحتفظ بالصفقة."

        trail_info = (
            f"مفعّل (الوقف: {existing.trailing_stop_price:.6f})"
            if existing.trailing_stop_active and existing.trailing_stop_price is not None
            else "غير مفعّل"
        )
        self._save_state()
        return (
            f"🔵 [{sym}] احتفاظ بالصفقة | الدخول: {existing.entry_price} | "
            f"الحالي: {snap.current_price} | حجم التداول: x{snap.volume_ratio_vs_avg:.2f} | "
            f"الوقف المتحرك: {trail_info}"
        )
