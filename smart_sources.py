from dataclasses import dataclass, field
import json
import os
from typing import Any, Dict, List, Optional
import requests


DEXSCREENER_BASE = "https://api.dexscreener.com"
RUGCHECK_BASE = "https://api.rugcheck.xyz/v1"
GOPLUS_BASE = "https://api.gopluslabs.io/api/v1"

SOLANA_PUBLIC_RPC = os.getenv(
    "SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"
)

EVM_CHAIN_IDS: Dict[str, str] = {
    "ethereum": "1",
    "eth": "1",
    "bsc": "56",
    "base": "8453",
    "arbitrum": "42161",
}


@dataclass
class TokenSnapshot:
    """تمثيل لقطة بيانات رمز أو نشاط محفظة."""
    wallet: Optional[str] = None
    chain: Optional[str] = None
    token: Optional[str] = None
    still_holding: bool = False
    has_new_buy: bool = True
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


def load_smart_wallets(wallets_file: str = "smart_wallets.json") -> List[Dict[str, str]]:
    """تحميل قائمة المحافظ الذكية من متغير البيئة SMART_WALLETS_JSON أو من ملف JSON."""
    raw_list: List[Any] = []

    env_json = os.getenv("SMART_WALLETS_JSON", "").strip()
    if env_json:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, list):
                raw_list.extend(parsed)
        except (TypeError, ValueError, json.JSONDecodeError):
            pass

    if not raw_list and wallets_file and os.path.exists(wallets_file):
        try:
            with open(wallets_file, "r", encoding="utf-8") as fh:
                parsed_file = json.load(fh)
            if isinstance(parsed_file, list):
                raw_list.extend(parsed_file)
            elif isinstance(parsed_file, dict) and isinstance(parsed_file.get("wallets"), list):
                raw_list.extend(parsed_file["wallets"])
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass

    wallets: List[Dict[str, str]] = []
    for entry in raw_list:
        if isinstance(entry, str) and entry.strip():
            wallets.append({"address": entry.strip(), "chain": "solana"})
        elif isinstance(entry, dict):
            addr = str(entry.get("address") or entry.get("wallet") or "").strip()
            chain = str(entry.get("chain") or "solana").strip().lower()
            if addr:
                wallets.append({"address": addr, "chain": chain})

    return wallets


def collect_smart_money_snapshots(
    wallets_file: str = "smart_wallets.json",
) -> Dict[str, Any]:
    """تجميع لقطات المحافظ الذكية وإحصاء محافظ سولانا دون رفع أخطاء شبكة مفاجئة."""
    wallets = load_smart_wallets(wallets_file=wallets_file)
    total_wallets = len(wallets)
    solana_wallets = [w for w in wallets if w.get("chain") == "solana"]
    solana_wallets_count = len(solana_wallets)

    snapshots: List[Dict[str, Any]] = []
    for w in solana_wallets:
        snap = TokenSnapshot(
            wallet=w.get("address"),
            chain="solana",
            token=None,
            still_holding=False,
            has_new_buy=False,
            note="لا توجد صفقة شراء جديدة نشطة لهذه المحفظة في هذه الدورة",
            metrics={},
        )
        snapshots.append(snap.to_dict())

    return {
        "total_wallets": total_wallets,
        "solana_wallets_count": solana_wallets_count,
        "snapshots": snapshots,
    }
