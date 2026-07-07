import os
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

load_dotenv()

# ── RPC ──────────────────────────────────────────────────────────────────────
ETH_RPC_HTTP: str = os.environ["ETH_RPC_HTTP"]
ETH_RPC_WS: str   = os.environ["ETH_RPC_WS"]

# ── Wallet ────────────────────────────────────────────────────────────────────
PRIVATE_KEY: str          = os.environ["PRIVATE_KEY"]
FLASHBOTS_SIGNING_KEY: str = os.environ["FLASHBOTS_SIGNING_KEY"]

# ── Native API ────────────────────────────────────────────────────────────────
NATIVE_API_KEY: str      = os.environ["NATIVE_API_KEY"]
NATIVE_API_BASE: str     = os.environ.get(
    "NATIVE_API_BASE_URL", "https://v2.api.native.org/swap-api-v2/v1"
)
# TODO: fill in after confirming with Native team
NATIVE_ROUTER_ADDRESS: str = os.environ.get("NATIVE_ROUTER_ADDRESS", "")

# ── Token addresses (mainnet) ─────────────────────────────────────────────────
WETH_ADDRESS: str = Web3.to_checksum_address("0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2")
USDT_ADDRESS: str = Web3.to_checksum_address("0xdAC17F958D2ee523a2206206994597C13D831ec7")
USDC_ADDRESS: str = Web3.to_checksum_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")

WETH_DECIMALS: int = 18
USDT_DECIMALS: int = 6
USDC_DECIMALS: int = 6

# ── Curve (mainnet) ───────────────────────────────────────────────────────────
# First Curve experiment uses the classic 3pool directly, not RouterNG. This
# keeps shadow pricing and the future first executor path narrow and auditable.
CURVE_3POOL_ADDRESS: str = Web3.to_checksum_address("0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7")
CURVE_ROUTER_NG_ADDRESS: str = Web3.to_checksum_address("0x45312ea0eFf7E09C83CBE249fa1d7598c4C8cd4e")
CURVE_3POOL_COINS: dict[str, int] = {
    "DAI": 0,
    "USDC": 1,
    "USDT": 2,
}

# ── Uniswap V3 (mainnet) ──────────────────────────────────────────────────────
# WETH/USDT pools ordered by fee tier
UNISWAP_WETH_USDT_POOLS: list[dict] = [
    {
        "address":      Web3.to_checksum_address("0xc7bBeC68d12a0d1830360F8Ec58fA599bA1b0e9b"),
        "fee":          100,
        "tick_spacing": 1,
        "name":         "USDT 0.01%",
    },
    {
        "address":      Web3.to_checksum_address("0x11b815efB8f581194ae79006d24E0d814B7697F6"),
        "fee":          500,
        "tick_spacing": 10,
        "name":         "USDT 0.05%",
    },
    {
        "address":      Web3.to_checksum_address("0x4e68Ccd3E89f51C3074ca5072bbAC773960dFa36"),
        "fee":          3000,
        "tick_spacing": 60,
        "name":         "USDT 0.3%",
    },
]

# WETH/USDC pools by observed volume.
UNISWAP_WETH_USDC_POOLS: list[dict] = [
    {
        "address":      Web3.to_checksum_address("0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640"),
        "fee":          500,
        "tick_spacing": 10,
        "name":         "USDC 0.05%",
    },
    {
        "address":      Web3.to_checksum_address("0xE0554a476A092703abdB3Ef35c80e0D76d32939F"),
        "fee":          100,
        "tick_spacing": 1,
        "name":         "USDC 0.01%",
    },
]

UNISWAP_POOLS: list[dict] = UNISWAP_WETH_USDT_POOLS

CALLBACK_PAIR_CONFIGS: list[dict] = [
    {
        "name": "WETH/USDT",
        "quote_symbol": "USDT",
        "quote_address": USDT_ADDRESS,
        "quote_decimals": USDT_DECIMALS,
        "pools": UNISWAP_WETH_USDT_POOLS,
    },
    {
        "name": "WETH/USDC",
        "quote_symbol": "USDC",
        "quote_address": USDC_ADDRESS,
        "quote_decimals": USDC_DECIMALS,
        "pools": UNISWAP_WETH_USDC_POOLS,
    },
]

