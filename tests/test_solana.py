"""Tests for Solana Base58 validation and address extraction."""

from shillscore.solana import (
    b58decode,
    extract_solana_addresses,
    is_valid_solana_address,
)

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
WSOL_MINT = "So11111111111111111111111111111111111111112"


def test_b58decode_roundtrip_length():
    assert len(b58decode(USDC_MINT)) == 32
    assert len(b58decode(BONK_MINT)) == 32
    assert len(b58decode(WSOL_MINT)) == 32
    assert b58decode("1" * 32) == b"\x00" * 32


def test_valid_solana_addresses():
    assert is_valid_solana_address(USDC_MINT)
    assert is_valid_solana_address(BONK_MINT)
    assert is_valid_solana_address(WSOL_MINT)


def test_invalid_solana_addresses():
    assert not is_valid_solana_address("")
    assert not is_valid_solana_address("short")
    # Invalid Base58 characters (0, O, I, l)
    assert not is_valid_solana_address("0" + USDC_MINT[1:])
    assert not is_valid_solana_address("O" + USDC_MINT[1:])
    assert not is_valid_solana_address("I" + USDC_MINT[1:])
    assert not is_valid_solana_address("l" + USDC_MINT[1:])
    # EVM address
    assert not is_valid_solana_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")
    # 35 lowercase 'a's does not decode to 32 bytes
    assert not is_valid_solana_address("a" * 35)
    # 88-char transaction signature is too long
    assert not is_valid_solana_address("2" * 88)


def test_extract_solana_addresses_plain_and_urls():
    text = (
        f"Check out {USDC_MINT} and https://solscan.io/token/{BONK_MINT}?cluster=mainnet "
        f"plus duplicate {USDC_MINT}!"
    )
    assert extract_solana_addresses(text) == [USDC_MINT, BONK_MINT]


def test_extract_ignores_system_and_program_ids_by_default():
    text = (
        "Program TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA "
        f"minted {BONK_MINT} via 11111111111111111111111111111111"
    )
    assert extract_solana_addresses(text) == [BONK_MINT]
    assert len(extract_solana_addresses(text, include_programs=True)) == 3


def test_extract_ignores_slugs_and_tx_hashes():
    tx_sig = "5VERv8NMvzbJMEkV8xnrLkEaWRtSz9CosKDYjCJjBRnbJLgp8uirBgmQpjKhoR4tjF3ZpRzrFmBV6UjKdiSZkQUW"
    text = f"https://example.com/some-very-long-hyphenated-slug-that-looks-weird tx/{tx_sig}"
    assert extract_solana_addresses(text) == []
