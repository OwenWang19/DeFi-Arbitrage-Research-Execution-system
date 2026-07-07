"""
flashbots_client.py - Flashbots bundle construction and submission.

Wraps the flashbots Python library with async-friendly helpers.
All blocking web3/flashbots calls are wrapped in run_in_executor to avoid
blocking the asyncio event loop in monitor.py.

Bundle lifecycle:
  1. sign_transaction()     → raw signed tx bytes
  2. simulate_bundle()      → check tx won't revert before paying gas
  3. send_bundle()          → submit to Flashbots relay for target_block
  4. wait_for_inclusion()   → poll up to FLASHBOTS_MAX_BLOCKS blocks
"""

import asyncio
import logging
import time
from typing import List

from eth_account import Account
from eth_account.signers.local import LocalAccount
from flashbots import flashbot
from hexbytes import HexBytes
from web3 import Web3
from web3.middleware import construct_sign_and_send_raw_middleware

from config.settings import (
    ETH_RPC_HTTP, PRIVATE_KEY, FLASHBOTS_SIGNING_KEY,
    FLASHBOTS_RELAY_URLS, FLASHBOTS_MAX_BLOCKS,
    BLOXROUTE_ENABLED, BLOXROUTE_API_URL, BLOXROUTE_AUTH_HEADER,
    BLOXROUTE_TIMEOUT_SECONDS, BLOXROUTE_BLOCKCHAIN_NETWORK,
    BLOXROUTE_MEV_BUILDERS,
)
from executor.bloxroute_client import (
    BloxrouteBundleClient,
    BloxrouteConfig,
    make_mev_builders,
)

logger = logging.getLogger(__name__)


def _to_int(value) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    return int(value)


