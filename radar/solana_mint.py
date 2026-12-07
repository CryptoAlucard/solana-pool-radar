"""Read SPL Token and Token-2022 mint headers over JSON-RPC.

The base mint layout is 82 bytes and is the same at the start of a Token-2022
account: a 4-byte COption plus 32-byte mint authority, supply and decimals,
then a 4-byte COption plus 32-byte freeze authority. No transaction is built
or sent.
"""

from __future__ import annotations

import base64
import struct
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from radar.values import normalize_authority

TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA": "spl-token",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb": "token-2022",
}
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


@dataclass(frozen=True)
class MintRead:
    mint_authority_enabled: bool
    freeze_authority_enabled: bool
    decimals: int
    program: str
    mint_authority: str | None = None
    freeze_authority: str | None = None


def b58encode(raw: bytes) -> str:
    number = int.from_bytes(raw, "big")
    chars: list[str] = []
    while number:
        number, rem = divmod(number, 58)
        chars.append(_ALPHABET[rem])
    pad = 0
    for byte in raw:
        if byte == 0:
            pad += 1
        else:
            break
    encoded = "".join(reversed(chars)) if chars else ""
    return "1" * pad + encoded


def parse_mint_account(data: bytes, owner: str) -> MintRead | None:
    program = TOKEN_PROGRAMS.get(owner)
    if program is None or len(data) < 82:
        return None
    mint_opt = struct.unpack_from("<I", data, 0)[0]
    freeze_opt = struct.unpack_from("<I", data, 46)[0]
    if mint_opt not in (0, 1) or freeze_opt not in (0, 1):
        return None
    return MintRead(
        mint_authority_enabled=mint_opt == 1,
        freeze_authority_enabled=freeze_opt == 1,
        decimals=data[44],
        program=program,
        mint_authority=b58encode(data[4:36]) if mint_opt == 1 else None,
        freeze_authority=b58encode(data[50:82]) if freeze_opt == 1 else None,
    )


def parse_rpc_account(payload: dict | None) -> MintRead | None:
    value = ((payload or {}).get("result") or {}).get("value")
    if not value:
        return None
    data = value.get("data")
    if not isinstance(data, list) or not data:
        return None
    try:
        raw = base64.b64decode(data[0])
    except (TypeError, ValueError):
        return None
    return parse_mint_account(raw, value.get("owner") or "")


def merge_authority(gt_value, rpc_enabled: bool | None) -> tuple[str, str]:
    """Combine GeckoTerminal's yes/no with a mint-account read.

    A disagreement is scored as enabled. That is the conservative reading
    of the two sources, and the dashboard says they disagreed.
    """
    gt = "unknown" if gt_value is None else normalize_authority(gt_value)
    if rpc_enabled is None:
        source = "geckoterminal" if gt != "unknown" else "unknown"
        return gt, source
    rpc_state = "yes" if rpc_enabled else "no"
    if gt == "unknown":
        return rpc_state, "solana_rpc"
    if gt == rpc_state:
        return gt, "geckoterminal+solana_rpc"
    return "yes", "disagreement"


def read_mint_authorities(
    rpc_url: str,
    address: str,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 10.0,
) -> MintRead | None:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getAccountInfo",
        "params": [address, {"encoding": "base64", "commitment": "confirmed"}],
    }
    try:
        with httpx.Client(transport=transport, timeout=timeout, follow_redirects=False) as client:
            response = client.post(rpc_url, json=payload)
        if response.status_code >= 300:
            return None
        return parse_rpc_account(response.json())
    except (httpx.HTTPError, ValueError):
        return None


def rpc_host(url: str | None) -> str | None:
    if not url:
        return None
    return urlparse(url).hostname
