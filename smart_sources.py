import json
import os
from typing import Any, Dict, List, Optional
import requests

from copy_engine import TokenSnapshot

DEXSCREENER_BASE = "https://api.dexscreener.com"
RUGCHECK_BASE = "https://api.rugcheck.xyz/v1"
GOPLUS_BASE = "https://api.gopluslabs.io/api/v1"

SOLANA_PUBLIC_RPC = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
EVM_CHAIN_IDS = {
    "ethereum": "1",
    "eth": "1",
    "bsc": "56",
    "base": "8453",
    "arbitrum": "42161",
}


def load_smart_wallets() -> List[Dict[str, str]]:
    raw_list: List[Any] = []
    env_json = os.getenv("SMART_WALLETS_JSON", "").strip()
    if env_json:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, list):
                raw_list = parsed
        except json.JSONDecodeError:
            pass

    if not raw_list:
        wallets_file = os.getenv("SMART_WALLETS_FILE", "smart_wallets.json")
        if os.path.exists(wallets_file):
            with open(wallets_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    raw_list = data
                elif isinstance(data, dict) and isinstance(data.get("wallets"), list):
                    raw_list = data["wallets"]

    normalized: List[Dict[str, str]] = []
    for entry in raw_list:
        if isinstance(entry, str) and entry.strip():
            normalized.append({"wallet": entry.strip(), "chain": "solana", "token": ""})
        elif isinstance(entry, dict) and str(entry.get("wallet") or "").strip():
            normalized.append(
                {
                    "wallet": str(entry["wallet"]).strip(),
                    "chain": str(entry.get("chain") or "solana").strip().lower(),
                    "token": str(entry.get("token") or "").strip(),
                }
            )
    return normalized


def fetch_dexscreener_pair(chain_id: str, token_address: str, timeout: int = 12) -> Dict[str, Any]:
    url = f"{DEXSCREENER_BASE}/token-pairs/v1/{chain_id}/{token_address}"
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data:
        data.sort(
            key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0.0),
            reverse=True,
        )
        return data[0]
    return {}


def fetch_trending_candidate_tokens(chain_filter: str = "solana", limit: int = 8) -> List[Dict[str, str]]:
    candidates: List[Dict[str, str]] = []
    try:
        resp = requests.get(f"{DEXSCREENER_BASE}/token-boosts/latest/v1", timeout=12)
        resp.raise_for_status()
        items = resp.json()
        if isinstance(items, list):
            seen = set()
            for it in items:
                c_id = str(it.get("chainId") or "").lower()
                addr = str(it.get("tokenAddress") or "").strip()
                if c_id == chain_filter and addr and addr not in seen:
                    seen.add(addr)
                    candidates.append({"chain": c_id, "token": addr})
                    if len(candidates) >= limit:
                        break
    except Exception:
        pass
    return candidates


def inspect_solana_security_rugcheck(token_mint: str, timeout: int = 12) -> Dict[str, Any]:
    result = {
        "dev_wallet_pct": 100.0,
        "top10_holders_pct": 100.0,
        "bundled_buys_detected": True,
        "liquidity_locked": False,
    }
    try:
        resp = requests.get(f"{RUGCHECK_BASE}/tokens/{token_mint}/report", timeout=timeout)
        resp.raise_for_status()
        report = resp.json()

        creator = str(report.get("creator") or "")
        top_holders = report.get("topHolders") or []
        top10_pct = 0.0
        dev_pct = 0.0
        for h in top_holders[:10]:
            pct = float(h.get("pct") or 0.0)
            top10_pct += pct
            if creator and str(h.get("owner") or h.get("address") or "") == creator:
                dev_pct = pct

        markets = report.get("markets") or []
        lp_locked = False
        for m in markets:
            lp = m.get("lp") or {}
            if float(lp.get("lpLockedPct") or 0.0) >= 80.0 or bool(lp.get("lpLocked")):
                lp_locked = True
                break

        insider_networks = report.get("insiderNetworks") or []
        risks = report.get("risks") or []
        risk_names = " ".join(str(r.get("name") or "").lower() for r in risks)
        bundled = bool(insider_networks) or ("bundle" in risk_names) or ("sniper" in risk_names)

        result["dev_wallet_pct"] = dev_pct
        result["top10_holders_pct"] = top10_pct
        result["bundled_buys_detected"] = bundled
        result["liquidity_locked"] = lp_locked
    except Exception:
        pass
    return result


