import base64
import struct

import httpx

from radar.solana_mint import (
    TOKEN_PROGRAMS,
    b58encode,
    merge_authority,
    parse_mint_account,
    parse_rpc_account,
    read_mint_authorities,
)

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


def _mint(*, mint_auth: bytes | None, freeze_auth: bytes | None, decimals=6, extra=0) -> bytes:
    raw = bytearray(82 + extra)
    struct.pack_into("<I", raw, 0, 1 if mint_auth else 0)
    if mint_auth:
        raw[4:36] = mint_auth
    raw[44] = decimals
    raw[45] = 1
    struct.pack_into("<I", raw, 46, 1 if freeze_auth else 0)
    if freeze_auth:
        raw[50:82] = freeze_auth
    return bytes(raw)


def test_base58_preserves_leading_zeroes():
    assert b58encode(b"\x00" * 32) == "1" * 32
    assert b58encode(b"\x00") == "1"


def test_parse_mint_header_for_token_and_token_2022():
    mint_key = bytes(range(32))
    freeze_key = bytes(range(32, 64))
    classic = parse_mint_account(_mint(mint_auth=mint_key, freeze_auth=None), TOKEN_PROGRAM)
    assert classic is not None
    assert classic.program == "spl-token"
    assert classic.mint_authority_enabled is True
    assert classic.freeze_authority_enabled is False
    assert classic.mint_authority == b58encode(mint_key)
    extended = parse_mint_account(
        _mint(mint_auth=None, freeze_auth=freeze_key, extra=200),
        TOKEN_2022,
    )
    assert extended is not None
    assert extended.program == "token-2022"
    assert extended.mint_authority_enabled is False
    assert extended.freeze_authority_enabled is True
    assert parse_mint_account(_mint(mint_auth=None, freeze_auth=None)[:40], TOKEN_PROGRAM) is None
    assert parse_mint_account(_mint(mint_auth=None, freeze_auth=None), "11111111111111111111111111111111") is None
    assert set(TOKEN_PROGRAMS) == {TOKEN_PROGRAM, TOKEN_2022}


def test_rpc_payload_and_merge():
    raw = _mint(mint_auth=None, freeze_auth=None, decimals=6)
    payload = {
        "result": {
            "value": {
                "owner": TOKEN_PROGRAM,
                "data": [base64.b64encode(raw).decode(), "base64"],
            }
        }
    }
    parsed = parse_rpc_account(payload)
    assert parsed is not None
    assert parsed.decimals == 6
    assert parsed.mint_authority_enabled is False
    assert parse_rpc_account({"result": {"value": None}}) is None

    assert merge_authority("no", False) == ("no", "geckoterminal+solana_rpc")
    assert merge_authority("no", True) == ("yes", "disagreement")
    assert merge_authority("yes", False) == ("yes", "disagreement")
    assert merge_authority(None, False) == ("no", "solana_rpc")
    assert merge_authority("no", None) == ("no", "geckoterminal")
    assert merge_authority(None, None) == ("unknown", "unknown")


def test_read_mint_posts_get_account_info_without_a_key():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        raw = _mint(mint_auth=None, freeze_auth=bytes(range(32)))
        return httpx.Response(
            200,
            json={
                "result": {
                    "value": {"owner": TOKEN_2022, "data": [base64.b64encode(raw).decode(), "base64"]}
                }
            },
        )

    result = read_mint_authorities(
        "https://rpc.example.test",
        "Mint111",
        transport=httpx.MockTransport(handler),
    )
    assert result is not None
    assert result.freeze_authority_enabled is True
    body = seen[0].read().decode()
    assert "getAccountInfo" in body
    assert "Mint111" in body
    assert "api-key" not in body.lower()
    assert "secret" not in str(seen[0].url)