UNISWAP_QUOTER_V2: str    = Web3.to_checksum_address("0x61fFE014bA17989E743c5F6cB21bF9697530B21e")
UNISWAP_SWAP_ROUTER: str  = Web3.to_checksum_address("0xE592427A0AEce92De3Edee1F18E0157C05861564")

# ── Aave V3 (mainnet) ─────────────────────────────────────────────────────────
AAVE_V3_POOL: str        = Web3.to_checksum_address("0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2")
AAVE_FLASH_PREMIUM_BPS: int = 5   # 0.05%

# ── Morpho Blue (mainnet) ─────────────────────────────────────────────────────
MORPHO_BLUE: str = Web3.to_checksum_address(
    os.environ.get("MORPHO_BLUE_ADDRESS", "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb")
)

# ── Flashbots ─────────────────────────────────────────────────────────────────
FLASHBOTS_RELAY: str = os.environ.get("FLASHBOTS_RELAY", "https://relay.flashbots.net")
TITAN_RELAY: str = os.environ.get("TITAN_RELAY", "https://ap.rpc.titanbuilder.xyz")
FLASHBOTS_RELAY_URLS: list[str] = [
    relay.strip()
    for relay in os.environ.get(
        "FLASHBOTS_RELAY_URLS",
        ",".join(
            [
                FLASHBOTS_RELAY,
                "https://rpc.beaverbuild.org",
                TITAN_RELAY,
            ]
        ),
    ).split(",")
    if relay.strip()
]

# ── Arbitrage parameters ──────────────────────────────────────────────────────
# Deployed contract address (fill after deployment)
ARBITRAGE_CONTRACT: str = os.environ.get("ARBITRAGE_CONTRACT_ADDRESS", "")
CALLBACK_ARBITRAGE_CONTRACT: str = os.environ.get("CALLBACK_ARBITRAGE_CONTRACT_ADDRESS", "")
FLASHLOAN_ARBITRAGE_CONTRACT: str = os.environ.get("FLASHLOAN_ARBITRAGE_CONTRACT_ADDRESS", "")
MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT: str = os.environ.get(
    "MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT_ADDRESS", ""
)
MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT: str = os.environ.get(
    "MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS", ""
)
QUOTE_PROOF_CONTRACT: str = os.environ.get("QUOTE_PROOF_CONTRACT_ADDRESS", "")

