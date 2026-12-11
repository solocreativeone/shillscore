"""Solana Base58 address validation and extraction utilities."""

from __future__ import annotations

import re

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {ch: idx for idx, ch in enumerate(BASE58_ALPHABET)}

# Match standalone Base58 candidates (32 to 44 chars) not embedded in longer words/slugs.
# Slashes, query chars (?, =, &), parentheses, and whitespace act as valid delimiters so
# token addresses inside URLs like https://solscan.io/token/<ADDR> or pump.fun/<ADDR> match.
_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9_-])([1-9A-HJ-NP-Za-km-z]{32,44})(?![A-Za-z0-9_-])"
)

# Common Solana system / program IDs that are not SPL token mints.
IGNORED_PROGRAM_ADDRESSES = frozenset(
    {
        "11111111111111111111111111111111",  # System Program
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",  # SPL Token Program
        "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",  # Token-2022 Program
        "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",  # Associated Token Program
        "ComputeBudget111111111111111111111111111111",  # Compute Budget Program
        "SysvarRent111111111111111111111111111111111",  # Sysvar Rent
        "SysvarC1ock11111111111111111111111111111111",  # Sysvar Clock
        "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",  # Raydium Liquidity Pool V4
        "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",  # Jupiter Aggregator v6
    }
)


def b58decode(value: str) -> bytes:
    """Decode a Base58 string into raw bytes, raising ValueError on invalid input."""
    if not value:
        raise ValueError("Empty Base58 string")

    num = 0
    for ch in value:
        digit = _B58_INDEX.get(ch)
        if digit is None:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + digit

    byte_length = (num.bit_length() + 7) // 8
    decoded = num.to_bytes(byte_length, "big") if num > 0 else b""
    leading_zeros = len(value) - len(value.lstrip("1"))
    return (b"\x00" * leading_zeros) + decoded


def is_valid_solana_address(address: str) -> bool:
    """Return True if address is a valid Base58-encoded 32-byte Solana public key."""
    if not isinstance(address, str):
        return False
    stripped = address.strip()
    if not (32 <= len(stripped) <= 44):
        return False
    try:
        raw = b58decode(stripped)
    except ValueError:
        return False
    return len(raw) == 32


def extract_solana_addresses(text: str, *, include_programs: bool = False) -> list[str]:
    """Extract unique, valid Solana addresses from text in order of appearance."""
    if not text:
        return []

    seen: set[str] = set()
    results: list[str] = []

    for match in _CANDIDATE_RE.finditer(text):
        candidate = match.group(1)
        if candidate in seen:
            continue
        if not include_programs and candidate in IGNORED_PROGRAM_ADDRESSES:
            continue
        if is_valid_solana_address(candidate):
            seen.add(candidate)
            results.append(candidate)

    return results