def inspect_evm_security_goplus(chain_id: str, token_address: str, timeout: int = 12) -> Dict[str, Any]:
    result = {
        "dev_wallet_pct": 100.0,
        "top10_holders_pct": 100.0,
        "bundled_buys_detected": True,
        "liquidity_locked": False,
    }
    numeric_chain = EVM_CHAIN_IDS.get(chain_id.lower())
    if not numeric_chain:
        return result

    try:
        url = f"{GOPLUS_BASE}/token_security/{numeric_chain}?contract_addresses={token_address}"
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json().get("result") or {}
        info = payload.get(token_address.lower()) or next(iter(payload.values()), {})
        if not info:
            return result

        dev_pct = float(info.get("creator_percent") or 1.0) * 100.0
        holders = info.get("holders") or []
        top10_pct = sum(float(h.get("percent") or 0.0) * 100.0 for h in holders[:10])

        lp_holders = info.get("lp_holders") or []
        lp_locked = any(
            int(lp.get("is_locked") or 0) == 1 and float(lp.get("percent") or 0.0) >= 0.80
            for lp in lp_holders
        )

        bundled = str(info.get("is_honeypot") or "0") == "1"

        result["dev_wallet_pct"] = dev_pct
        result["top10_holders_pct"] = top10_pct
        result["bundled_buys_detected"] = bundled
        result["liquidity_locked"] = lp_locked
    except Exception:
        pass
    return result


def check_solana_wallet_holds_token(wallet_address: str, token_mint: str, timeout: int = 10) -> bool:
    if not wallet_address or not token_mint:
        return False
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getTokenAccountsByOwner",
        "params": [
            wallet_address,
            {"mint": token_mint},
            {"encoding": "jsonParsed"},
        ],
    }
    try:
        resp = requests.post(SOLANA_PUBLIC_RPC, json=payload, timeout=timeout)
        resp.raise_for_status()
        accounts = ((resp.json().get("result") or {}).get("value")) or []
        for acc in accounts:
            token_amount = (
                (((acc.get("account") or {}).get("data") or {}).get("parsed") or {})
                .get("info", {})
                .get("tokenAmount", {})
            )
            if float(token_amount.get("uiAmount") or 0.0) > 0.0:
                return True
    except Exception:
        return False
    return False


def build_snapshots_from_smart_sources() -> List[TokenSnapshot]:
    wallets = load_smart_wallets()
    if not wallets:
        return []

    snapshots: List[TokenSnapshot] = []
    auto_solana_candidates: Optional[List[Dict[str, str]]] = None

    for w_item in wallets:
        wallet_addr = w_item["wallet"]
        chain_id = w_item["chain"]
        token_addr = w_item["token"]

        targets: List[Dict[str, str]] = []
        if token_addr:
            targets.append({"chain": chain_id, "token": token_addr})
        elif chain_id == "solana":
            if auto_solana_candidates is None:
                auto_solana_candidates = fetch_trending_candidate_tokens("solana", limit=6)
            targets.extend(auto_solana_candidates)

        for target in targets:
            t_chain = target["chain"]
            t_addr = target["token"]

            pair = fetch_dexscreener_pair(t_chain, t_addr)
            if not pair:
                continue

            base_token = pair.get("baseToken") or {}
            symbol = str(base_token.get("symbol") or t_addr[:6])
            current_price = float(pair.get("priceUsd") or 0.0)
            if current_price <= 0:
                continue

            change_1h_pct = float((pair.get("priceChange") or {}).get("h1") or 0.0)
            price_1h_ago = (
                current_price / (1.0 + (change_1h_pct / 100.0))
                if (100.0 + change_1h_pct) > 0
                else current_price
            )

            vol_h1 = float((pair.get("volume") or {}).get("h1") or 0.0)
            vol_h24 = float((pair.get("volume") or {}).get("h24") or 0.0)
            avg_h1 = (vol_h24 / 24.0) if vol_h24 > 0 else 0.0
            volume_ratio = (vol_h1 / avg_h1) if (avg_h1 > 0 and vol_h1 > 0) else 1.0

            if t_chain == "solana":
                sec = inspect_solana_security_rugcheck(t_addr)
                still_holding = check_solana_wallet_holds_token(wallet_addr, t_addr)
            else:
                sec = inspect_evm_security_goplus(t_chain, t_addr)
                still_holding = False

            snapshots.append(
                TokenSnapshot(
                    symbol=symbol,
                    smart_wallet=wallet_addr,
                    entry_price=current_price,
                    current_price=current_price,
                    price_1h_ago=price_1h_ago,
                    dev_wallet_pct=sec["dev_wallet_pct"],
                    top10_holders_pct=sec["top10_holders_pct"],
                    bundled_buys_detected=sec["bundled_buys_detected"],
                    liquidity_locked=sec["liquidity_locked"],
                    smart_wallet_still_holding=still_holding,
                    volume_ratio_vs_avg=volume_ratio,
                )
            )

    return snapshots
