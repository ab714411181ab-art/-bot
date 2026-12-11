import os
from typing import Any, Dict, List, Optional

from smart_sources import TokenSnapshot, collect_smart_money_snapshots


def _to_float(value: Any) -> Optional[float]:
    """تحويل القيمة بأمان إلى float مع إرجاع None عند تعذر التحويل."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_trading_stopped() -> bool:
    """التحقق من مفتاح الإيقاف الطارئ STOP_ALL_TRADING."""
    val = str(os.getenv("STOP_ALL_TRADING", "0")).strip().lower()
    return val in {"1", "true", "yes", "on", "stop"}


def evaluate_six_conditions(activity: Dict[str, Any]) -> Dict[str, Any]:
    """
    تقييم الشروط الستة الصارمة لنسخ الشراء:
    1. محفظة المطور < 5%
    2. حصة أكبر 10 ملاك < 35%
    3. عدم وجود شراء مجمع (no bundled buys)
    4. السيولة مقفلة (liquidity locked)
    5. تغير السعر خلال ساعة <= 100%
    6. استمرار المحفظة الذكية في الاحتفاظ (still holding)
    """
    safe_activity = activity if isinstance(activity, dict) else {}
    raw_metrics = safe_activity.get("metrics")
    metrics = raw_metrics if isinstance(raw_metrics, dict) else {}

    dev_pct = _to_float(metrics.get("dev_wallet_pct"))
    top10_pct = _to_float(metrics.get("top10_holders_pct"))
    bundled_buys = metrics.get("bundled_buys")
    liq_locked = metrics.get("liquidity_locked")
    chg_1h = _to_float(metrics.get("price_change_1h_pct"))
    still_holding = bool(safe_activity.get("still_holding", False))
    has_new_buy = bool(safe_activity.get("has_new_buy", True))

    checks: Dict[str, bool] = {
        "dev_under_5pct": (dev_pct is not None and dev_pct < 5.0),
        "top10_under_35pct": (top10_pct is not None and top10_pct < 35.0),
        "no_bundled_buys": (bundled_buys is False),
        "liquidity_locked": (liq_locked is True),
        "change_1h_le_100pct": (chg_1h is not None and chg_1h <= 100.0),
        "smart_wallet_holding": still_holding,
    }

    passed_count = sum(1 for ok in checks.values() if ok)
    all_passed = all(checks.values()) and has_new_buy

    return {
        "passed": all_passed,
        "passed_count": passed_count,
        "total_conditions": 6,
        "checks": checks,
    }


def evaluate_dynamic_exit(
    entry_price: Optional[float],
    current_price: Optional[float],
    volume_spike: bool = False,
    smart_wallet_exited: bool = False,
) -> Dict[str, Any]:
    """
    قواعد الخروج الديناميكي:
    - خروج فوري إذا هبط السعر أسفل سعر الدخول.
    - تفعيل وقف متحرك عند ارتفاع الحجم (volume spike).
    - خروج إذا خرجت المحفظة الذكية.
    """
    if bool(smart_wallet_exited):
        return {"action": "EXIT_NOW", "reason": "خروج المحفظة الذكية من المركز"}

    entry_val = _to_float(entry_price)
    current_val = _to_float(current_price)
    if entry_val is not None and current_val is not None and current_val < entry_val:
        return {"action": "EXIT_NOW", "reason": "هبوط السعر أسفل سعر الدخول"}

    if bool(volume_spike):
        return {"action": "TRAILING_STOP", "reason": "تفعيل وقف متحرك بسبب ارتفاع الحجم"}

    return {"action": "HOLD", "reason": "الاستمرار وفق القواعد الحالية"}


def run_copy_engine_cycle(wallets_file: str = "smart_wallets.json") -> Dict[str, Any]:
    """تنفيذ دورة النسخ وتجهيز ملخص واضح لحالة المحافظ وسولانا والشروط الستة."""
    stopped = is_trading_stopped()

    try:
        raw_collected = collect_smart_money_snapshots(wallets_file=wallets_file)
    except TypeError:
        raw_collected = collect_smart_money_snapshots()

    collected = raw_collected if isinstance(raw_collected, dict) else {}
    raw_snapshots = collected.get("snapshots")
    snapshots: List[Dict[str, Any]] = (
        [x for x in raw_snapshots if isinstance(x, dict)]
        if isinstance(raw_snapshots, list)
        else []
    )

    approved_copies: List[Dict[str, Any]] = []
    evaluated_items: List[Dict[str, Any]] = []

    for item in snapshots:
        eval_res = evaluate_six_conditions(item)
        evaluated_items.append(
            {
                "wallet": item.get("wallet"),
                "chain": item.get("chain"),
                "token": item.get("token"),
                "passed": eval_res["passed"],
                "passed_count": eval_res["passed_count"],
                "note": item.get("note", ""),
            }
        )

        if not stopped and eval_res["passed"]:
            approved_copies.append(
                {
                    "wallet": item.get("wallet"),
                    "chain": item.get("chain"),
                    "token": item.get("token"),
                    "status": "APPROVED_TO_COPY",
                }
            )

    total_wallets = int(_to_float(collected.get("total_wallets")) or 0)
    solana_wallets_count = int(_to_float(collected.get("solana_wallets_count")) or 0)

    summary_lines = [
        "حالة تتبع المحافظ والأموال الذكية (سولانا + الشروط الـ6)",
        f"مفتاح الطوارئ (STOP_ALL_TRADING): {'إيقاف شامل' if stopped else 'نشط'}",
        f"إجمالي المحافظ المراقبة: {total_wallets} | محافظ سولانا: {solana_wallets_count}",
        "الشروط: مطور < 5% | أكبر 10 < 35% | بدون شراء مجمع | سيولة مقفلة | تغير 1س <= 100% | استمرار احتفاظ المحفظة",
        "الخروج الديناميكي: خروج عند كسر الدخول | وقف متحرك عند قفزة الحجم | خروج عند خروج المحفظة الذكية",
    ]

    if total_wallets == 0:
        summary_lines.append("لا توجد محافظ سولانا مضافة في القائمة حالياً.")
    else:
        summary_lines.append(f"عدد فرص النسخ المعتمدة في هذه الدورة: {len(approved_copies)}")

    return {
        "stopped": stopped,
        "total_wallets": total_wallets,
        "solana_wallets_count": solana_wallets_count,
        "approved_copies": approved_copies,
        "evaluated_items": evaluated_items,
        "summary_text": "\n".join(summary_lines),
    }


class SmartMoneyCopyEngine:
    """واجهة تشغيل محرك النسخ المتوافقة مع bot.py."""

    def __init__(self, wallets_file: str = "smart_wallets.json") -> None:
        self.wallets_file = wallets_file

    def is_stopped(self) -> bool:
        return is_trading_stopped()

    def evaluate_conditions(self, activity: Dict[str, Any]) -> Dict[str, Any]:
        return evaluate_six_conditions(activity)

    def evaluate_exit(
        self,
        entry_price: Optional[float],
        current_price: Optional[float],
        volume_spike: bool = False,
        smart_wallet_exited: bool = False,
    ) -> Dict[str, Any]:
        return evaluate_dynamic_exit(
            entry_price=entry_price,
            current_price=current_price,
            volume_spike=volume_spike,
            smart_wallet_exited=smart_wallet_exited,
        )

    def run_cycle(self, wallets_file: Optional[str] = None) -> Dict[str, Any]:
        target_file = wallets_file or self.wallets_file
        return run_copy_engine_cycle(wallets_file=target_file)
