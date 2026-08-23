import hashlib
import json
from collections.abc import Iterable


LIVE_ENUMERATION_EVIDENCE = "LIVE_ENUMERATION"
APPROVED_EXECUTION_SOURCES = frozenset({"ALPACA", "KRAKEN"})


def normalize_symbols(raw_symbols: Iterable[object]) -> list[str]:
    if isinstance(raw_symbols, (str, bytes)):
        raw_symbols = [raw_symbols]
    symbols: list[str] = []
    seen: set[str] = set()
    for raw in raw_symbols:
        symbol = str(raw or "").upper().strip()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        symbols.append(symbol)
    return symbols


def symbol_set_sha256(symbols: Iterable[object]) -> str:
    payload = json.dumps(sorted(normalize_symbols(symbols)), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def partition_provider_enumerated_rows(
    rows: Iterable[dict],
    *,
    approved_sources: Iterable[str] = APPROVED_EXECUTION_SOURCES,
) -> tuple[list[dict], list[dict]]:
    approved_source_set = {str(value).upper().strip() for value in approved_sources}
    executable: list[dict] = []
    held: list[dict] = []

    for raw_row in rows:
        row = dict(raw_row)
        sources = {
            str(value).upper().strip()
            for value in (row.get("sources") or [row.get("source")])
            if value
        }
        evidence = {
            str(value).upper().strip()
            for value in (row.get("evidence_set") or [row.get("evidence")])
            if value
        }
        source_ok = bool(sources & approved_source_set)
        evidence_ok = LIVE_ENUMERATION_EVIDENCE in evidence
        row["execution_eligible"] = bool(source_ok and evidence_ok)
        row["execution_gate"] = (
            "PROVIDER_LIVE_ENUMERATION_VERIFIED"
            if row["execution_eligible"]
            else "RESEARCH_ONLY_MISSING_PROVIDER_LIVE_ENUMERATION"
        )
        (executable if row["execution_eligible"] else held).append(row)

    return executable, held


def alpaca_tradable_equity_symbols(
    assets: object,
    *,
    require_fractionable: bool = True,
) -> list[str]:
    if not isinstance(assets, list):
        return []

    symbols: list[str] = []
    for row in assets:
        if not isinstance(row, dict) or not bool(row.get("tradable", False)):
            continue
        if require_fractionable and not bool(row.get("fractionable", False)):
            continue
        asset_class = str(row.get("class", row.get("asset_class", "us_equity"))).lower().strip()
        if asset_class not in {"us_equity", "equity"}:
            continue
        symbols.append(row.get("symbol", ""))
    return normalize_symbols(symbols)


def reconcile_requested_symbols(
    requested: Iterable[object],
    provider_symbols: Iterable[object],
    *,
    scan_limit: int,
) -> dict:
    requested_symbols = normalize_symbols(requested)
    approved_symbols = normalize_symbols(provider_symbols)
    approved_set = set(approved_symbols)

    if requested_symbols:
        accepted_all = [symbol for symbol in requested_symbols if symbol in approved_set]
        rejected = [symbol for symbol in requested_symbols if symbol not in approved_set]
        source = "requested_intersect_alpaca_active_assets"
    else:
        accepted_all = approved_symbols
        rejected = []
        source = "alpaca_active_assets"

    accepted = accepted_all[: max(1, int(scan_limit))]
    return {
        "symbols": accepted,
        "source": source,
        "gate_pass": bool(approved_symbols) and bool(accepted),
        "requested_count": len(requested_symbols),
        "accepted_count_before_limit": len(accepted_all),
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "rejected_symbols_sha256": symbol_set_sha256(rejected),
        "provider_symbol_count": len(approved_symbols),
        "provider_symbols_sha256": symbol_set_sha256(approved_symbols),
    }


def reconcile_execution_intent_symbols(
    requested: Iterable[object],
    intent_symbols: Iterable[object],
    provider_symbols: Iterable[object],
    *,
    scan_limit: int,
) -> dict:
    requested_symbols = normalize_symbols(requested)
    approved_intent_symbols = normalize_symbols(intent_symbols)
    provider_approved_symbols = normalize_symbols(provider_symbols)
    intent_set = set(approved_intent_symbols)
    provider_set = set(provider_approved_symbols)

    intent_candidates = requested_symbols or approved_intent_symbols
    intent_accepted = [symbol for symbol in intent_candidates if symbol in intent_set]
    intent_rejected = [symbol for symbol in intent_candidates if symbol not in intent_set]
    provider_rejected = [symbol for symbol in intent_accepted if symbol not in provider_set]
    accepted_all = [symbol for symbol in intent_accepted if symbol in provider_set]
    accepted = accepted_all[: max(1, int(scan_limit))]
    rejected = normalize_symbols([*intent_rejected, *provider_rejected])

    return {
        "symbols": accepted,
        "source": "execution_intent_intersect_alpaca_active_assets",
        "gate_pass": bool(approved_intent_symbols)
        and bool(provider_approved_symbols)
        and bool(accepted),
        "requested_count": len(requested_symbols),
        "accepted_count_before_limit": len(accepted_all),
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "rejected_symbols_sha256": symbol_set_sha256(rejected),
        "intent_approved_count": len(approved_intent_symbols),
        "intent_approved_symbols_sha256": symbol_set_sha256(approved_intent_symbols),
        "intent_rejected_count": len(intent_rejected),
        "intent_rejected_symbols_sha256": symbol_set_sha256(intent_rejected),
        "provider_rejected_count": len(provider_rejected),
        "provider_rejected_symbols_sha256": symbol_set_sha256(provider_rejected),
        "provider_symbol_count": len(provider_approved_symbols),
        "provider_symbols_sha256": symbol_set_sha256(provider_approved_symbols),
    }
