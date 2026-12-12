from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from smart_sources import collect_smart_money_snapshots


@dataclass
class TokenSnapshot:
    wallet: str
    chain: str = "solana"
    token: Optional[str] = None
    still_holding: bool = False
    has_new_buy: bool = False
    note: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wallet": self.wallet,
            "chain": self.chain,
            "token": self.token,
            "still_holding": self.still_holding,
            "has_new_buy": self.has_new_buy,
            "note": self.note,
            "metrics": dict(self.metrics) if isinstance(self.metrics, dict) else {},
        }


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "locked", "ok"}
    return False


def is_trading_stopped() -> bool:
    return _to_bool(os.getenv("STOP_ALL_TRADING", "0"))


def evaluate_buy_conditions(candidate: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(candidate, dict):
        return {
            "passed": False,
            "reasons": ["بيانات العملة غير صالحة"],
            "checks": {},
        }

    dev_wallet_pct = _to_float(candidate.get("dev_wallet_pct"))
    top10_holders_pct = _to_float(candidate.get("top10_holders_pct"))
    no_bundled_buys = _to_bool(candidate.get("no_bundled_buys"))
    liquidity_locked = _to_bool(candidate.get("liquidity_locked"))
    price_change_1h_pct = _to_float(candidate.get("price_change_1h_pct"))
    smart_wallet_holding = _to_bool(candidate.get("smart_wallet_holding"))

    checks = {
        "dev_wallet_under_5pct": dev_wallet_pct is not None and dev_wallet_pct < 5.0,
        "top10_holders_under_35pct": top10_holders_pct is not None and top10_holders_pct < 35.0,
        "no_bundled_buys": no_bundled_buys,
        "liquidity_locked": liquidity_locked,
        "price_change_1h_le_100pct": price_change_1h_pct is not None and price_change_1h_pct <= 100.0,
        "smart_wallet_holding": smart_wallet_holding,
    }

    reasons: List[str] = []
    if not checks["dev_wallet_under_5pct"]:
        reasons.append(f"نسبة محفظة المطور غير مطابقة ({dev_wallet_pct}%)")
    if not checks["top10_holders_under_35pct"]:
        reasons.append(f"نسبة أعلى 10 محافظ غير مطابقة ({top10_holders_pct}%)")
    if not checks["no_bundled_buys"]:
        reasons.append("يوجد شراء مجمّع")
    if not checks["liquidity_locked"]:
        reasons.append("السيولة غير مقفلة")
    if not checks["price_change_1h_le_100pct"]:
        reasons.append(f"تغير السعر خلال ساعة مرتفع ({price_change_1h_pct}%)")
    if not checks["smart_wallet_holding"]:
        reasons.append("المحفظة الذكية لا تحتفظ بالعملة حالياً")

    return {
        "passed": all(checks.values()),
        "reasons": reasons,
        "checks": checks,
    }


def evaluate_exit_conditions(position: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(position, dict):
        return {"should_exit": False, "reasons": []}

    reasons: List[str] = []
    smart_wallet_exited = _to_bool(position.get("smart_wallet_exited"))
    pnl_pct = _to_float(position.get("pnl_pct"))
    stop_loss_pct = _to_float(position.get("stop_loss_pct"))
    take_profit_pct = _to_float(position.get("take_profit_pct"))

    if smart_wallet_exited:
        reasons.append("خروج المحفظة الذكية")
    if pnl_pct is not None and stop_loss_pct is not None and pnl_pct <= -abs(stop_loss_pct):
        reasons.append(f"تحقق وقف الخسارة ({pnl_pct}%)")
    if pnl_pct is not None and take_profit_pct is not None and pnl_pct >= abs(take_profit_pct):
        reasons.append(f"تحقق جني الأرباح ({pnl_pct}%)")

    return {
        "should_exit": len(reasons) > 0,
        "reasons": reasons,
    }


class SmartMoneyCopyEngine:
    def __init__(
        self,
        wallets_file: str = "smart_wallets.json",
        volume_spike_threshold: float = 2.0,
        trailing_trail_pct: float = 0.05,
        positions: Optional[List[Dict[str, Any]]] = None,
        candidates: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> None:
        self.wallets_file = str(Path(wallets_file))
        self.volume_spike_threshold = float(volume_spike_threshold)
        self.trailing_trail_pct = float(trailing_trail_pct)
        self.positions: List[Dict[str, Any]] = list(positions) if positions else []
        self.candidates: List[Dict[str, Any]] = list(candidates) if candidates else []
        self.extra_config: Dict[str, Any] = dict(kwargs)
        self.stopped_manual: bool = False

    def stop_everything_now(self, reason: str = "إيقاف طارئ") -> Dict[str, Any]:
        self.stopped_manual = True
        affected = len(self.positions)
        self.positions = []
        return {
            "stopped": True,
            "reason": str(reason),
            "affected_positions": affected,
        }

    def process_snapshot(self, snap: Any) -> str:
        if isinstance(snap, TokenSnapshot):
            data = snap.to_dict()
        elif isinstance(snap, dict):
            data = snap
        else:
            return ""

        wallet = str(data.get("wallet") or "").strip()
        token = data.get("token")
        has_new_buy = _to_bool(data.get("has_new_buy"))
        still_holding = _to_bool(data.get("still_holding"))

        if not wallet:
            return ""

        short_wallet = f"{wallet[:6]}...{wallet[-4:]}" if len(wallet) > 10 else wallet

        if is_trading_stopped() or self.stopped_manual:
            return f"🔴 محفظة {short_wallet}: متوقف بسبب مفتاح الإيقاف"

        if has_new_buy and token:
            metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
            eval_res = evaluate_buy_conditions(metrics)
            if eval_res["passed"]:
                return f"🟢 محفظة {short_wallet} | عملة {token}: مستوفية لشروط الشراء"
            reasons_txt = "، ".join(eval_res["reasons"])
            return f"🟡 محفظة {short_wallet} | عملة {token}: لم تستوفِ الشروط ({reasons_txt})"

        if still_holding and token:
            return f"🔵 محفظة {short_wallet} | عملة {token}: متابعة مستمرة"

        return ""

    def run_cycle(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        positions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        stopped = is_trading_stopped() or self.stopped_manual
        snapshots_data = collect_smart_money_snapshots(wallets_file=self.wallets_file)

        active_positions = list(positions) if positions is not None else self.positions
        active_candidates = list(candidates) if candidates is not None else self.candidates

        exits: List[Dict[str, Any]] = []
        kept_positions: List[Dict[str, Any]] = []
        for pos in active_positions:
            exit_eval = evaluate_exit_conditions(pos)
            if exit_eval["should_exit"]:
                exits.append({"position": pos, "reasons": exit_eval["reasons"]})
            else:
                kept_positions.append(pos)

        self.positions = kept_positions

        approved_entries: List[Dict[str, Any]] = []
        rejected_entries: List[Dict[str, Any]] = []

        if stopped:
            for cand in active_candidates:
                rejected_entries.append(
                    {
                        "candidate": cand,
                        "reasons": ["إيقاف التداول مفعل (STOP_ALL_TRADING)"],
                    }
                )
        else:
            for cand in active_candidates:
                result = evaluate_buy_conditions(cand)
                if result["passed"]:
                    approved_entries.append({"candidate": cand, "checks": result["checks"]})
                else:
                    rejected_entries.append({"candidate": cand, "reasons": result["reasons"]})

        return {
            "trading_stopped": stopped,
            "snapshots": snapshots_data,
            "exits": exits,
            "approved_entries": approved_entries,
            "rejected_entries": rejected_entries,
            "open_positions_count": len(self.positions),
        }

    def format_summary(self, cycle_result: Dict[str, Any]) -> str:
        snaps = cycle_result.get("snapshots", {})
        total_w = snaps.get("total_wallets", 0)
        sol_w = snaps.get("solana_wallets_count", 0)
        stopped = cycle_result.get("trading_stopped", False)
        approved = len(cycle_result.get("approved_entries", []))
        rejected = len(cycle_result.get("rejected_entries", []))
        exits = len(cycle_result.get("exits", []))

        status_line = "⛔ التداول متوقف (STOP_ALL_TRADING)" if stopped else "✅ التداول نشط"
        return (
            f"{status_line}\n"
            f"المحافظ: {sol_w} سولانا من أصل {total_w}\n"
            f"المرشحون: {approved} مقبول | {rejected} مرفوض | {exits} خروج"
        )


def run_copy_engine_cycle(wallets_file: str = "smart_wallets.json") -> Dict[str, Any]:
    engine = SmartMoneyCopyEngine(
        wallets_file=wallets_file,
        volume_spike_threshold=float(os.getenv("COPY_VOL_SPIKE_RATIO", "2.0")),
        trailing_trail_pct=float(os.getenv("COPY_TRAILING_PCT", "0.05")),
    )
    result = engine.run_cycle()
    result["summary_text"] = engine.format_summary(result)
    return result
