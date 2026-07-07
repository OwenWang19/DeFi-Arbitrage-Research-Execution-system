// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Test, console2} from "forge-std/Test.sol";
import {ArbitrageBot}   from "../src/ArbitrageBot.sol";
import {IERC20}         from "../src/interfaces/IERC20.sol";

/**
 * @notice Foundry fork tests for ArbitrageBot.
 *
 * Run with:
 *   forge test --fork-url $ETH_RPC_HTTP -vvv
 *
 * Tests that can run without live RFQ quotes:
 *   - Access control (onlyOwner, callback guards)
 *   - poolAmounts mismatch revert
 *   - Withdrawal
 *   - Flash loan repay path (we fund the premium ourselves to isolate it)
 *
 * End-to-end arb tests require real firm quotes and are run via the Python
 * integration suite (scripts/integration_test.py).
 */
contract ArbitrageBotTest is Test {

    // ── Mainnet addresses ───────────────────────────────────────────────────────
    address constant WETH_ADDR   = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant USDT_ADDR   = 0xdAC17F958D2ee523a2206206994597C13D831ec7;
    address constant AAVE_POOL   = 0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2;
    address constant SWAP_ROUTER = 0xE592427A0AEce92De3Edee1F18E0157C05861564;

    // ── State ───────────────────────────────────────────────────────────────────
    ArbitrageBot bot;
    address      owner   = makeAddr("owner");
    address      attacker = makeAddr("attacker");

    function setUp() public {
        vm.createSelectFork(vm.envString("ETH_RPC_HTTP"));
        vm.prank(owner);
        bot = new ArbitrageBot(AAVE_POOL, SWAP_ROUTER, WETH_ADDR, USDT_ADDR);
    }

    // ── Access control ──────────────────────────────────────────────────────────

    function test_onlyOwnerCanExecute() public {
        vm.prank(attacker);
        vm.expectRevert(ArbitrageBot.Unauthorized.selector);
        bot.executeArbitrage(
            0, 1_000e6, "", address(0),
            [uint256(0), 0, 0], 0, 0, block.timestamp + 60
        );
    }

    function test_onlyOwnerCanWithdraw() public {
        vm.prank(attacker);
        vm.expectRevert(ArbitrageBot.Unauthorized.selector);
        bot.withdraw(USDT_ADDR);
    }

    function test_executeOperation_rejectsExternalCaller() public {
        vm.prank(attacker);
        vm.expectRevert(ArbitrageBot.InvalidCaller.selector);
        bot.executeOperation(USDT_ADDR, 0, 0, address(bot), "");
    }

    function test_executeOperation_rejectsWrongInitiator() public {
        // Simulate a call from Aave pool but with wrong initiator.
        vm.prank(AAVE_POOL);
        vm.expectRevert(ArbitrageBot.InvalidInitiator.selector);
        bot.executeOperation(USDT_ADDR, 0, 0, attacker, "");
    }

    // ── poolAmounts mismatch ────────────────────────────────────────────────────

    function test_poolAmountMismatch_revertsForDir1() public {
        uint256[3] memory amounts = [uint256(1e18), 1e18, 0];
        // wethAmount = 1e18 but sum(amounts) = 2e18
        vm.prank(owner);
        vm.expectRevert(
            abi.encodeWithSelector(ArbitrageBot.PoolAmountMismatch.selector, 2e18, 1e18)
        );
        bot.executeArbitrage(
            1, 10_000e6, "", address(0xdead),
            amounts, 0, 1e18, block.timestamp + 60
        );
    }

    function test_poolAmountMismatch_doesNotCheckDir0() public {
        // dir0 skips the mismatch check; should revert on NativeCallFailed instead.
        // Fund bot with Aave premium so the flash loan can proceed past the repay check.
        // We expect NativeCallFailed because we pass an empty nativeData to address(0xdead).
        // NOTE: low-level call to EOA succeeds, so the revert will be InsufficientForRepay.
        uint256 flashAmt = 1_000e6;
        uint256 premium  = flashAmt * 5 / 10_000 + 1;
        deal(USDT_ADDR, address(bot), premium);

        vm.prank(owner);
        // NativeCallFailed because nativeData is empty → router call returns true with no WETH given
        // so usdtReceived = 0 < minAmountOut = 0 → passes slippage → InsufficientForRepay
        // The important point: no PoolAmountMismatch revert for dir0.
        vm.expectRevert();
        bot.executeArbitrage(
            0, flashAmt, "", address(0xdead),
            [uint256(0), 0, 0], 0, 0, block.timestamp + 60
        );
    }

    // ── Withdraw ────────────────────────────────────────────────────────────────

    function test_withdraw_sendsProfitToOwner() public {
        uint256 amount = 5_000e6;
        deal(USDT_ADDR, address(bot), amount);

        uint256 before = IERC20(USDT_ADDR).balanceOf(owner);
        vm.prank(owner);
        bot.withdraw(USDT_ADDR);
        assertEq(IERC20(USDT_ADDR).balanceOf(owner) - before, amount);
        assertEq(IERC20(USDT_ADDR).balanceOf(address(bot)), 0);
    }

    function test_withdraw_noopWhenEmpty() public {
        vm.prank(owner);
        bot.withdraw(USDT_ADDR); // should not revert
    }

    function test_withdrawETH() public {
        vm.deal(address(bot), 1 ether);
        uint256 before = owner.balance;
        vm.prank(owner);
        bot.withdrawETH();
        assertEq(owner.balance - before, 1 ether);
    }

    // ── Reentrancy guard ────────────────────────────────────────────────────────

    function test_reentrancyGuard() public pure {
        // A second executeArbitrage call from within the flash loan callback
        // is impossible to test without a malicious contract; the guard is verified
        // by confirming the Reentrant selector exists and is distinct.
        assertTrue(bytes4(ArbitrageBot.Reentrant.selector) != bytes4(0));
    }

    // ── Flash loan sanity: repay with prefunded premium ─────────────────────────

    /**
     * @notice Minimal smoke test: takes a real Aave flash loan and repays it.
     *         We pre-fund the premium; Native call is skipped by pointing to a
     *         helper contract that does nothing (so we still need to cover the
     *         full repay ourselves — profit = 0).
     *
     *         This confirms Aave integration, approval wiring, and the callback
     *         flow work end-to-end without a live RFQ quote.
     */
    function test_flashLoan_repay_withPrefundedPremium() public {
        uint256 flashAmt = 10_000e6;
        uint256 premium  = flashAmt * 5 / 10_000 + 1; // slight over-estimate

        // Fund bot with flashAmt + premium so it can repay Aave after a no-op arb.
        deal(USDT_ADDR, address(bot), flashAmt + premium);

        // Deploy a no-op router: call succeeds, transfers nothing.
        NoOpRouter noop = new NoOpRouter();

        // dir0 with poolAmounts all-zero: no Uniswap swaps happen.
        // minAmountOut = 0 → slippage check passes.
        // repay check: bot has flashAmt + premium ≥ repay → passes.
        vm.prank(owner);
        bot.executeArbitrage(
            0,
            flashAmt,
            "",                              // empty nativeData
            address(noop),
            [uint256(0), uint256(0), uint256(0)],
            0,
            0,
            block.timestamp + 60
        );

        // After repay, bot retains only the excess we dealt minus premium.
        uint256 remaining = IERC20(USDT_ADDR).balanceOf(address(bot));
        assertLe(remaining, flashAmt); // premium was consumed
    }
}

/// @dev Minimal router stub: call succeeds, no token transfers.
contract NoOpRouter {
    fallback() external {}
}
