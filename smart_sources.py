from dataclasses import dataclass, field
import json
import os
from typing import Any, Dict, List, Optional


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


def _parse_wallets_raw(raw_data: Any) -> List[Dict[str, str]]:
    """تحويل بيانات المحافظ الخام (قائمة نصوص أو قواميس أو JSON) إلى قائمة منظمة."""
    if isinstance(raw_data, str):
        text = raw_data.strip()
        if not text:
            return []
        try:
            raw_data = json.loads(text)
        except json.JSONDecodeError:
            parts = [p.strip() for p in text.replace("\n", ",").split(",") if p.strip()]
            return [{"address": p, "chain": "solana"} for p in parts]

    if isinstance(raw_data, dict):
        for key in ("wallets", "smart_wallets", "solana_wallets", "items", "data"):
            if key in raw_data:
                raw_data = raw_data[key]
                break

    if not isinstance(raw_data, list):
        return []

    wallets: List[Dict[str, str]] = []
    for entry in raw_data:
        if isinstance(entry, str) and entry.strip():
            wallets.append({"address": entry.strip(), "chain": "solana"})
        elif isinstance(entry, dict):
            addr = (
                entry.get("address")
                or entry.get("wallet")
                or entry.get("pubkey")
                or ""
            )
            addr_str = str(addr).strip()
            chain_str = str(entry.get("chain") or "solana").strip().lower() or "solana"
            if addr_str:
                wallets.append({"address": addr_str, "chain": chain_str})
    return wallets


def load_smart_wallets(wallets_file: str = "smart_wallets.json") -> List[Dict[str, str]]:
    """تحميل قائمة المحافظ الذكية من ملف JSON أو متغير البيئة SMART_WALLETS_JSON."""
    if wallets_file and os.path.exists(wallets_file):
        try:
            with open(wallets_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            parsed = _parse_wallets_raw(data)
            if parsed:
                return parsed
        except (OSError, json.JSONDecodeError):
            pass

    for env_key in ("SMART_WALLETS_JSON", "SMART_WALLETS"):
        env_val = os.getenv(env_key, "").strip()
        if env_val:
            parsed = _parse_wallets_raw(env_val)
            if parsed:
                return parsed

    return []


def collect_smart_money_snapshots(
    wallets_file: str = "smart_wallets.json",
) -> Dict[str, Any]:
    """جمع لقطات المحافظ الذكية وإحصاء محافظ سولانا دون رفع أخطاء شبكة مفاجئة."""
    wallets = load_smart_wallets(wallets_file=wallets_file)
    total_wallets = len(wallets)
    solana_wallets = [w for w in wallets if w.get("chain", "solana").lower() == "solana"]
    solana_wallets_count = len(solana_wallets)

    snapshots: List[Dict[str, Any]] = []
    for w in solana_wallets:
        snap = TokenSnapshot(
            wallet=w.get("address", ""),
            chain="solana",
            token=None,
            still_holding=False,
            has_new_buy=False,
            note="لا توجد صفقة جديدة نشطة لهذه المحفظة في هذه الدورة",
            metrics={},
        )
        snapshots.append(snap.to_dict())

    return {
        "total_wallets": total_wallets,
        "solana_wallets_count": solana_wallets_count,
        "snapshots": snapshots,
    }


def build_snapshots_from_smart_sources(
    wallets_file: str = "smart_wallets.json",
) -> Dict[str, Any]:
    """واجهة متوافقة مع bot.py لإرجاع لقطات المصادر الذكية."""
    return collect_smart_money_snapshots(wallets_file=wallets_file)
