import os
from typing import Any, Dict, List, Optional

from smart_sources import collect_smart_money_snapshots


def is_trading_stopped() -> bool:
    """التحقق من مفتاح الإيقاف الطارئ STOP_ALL_TRADING."""
    val = str(os.getenv("STOP_ALL_TRADING", "0")).strip().lower()
    return val in {"1", "true", "yes", "on", "stop"}


def evaluate_six_conditions(activity: Dict[str, Any]) -> Dict[str, Any]:
    """
    تقييم الشروط الستة الصارمة لنسخ الشراء:
    1. محفظة المطور < 5%
    2. حصة أكبر 10 ملاك < 35%
    3. عدم وجود شراء مجمّع (no bundled buys)
    4. السيولة مقفلة (liquidity locked)
    5. تغير السعر خلال ساعة <= 100%
    6. استمرار المحفظة الذكية في الاحتفاظ (still holding)
    """
    metrics = activity.get("metrics") or {}
    dev_pct = metrics.get("dev_wallet_pct")
    top10_pct = metrics.get("top10_holders_pct")
    bundled_buys = metrics.get("bundled_buys")
    liq_locked = metrics.get("liquidity_locked")
    chg_1h = metrics.get("price_change_1h_pct")
    still_holding = bool(activity.get("still_holding", False))

    checks = {
        "dev_under_5pct": (dev_pct is not None and dev_pct < 5.0),
        "top10_under_35pct": (top10_pct is not None and top10_pct < 35.0),
        "no_bundled_buys": (bundled_buys is False),
        "liquidity_locked": (liq_locked is True),
        "change_1h_le_100pct": (chg_1h is not None and chg_1h <= 100.0),
        "smart_wallet_holding": still_holding,
    }

    passed_count = sum(1 for ok in checks.values() if ok)
    all_passed = bool(activity.get("has_new_buy")) and all(checks.values())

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
    if smart_wallet_exited:
        return {"action": "EXIT_NOW", "reason": "خروج المحفظة الذكية من المركز"}

    if entry_price is not None and current_price is not None and current_price < entry_price:
        return {"action": "EXIT_NOW", "reason": "هبوط السعر أسفل سعر الدخول"}

    if volume_spike:
        return {"action": "TRAILING_STOP", "reason": "تفعيل وقف متحرك بسبب ارتفاع الحجم (Volume Spike)"}

    return {"action": "HOLD", "reason": "الاستمرار ضمن القواعد الحالية"}


def run_copy_engine_cycle(wallets_file: str = "smart_wallets.json") -> Dict[str, Any]:
    """تشغيل دورة محرك النسخ وتجهيز ملخص واضح لحالة المحافظ وسولانا والشروط الستة."""
    stopped = is_trading_stopped()
    collected = collect_smart_money_snapshots(wallets_file)
    snapshots: List[Dict[str, Any]] = collected.get("snapshots", [])

    approved_copies: List[Dict[str, Any]] = []
    evaluated_items: List[Dict[str, Any]] = []

    for item in snapshots:
        eval_res = evaluate_six_conditions(item)
        evaluated_items.append({
            "wallet": item.get("wallet"),
            "chain": item.get("chain"),
            "token": item.get("token"),
            "passed_count": eval_res["passed_count"],
            "passed": eval_res["passed"],
            "note": item.get("note", ""),
        })
        if not stopped and eval_res["passed"]:
            approved_copies.append({
                "wallet": item.get("wallet"),
                "chain": item.get("chain"),
                "token": item.get("token"),
                "status": "APPROVED_TO_COPY",
            })

    summary_lines = [
        "🐋 حالة تتبع المحافظ والأموال الذكية (سولانا + الشروط الـ6):",
        f"• مفتاح الطوارئ (STOP_ALL_TRADING): {'مفعّل (إيقاف شامل)' if stopped else 'غير مفعّل (نشط)'}",
        f"• إجمالي المحافظ المراقبة: {collected.get('total_wallets', 0)} | محافظ سولانا: {collected.get('solana_wallets_count', 0)}",
        "• الشروط الـ6 المفعّلة: مطور < 5% | كبار 10 < 35% | بلا شراء مجمّع | سيولة مقفلة | تغير 1س <= 100% | استمرار احتفاظ المحفظة",
        "• قواعد الخروج المفعّلة: خروج فوري أسفل الدخول | وقف متحرك عند قفزة الحجم | خروج عند خروج المحفظة الذكية",
    ]

    if collected.get("total_wallets", 0) == 0:
        summary_lines.append("• الحالة الحالية: لا توجد محافظ سولانا مضافة في smart_wallets.json بعد (جاهز ومفعّل بانتظار إضافة محفظة أو مصدر بيانات لحظي).")
    else:
        summary_lines.append(f"• صفقات النسخ المعتمدة في هذه الدورة: {len(approved_copies)}")

    return {
        "stopped": stopped,
        "total_wallets": collected.get("total_wallets", 0),
        "solana_wallets_count": collected.get("solana_wallets_count", 0),
        "approved_copies": approved_copies,
        "evaluated_items": evaluated_items,
        "summary_text": "\n".join(summary_lines),
    }