class FlashbotsClient:
    """
    Thin async wrapper around the flashbots Python SDK.

    Attributes:
        account          : trading wallet (signs txs, pays gas, receives profit)
        flashbots_signer : separate key used only to authenticate to Flashbots relay
        w3               : web3 instance with flashbots middleware injected
    """

    def __init__(self, private_key: str | None = None):
        trading_key = private_key or PRIVATE_KEY
        self.account: LocalAccount          = Account.from_key(trading_key)
        self.flashbots_signer: LocalAccount = Account.from_key(FLASHBOTS_SIGNING_KEY)
        self.relays: list[tuple[str, Web3]] = [
            (relay, self._make_web3(relay)) for relay in FLASHBOTS_RELAY_URLS
        ]
        self.w3 = self.relays[0][1]
        self.bloxroute: BloxrouteBundleClient | None = None
        self.bloxroute_builders = make_mev_builders(BLOXROUTE_MEV_BUILDERS)
        if BLOXROUTE_ENABLED and BLOXROUTE_AUTH_HEADER:
            self.bloxroute = BloxrouteBundleClient(
                BloxrouteConfig(
                    api_url=BLOXROUTE_API_URL,
                    authorization=BLOXROUTE_AUTH_HEADER,
                    timeout_seconds=BLOXROUTE_TIMEOUT_SECONDS,
                    blockchain_network=BLOXROUTE_BLOCKCHAIN_NETWORK,
                )
            )
        logger.info(
            f"FlashbotsClient ready: wallet={self.account.address} "
            f"relays={', '.join(relay for relay, _ in self.relays)} "
            f"bloxroute={'enabled' if self.bloxroute else 'disabled'}"
        )

    def _make_web3(self, relay_url: str) -> Web3:
        w3 = Web3(Web3.HTTPProvider(ETH_RPC_HTTP))
        flashbot(w3, self.flashbots_signer, relay_url)
        w3.middleware_onion.add(
            construct_sign_and_send_raw_middleware(self.account)
        )
        return w3

    # ── Transaction signing ───────────────────────────────────────────────────

    def sign_transaction(self, tx_dict: dict) -> bytes:
        """Sign a transaction dict and return raw bytes."""
        signed = self.account.sign_transaction(tx_dict)
        if hasattr(signed, "rawTransaction"):
            return signed.rawTransaction
        return signed.raw_transaction

    # ── Gas pricing (EIP-1559) ────────────────────────────────────────────────

    def get_gas_params(self, priority_fee_gwei: float) -> dict:
        """
        Return EIP-1559 gas params for the next block.

        maxFeePerGas      = 2 * base_fee + priority_fee  (standard Flashbots tip)
        maxPriorityFeePerGas = priority_fee
        """
        latest = self.w3.eth.get_block("latest")
        base_fee = latest["baseFeePerGas"]
        priority_fee = Web3.to_wei(priority_fee_gwei, "gwei")
        max_fee = 2 * base_fee + priority_fee
        return {
            "maxFeePerGas":         max_fee,
            "maxPriorityFeePerGas": priority_fee,
        }

    # ── Bundle simulation ─────────────────────────────────────────────────────

    def simulate_bundle(self, signed_txs: List[bytes], target_block: int | None = None) -> dict:
        """
        Simulate a bundle against the target block state.
        Returns the simulation result dict.
        Raises on revert or error.

        Call this before send_bundle to confirm tx won't lose gas.
        """
        bundle = [{"signed_transaction": HexBytes(tx)} for tx in signed_txs]
        last_error: Exception | None = None
        simulation_relays = self.relays[:1] if target_block is not None else self.relays
        for relay, w3 in simulation_relays:
            for attempt in range(2):
                try:
                    block_tag = target_block if target_block is not None else "latest"
                    result = w3.flashbots.simulate(bundle, block_tag=block_tag)
                    result["_relay"] = relay
                    result["_targetBlock"] = target_block or ""
                    logger.debug(f"Simulation OK via {relay}: {result}")
                    if relay != self.relays[0][0]:
                        logger.info(f"Bundle simulation fallback OK via {relay}")
                    return result
                except Exception as e:
                    last_error = e
                    logger.warning(
                        f"Bundle simulation failed via {relay} "
                        f"attempt {attempt + 1}: {e}"
                    )
        if self.bloxroute is not None and target_block is not None:
            try:
                raw_txs = [tx.hex() for tx in signed_txs]
                result = self.bloxroute.simulate_bundle(raw_txs, target_block)
                normalized = self._normalize_bloxroute_simulation(result, target_block)
                logger.info(
                    "Bundle simulation fallback OK via bloXroute "
                    f"target={target_block} gasUsed={normalized.get('totalGasUsed')}"
                )
                return normalized
            except Exception as e:
                last_error = e
                logger.warning(f"Bundle simulation failed via bloXroute: {e}")
        if last_error is not None:
            raise last_error
        raise RuntimeError("No Flashbots relays configured")

    @staticmethod
    def _normalize_bloxroute_simulation(result: dict, target_block: int) -> dict:
        payload = result.get("result", result)
        tx_results = payload.get("results") or []
        total_gas_used = _to_int(payload.get("totalGasUsed"))
        if total_gas_used is None:
            total_gas_used = sum(_to_int(tx.get("gasUsed")) or 0 for tx in tx_results)

        gas_fees = _to_int(payload.get("gasFees"))
        eth_sent = _to_int(payload.get("ethSentToCoinbase"))
        coinbase_diff = _to_int(payload.get("coinbaseDiff"))
        normalized_results = []
        for tx in tx_results:
            gas_used = _to_int(tx.get("gasUsed")) or 0
            normalized_results.append(
                {
                    "gasUsed": gas_used,
                    "txHash": tx.get("txHash", ""),
                    "gasFees": gas_fees or 0,
                    "ethSentToCoinbase": eth_sent or 0,
                    "coinbaseDiff": coinbase_diff or 0,
                }
            )

        return {
            "bundleHash": payload.get("bundleHash", ""),
            "coinbaseDiff": coinbase_diff or 0,
            "results": normalized_results,
            "signedBundledTransactions": [],
            "totalGasUsed": total_gas_used,
            "_relay": "bloXroute",
            "_targetBlock": target_block,
            "_raw": result,
        }

    async def simulate_bundle_async(
        self,
        signed_txs: List[bytes],
        target_block: int | None = None,
    ) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.simulate_bundle, signed_txs, target_block)

    def call_bundle_diagnostic(
        self,
        signed_txs: List[bytes],
        target_block: int,
        state_block: int | str | None = None,
    ) -> dict:
        """
        Run a Flashbots eth_callBundle-style diagnostic for an already-signed bundle.

        This is intentionally separate from the live simulation path so missed
        bundle post-mortems can be run after submission without changing the
        trading decision.
        """
        relay, w3 = self.relays[0]
        bundle = [{"signed_transaction": HexBytes(tx)} for tx in signed_txs]
        result = w3.flashbots.simulate(
            bundle,
            block_tag=target_block,
            state_block_tag=state_block,
        )
        result["_relay"] = relay
        result["_targetBlock"] = target_block
        result["_stateBlock"] = state_block or ""
        return result

    async def call_bundle_diagnostic_async(
        self,
        signed_txs: List[bytes],
        target_block: int,
        state_block: int | str | None = None,
    ) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self.call_bundle_diagnostic,
            signed_txs,
            target_block,
            state_block,
        )

    def get_bundle_stats_v2(self, bundle_hash: str, target_block: int) -> dict:
        return self.w3.flashbots.get_bundle_stats_v2(bundle_hash, target_block)

    async def get_bundle_stats_v2_async(self, bundle_hash: str, target_block: int) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self.get_bundle_stats_v2,
            bundle_hash,
            target_block,
        )

    # ── Bundle submission ─────────────────────────────────────────────────────

    def send_bundle(
        self,
        signed_txs: List[bytes],
        target_block: int,
        relay_url: str | None = None,
        replacement_uuid: str | None = None,
    ):
        """
        Submit bundle to Flashbots relay for inclusion in target_block.
        Returns the bundle send result object.
        """
        if relay_url is None:
            relay_url, w3 = self.relays[0]
        else:
            w3 = next((client for relay, client in self.relays if relay == relay_url), None)
            if w3 is None:
                raise ValueError(f"Unknown Flashbots relay: {relay_url}")
        bundle = [{"signed_transaction": tx} for tx in signed_txs]
        started = time.perf_counter()
        opts = {"replacementUuid": replacement_uuid} if replacement_uuid else None
        result = w3.flashbots.send_bundle(
            bundle,
            target_block_number=target_block,
            opts=opts,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        bundle_hash = ""
        try:
            bundle_hash = result.bundle_hash().hex()
        except Exception:
            bundle_hash = ""
        logger.info(
            f"Bundle submitted via {relay_url} for block {target_block} "
            f"elapsed={elapsed_ms}ms bundleHash={bundle_hash}"
        )
        return {
            "relay": relay_url,
            "result": result,
            "elapsed_ms": elapsed_ms,
            "bundle_hash": bundle_hash,
            "replacement_uuid": replacement_uuid or "",
        }

    async def send_bundle_async(
        self,
        signed_txs: List[bytes],
        target_block: int,
        replacement_uuid: str | None = None,
    ):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self.send_bundle,
            signed_txs,
            target_block,
            None,
            replacement_uuid,
        )

    async def send_bundle_all_async(
        self,
        signed_txs: List[bytes],
        target_block: int,
        replacement_uuid: str | None = None,
    ):
        loop = asyncio.get_event_loop()

        async def _submit_one(relay: str):
            try:
                result = await loop.run_in_executor(
                    None,
                    self.send_bundle,
                    signed_txs,
                    target_block,
                    relay,
                    replacement_uuid,
                )
                return result
            except Exception as e:
                logger.warning(f"Bundle submit failed via {relay}: {e}")
                return None

        results = await asyncio.gather(
            *[_submit_one(relay) for relay, _ in self.relays],
            return_exceptions=False,
        )
        return [result for result in results if result is not None]

    def cancel_bundle(self, replacement_uuid: str, relay_url: str | None = None) -> dict:
        if relay_url is None:
            relay_url, w3 = self.relays[0]
        else:
            w3 = next((client for relay, client in self.relays if relay == relay_url), None)
            if w3 is None:
                raise ValueError(f"Unknown Flashbots relay: {relay_url}")
        started = time.perf_counter()
        result = w3.flashbots.cancel_bundles(replacement_uuid)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "Bundle cancel via %s replacementUuid=%s elapsed=%sms result=%s",
            relay_url,
            replacement_uuid,
            elapsed_ms,
            result,
        )
        return {
            "relay": relay_url,
            "result": result,
            "elapsed_ms": elapsed_ms,
            "replacement_uuid": replacement_uuid,
        }

    async def cancel_bundle_all_async(self, replacement_uuid: str) -> list[dict]:
        loop = asyncio.get_event_loop()

        async def _cancel_one(relay: str):
            try:
                return await loop.run_in_executor(
                    None,
                    self.cancel_bundle,
                    replacement_uuid,
                    relay,
                )
            except Exception as e:
                logger.warning(f"Bundle cancel failed via {relay}: {e}")
                return None

        results = await asyncio.gather(
            *[_cancel_one(relay) for relay, _ in self.relays],
            return_exceptions=False,
        )
        return [result for result in results if result is not None]

    def send_bloxroute_bundle(self, signed_txs: List[bytes], target_block: int):
        if self.bloxroute is None:
            raise RuntimeError("bloXroute client not configured")
        raw_txs = [tx.hex() for tx in signed_txs]
        started = time.perf_counter()
        result = self.bloxroute.submit_bundle(
            raw_txs,
            target_block,
            mev_builders=self.bloxroute_builders,
        )
        elapsed_ms = result.get("_elapsed_ms")
        if elapsed_ms is None:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
        bundle_hash = (
            result.get("result", {}).get("bundleHash", "")
            if isinstance(result.get("result"), dict)
            else result.get("bundleHash", "")
        )
        suffix = f" elapsed={elapsed_ms}ms" if elapsed_ms is not None else ""
        logger.info(
            f"Bundle submitted via bloXroute for block {target_block}{suffix} "
            f"bundleHash={bundle_hash}"
        )
        return {
            "relay": "bloXroute",
            "result": result,
            "elapsed_ms": elapsed_ms,
            "bundle_hash": bundle_hash,
        }

    async def send_bloxroute_bundle_async(self, signed_txs: List[bytes], target_block: int):
        if self.bloxroute is None:
            return None
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                self.send_bloxroute_bundle,
                signed_txs,
                target_block,
            )
            return result
        except Exception as e:
            logger.warning(f"Bundle submit failed via bloXroute: {e}")
            return None

    @staticmethod
    def _submission_public_summary(submission: dict | None) -> dict:
        if not submission:
            return {}
        return {
            "relay": submission.get("relay", ""),
            "target_block": submission.get("target_block"),
            "bundle_hash": submission.get("bundle_hash", ""),
            "replacement_uuid": submission.get("replacement_uuid", ""),
            "elapsed_ms": submission.get("elapsed_ms"),
        }

    @staticmethod
    def _bundle_hashes(submissions: list[dict] | None) -> list[str]:
        hashes: list[str] = []
        for submission in submissions or []:
            bundle_hash = str(submission.get("bundle_hash") or "")
            if bundle_hash and bundle_hash not in hashes:
                hashes.append(bundle_hash)
        return hashes

    async def submit_bundle_once_detailed_async(
        self,
        signed_txs: List[bytes],
        target_block: int,
        replacement_uuid: str | None = None,
    ) -> dict:
        """
        Submit a one-block bundle to every configured relay path and return
        submission metadata. Callers can persist the public summary and then
        pass the returned object to wait_bundle_once_detailed_async.
        """
        tx_hash = Web3.keccak(signed_txs[0]).hex()
        logger.info(f"Submitting one-block bundle target={target_block} txHash={tx_hash}")
        submitted_results = await asyncio.gather(
            self.send_bundle_all_async(signed_txs, target_block, replacement_uuid=replacement_uuid),
            self.send_bloxroute_bundle_async(signed_txs, target_block),
            return_exceptions=False,
        )
        relay_submissions = submitted_results[0] or []
        bloxroute_submission = submitted_results[1]
        all_submissions = list(relay_submissions)
        if bloxroute_submission is not None:
            all_submissions.append(bloxroute_submission)
        if not all_submissions:
            logger.warning(f"Bundle was not submitted to any relay for block {target_block}")
        return {
            "target_block": target_block,
            "tx_hash": tx_hash,
            "submitted": bool(all_submissions),
            "relay_count": len(relay_submissions),
            "bloxroute_enabled": self.bloxroute is not None,
            "bloxroute_submitted": bloxroute_submission is not None,
            "bundle_hashes": self._bundle_hashes(all_submissions),
            "bloxroute_bundle_hashes": self._bundle_hashes(
                [bloxroute_submission] if bloxroute_submission is not None else []
            ),
            "submissions": [
                self._submission_public_summary(submission)
                for submission in all_submissions
            ],
            "_relay_submissions": relay_submissions,
            "_bloxroute_submission": bloxroute_submission,
        }

    async def wait_bundle_once_detailed_async(
        self,
        signed_txs: List[bytes],
        target_block: int,
        submission_detail: dict,
    ) -> dict:
        """
        Wait for the target block and record per-relay inclusion/miss details.
        This does not retry stale bundles into later blocks.
        """
        tx_hash = submission_detail.get("tx_hash") or Web3.keccak(signed_txs[0]).hex()
        relay_submissions = submission_detail.get("_relay_submissions") or []
        bloxroute_submission = submission_detail.get("_bloxroute_submission")
        loop = asyncio.get_event_loop()

        async def _wait_one(submission: dict) -> dict:
            relay = submission.get("relay", "")
            result = submission.get("result")
            bundle_hash = submission.get("bundle_hash", "")
            out = {
                "relay": relay,
                "bundle_hash": bundle_hash,
                "included": False,
                "tx_hash": tx_hash,
                "block_number": None,
                "error": "",
            }
            try:
                await loop.run_in_executor(None, result.wait)
                receipts = await loop.run_in_executor(None, result.receipts)
                if receipts:
                    receipt = receipts[0]
                    out["included"] = True
                    out["tx_hash"] = receipt.transactionHash.hex()
                    out["block_number"] = int(getattr(receipt, "blockNumber", 0) or 0)
                    logger.info(
                        f"Bundle INCLUDED via {relay} in block {target_block} "
                        f"txHash={out['tx_hash']}"
                    )
                    return out
                logger.info(f"Bundle missed via {relay} block {target_block}")
            except Exception as e:
                out["error"] = str(e)
                logger.warning(f"Bundle wait/receipt error via {relay}: {e}")
            return out

        async def _wait_bloxroute() -> dict:
            bundle_hash = ""
            if isinstance(bloxroute_submission, dict):
                bundle_hash = str(bloxroute_submission.get("bundle_hash") or "")
            out = {
                "relay": "bloxroute",
                "bundle_hash": bundle_hash,
                "included": False,
                "tx_hash": tx_hash,
                "block_number": None,
                "error": "",
            }
            try:
                while self.w3.eth.block_number < target_block:
                    await asyncio.sleep(0.2)
                deadline = loop.time() + 4.0
                while loop.time() < deadline:
                    try:
                        receipt = await loop.run_in_executor(
                            None,
                            self.w3.eth.get_transaction_receipt,
                            tx_hash,
                        )
                        if receipt and int(receipt.get("blockNumber", 0)) == target_block:
                            out["included"] = True
                            out["block_number"] = int(receipt.get("blockNumber", 0))
                            logger.info(
                                f"Bundle INCLUDED after bloXroute submit in block "
                                f"{target_block} txHash={tx_hash}"
                            )
                            return out
                    except Exception:
                        pass
                    await asyncio.sleep(0.25)
                logger.info(f"Bundle missed via bloXroute block {target_block}")
            except Exception as e:
                out["error"] = str(e)
                logger.warning(f"Bundle wait/receipt error via bloXroute: {e}")
            return out

        waiters = [_wait_one(submission) for submission in relay_submissions]
        if bloxroute_submission is not None:
            waiters.append(_wait_bloxroute())
        wait_results = await asyncio.gather(*waiters, return_exceptions=False) if waiters else []
        included = any(bool(item.get("included")) for item in wait_results)
        included_relays = [str(item.get("relay")) for item in wait_results if item.get("included")]
        public_detail = {
            key: value
            for key, value in submission_detail.items()
            if not key.startswith("_")
        }
        public_detail.update(
            {
                "included": bool(included),
                "included_relays": included_relays,
                "wait_results": wait_results,
            }
        )
        if not included:
            logger.info(f"Bundle missed block {target_block} on all relays; not retrying stale tx")
        return public_detail

    async def send_bundle_once_detailed_and_wait(
        self,
        signed_txs: List[bytes],
        target_block: int,
        replacement_uuid: str | None = None,
    ) -> dict:
        detail = await self.submit_bundle_once_detailed_async(
            signed_txs,
            target_block,
            replacement_uuid=replacement_uuid,
        )
        if not detail.get("submitted"):
            return {
                key: value
                for key, value in detail.items()
                if not key.startswith("_")
            } | {"included": False, "included_relays": [], "wait_results": []}
        return await self.wait_bundle_once_detailed_async(
            signed_txs,
            target_block,
            detail,
        )

    def get_bloxroute_eth_bundle_trace(
        self,
        bundle_hash: str,
        target_block: int | None = None,
    ) -> dict:
        if self.bloxroute is None:
            raise RuntimeError("bloXroute client not configured")
        return self.bloxroute.get_eth_bundle_trace(bundle_hash, target_block)

    async def get_bloxroute_eth_bundle_trace_async(
        self,
        bundle_hash: str,
        target_block: int | None = None,
    ) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self.get_bloxroute_eth_bundle_trace,
            bundle_hash,
            target_block,
        )

    # ── Inclusion check ───────────────────────────────────────────────────────

    async def wait_for_inclusion(
        self,
        signed_txs: List[bytes],
        start_block: int,
        max_blocks: int = FLASHBOTS_MAX_BLOCKS,
    ) -> bool:
        """
        Submit bundle targeting start_block, then re-submit for subsequent blocks
        until included or max_blocks exceeded.

        Returns True if the bundle was included, False otherwise.
        """
        for attempt in range(max_blocks):
            target_block = start_block + attempt
            try:
                result = await self.send_bundle_async(signed_txs, target_block)
                # wait() blocks until the target block is mined
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, result.wait)
                # Check receipts
                receipts = await loop.run_in_executor(None, result.receipts)
                if receipts:
                    logger.info(
                        f"Bundle INCLUDED in block {target_block} "
                        f"txHash={receipts[0].transactionHash.hex()}"
                    )
                    return True
                logger.debug(f"Bundle missed block {target_block}, retrying…")
            except Exception as e:
                logger.warning(f"Bundle attempt {attempt+1} error: {e}")

        logger.warning(f"Bundle not included after {max_blocks} blocks")
        return False

    async def send_bundle_once_and_wait(
        self,
        signed_txs: List[bytes],
        target_block: int,
    ) -> bool:
        """
        Submit a bundle only for target_block and wait for that block's result.

        This is safer for volatile arbitrage opportunities: if the bundle misses,
        the caller should re-detect, re-quote, and re-simulate instead of reusing
        the old raw transaction for later blocks.
        """
        try:
            detail = await self.send_bundle_once_detailed_and_wait(signed_txs, target_block)
            return bool(detail.get("included"))
        except Exception as e:
            logger.warning(f"Bundle target {target_block} error: {e}")
            return False

    # ── Current block ─────────────────────────────────────────────────────────

    def get_current_block(self) -> int:
        return self.w3.eth.block_number

    async def get_current_block_async(self) -> int:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.get_current_block)