MIN_PROFIT_QUOTE: Decimal = Decimal(
    os.environ.get("MIN_PROFIT_QUOTE", os.environ.get("MIN_PROFIT_USDT", "0.5"))
)
MAX_TRADE_SIZE_QUOTE: Decimal = Decimal(
    os.environ.get("MAX_TRADE_SIZE_QUOTE", os.environ.get("MAX_TRADE_SIZE_USDT", "500000"))
)
# Backward-compatible names for the original WETH/USDT-only modules.
MIN_PROFIT_USDT: Decimal = MIN_PROFIT_QUOTE
MAX_TRADE_SIZE_USDT: Decimal = MAX_TRADE_SIZE_QUOTE
MIN_TRADE_SIZE_WETH: Decimal = Decimal(os.environ.get("MIN_TRADE_SIZE_WETH", "0.000001"))
SLIPPAGE_BPS: int           = 50     # 0.5% slippage protection on Uniswap leg
GAS_LIMIT: int              = 450_000
CALLBACK_GAS_LIMIT: int     = int(os.environ.get("CALLBACK_GAS_LIMIT", "450000"))
FLASHLOAN_GAS_LIMIT: int    = int(os.environ.get("FLASHLOAN_GAS_LIMIT", "650000"))
CALLBACK_BRIBE_SHARE: Decimal = Decimal(os.environ.get("CALLBACK_BRIBE_SHARE", "0.5"))
FLASHLOAN_BRIBE_SHARE: Decimal = Decimal(os.environ.get("FLASHLOAN_BRIBE_SHARE", "0.0"))
MORPHO_NATIVE_OKX_BRIBE_SHARE: Decimal = Decimal(
    os.environ.get("MORPHO_NATIVE_OKX_BRIBE_SHARE", os.environ.get("FLASHLOAN_BRIBE_SHARE", "0.0"))
)
MORPHO_NATIVE_OKX_GAS_LIMIT: int = int(os.environ.get("MORPHO_NATIVE_OKX_GAS_LIMIT", "900000"))
MORPHO_NATIVE_UNIV3_BRIBE_SHARE: Decimal = Decimal(
    os.environ.get("MORPHO_NATIVE_UNIV3_BRIBE_SHARE", os.environ.get("FLASHLOAN_BRIBE_SHARE", "0.0"))
)
MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS: int = int(
    os.environ.get("MORPHO_NATIVE_UNIV3_SCREEN_GAS_UNITS", "300000")
)
MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT: int = int(
    os.environ.get("MORPHO_NATIVE_UNIV3_TX_GAS_LIMIT", "650000")
)
QUOTE_PROOF_GAS_LIMIT: int  = int(os.environ.get("QUOTE_PROOF_GAS_LIMIT", "120000"))
TOTAL_GAS_LIMIT: int        = GAS_LIMIT + (
    QUOTE_PROOF_GAS_LIMIT if Web3.is_address(QUOTE_PROOF_CONTRACT) else 0
)
PRIORITY_FEE_GWEI: int      = int(os.environ.get("PRIORITY_FEE_GWEI", "3"))
FLASHBOTS_MAX_BLOCKS: int   = int(os.environ.get("FLASHBOTS_MAX_BLOCKS", "3"))
MAX_FIRM_QUOTE_AGE_MS: int  = int(os.environ.get("MAX_FIRM_QUOTE_AGE_MS", "1000"))
MIN_QUOTE_TTL_SECONDS: int  = int(os.environ.get("MIN_QUOTE_TTL_SECONDS", "3"))
MAX_GAS_PRICE_GWEI: Decimal = Decimal(os.environ.get("MAX_GAS_PRICE_GWEI", "100"))

# Optional bloXroute submit path. This is used only when BLOXROUTE_AUTH_HEADER
# is present and BLOXROUTE_ENABLED is not set to 0/false.
BLOXROUTE_ENABLED: bool = os.environ.get("BLOXROUTE_ENABLED", "1").lower() not in (
    "0",
    "false",
    "no",
)
BLOXROUTE_API_URL: str = os.environ.get("BLOXROUTE_API_URL", "https://api.blxrbdn.com")
BLOXROUTE_AUTH_HEADER: str = os.environ.get(
    "BLOXROUTE_AUTH_HEADER",
    os.environ.get("BLOXROUTE_AUTHORIZATION", ""),
)
BLOXROUTE_TIMEOUT_SECONDS: float = float(os.environ.get("BLOXROUTE_TIMEOUT_SECONDS", "2.5"))
BLOXROUTE_BLOCKCHAIN_NETWORK: str = os.environ.get("BLOXROUTE_BLOCKCHAIN_NETWORK", "Mainnet")
BLOXROUTE_MEV_BUILDERS: str = os.environ.get("BLOXROUTE_MEV_BUILDERS", "all")

# ── 切割法 (chunking) parameters ──────────────────────────────────────────────
CHUNK_SIZE_WETH: float = 0.01        # step size for discrete routing
TICK_REFRESH_INTERVAL: int = 300     # seconds between full tick structure refresh
TICK_SCAN_RANGE: int = int(os.environ.get("TICK_SCAN_RANGE", "2000"))

# ── RPC batch config ──────────────────────────────────────────────────────────
RPC_BATCH_SIZE: int     = 50
RPC_MAX_RETRIES: int    = 6
RPC_BACKOFF_BASE: float = 0.5
RPC_TIMEOUT: float      = 30.0
RPC_BATCH_DELAY: float  = 0.05

# ── Monitoring ────────────────────────────────────────────────────────────────
ORDERBOOK_POLL_INTERVAL: float = float(os.environ.get("POLL_INTERVAL_SECONDS", "0.5"))
NATIVE_CHAIN: str = "ethereum" 
