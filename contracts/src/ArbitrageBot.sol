// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20}                   from "./interfaces/IERC20.sol";
import {IPool, IFlashLoanSimpleReceiver} from "./interfaces/IAaveV3.sol";
import {ISwapRouter}              from "./interfaces/ISwapRouter.sol";

/**
 * @title  ArbitrageBot
 * @notice Flash-loan-powered WETH/USDT arbitrage between Native RFQ and Uniswap V3.
 *
 * Two execution directions:
 *   direction = 0  (buy_native_sell_uni)
 *     Aave flashLoanSimple(USDT) →
 *     Native Router (USDT in, WETH out) →
 *     Uniswap exactInputSingle × 3 pools (WETH in, USDT out) →
 *     repay Aave; profit = remaining USDT
 *
 *   direction = 1  (buy_uni_sell_native)
 *     Aave flashLoanSimple(USDT) →
 *     Uniswap exactOutputSingle × 3 pools (USDT in, WETH out) →
 *     Native Router (WETH in, USDT out) →
 *     repay Aave; profit = remaining USDT
 *
 * Approval strategy:
 *   - Uniswap SwapRouter: max-approved for WETH + USDT in constructor (fixed address).
 *   - Aave Pool:          max-approved for USDT in constructor.
 *   - Native Router:      max-approved per token on first use (address varies per quote).
 *
 * Security:
 *   - executeArbitrage:  onlyOwner + reentrancy guard.
 *   - executeOperation:  onlyAavePool + initiator == address(this).
 *   - Profits stay in contract until owner calls withdraw().
 */
contract ArbitrageBot is IFlashLoanSimpleReceiver {

    // ── Immutables ──────────────────────────────────────────────────────────────
    address public immutable owner;
    IPool       public immutable aavePool;
    ISwapRouter public immutable swapRouter;
    IERC20      public immutable WETH;
    IERC20      public immutable USDT;

    // Pool fee tiers matching Python's UNISWAP_POOLS order / poolAmounts[3] indices:
    //   index 0 → 0.01% (100),  index 1 → 0.05% (500),  index 2 → 0.30% (3000)
    uint24 private constant FEE_0 = 100;
    uint24 private constant FEE_1 = 500;
    uint24 private constant FEE_2 = 3000;

    // ── State ───────────────────────────────────────────────────────────────────
    // Tracks (token → spender) max-approvals so we only call approve() once per pair.
    mapping(address token => mapping(address spender => bool)) private _approved;

    // Simple reentrancy guard: set true for the duration of executeArbitrage.
    bool private _locked;

    // ── Packed flash-loan callback parameters ───────────────────────────────────
    struct FlashParams {
        uint8      direction;
        bytes      nativeData;    // verbatim calldata for Native Router
        address    nativeRouter;  // Native Router address from firm-quote txRequest.target
        uint256[3] poolAmounts;   // per-pool WETH raw (18 dec); order matches POOL_FEES
        uint256    minAmountOut;  // dir0: min USDT (6 dec) total from Uniswap; dir1: unused
        uint256    wethAmount;    // dir1: sum(poolAmounts) — verified on-chain
        uint256    deadline;
        uint256    flashAmount;   // USDT borrowed (stored for emit)
    }

    // ── Events ──────────────────────────────────────────────────────────────────
    event ArbitrageExecuted(uint8 indexed direction, uint256 flashAmount, uint256 profit);

    // ── Custom errors ───────────────────────────────────────────────────────────
    error Unauthorized();
    error Reentrant();
    error InvalidCaller();
    error InvalidInitiator();
    error InvalidDirection();
    error NativeCallFailed();
    error SlippageExceeded(uint256 received, uint256 minimum);
    error InsufficientForRepay(uint256 balance, uint256 required);
    error PoolAmountMismatch(uint256 sum, uint256 wethAmount);
    error TokenCallFailed(address token, bytes data);
    error ETHTransferFailed();

    // ── Modifiers ───────────────────────────────────────────────────────────────
    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    modifier nonReentrant() {
        if (_locked) revert Reentrant();
        _locked = true;
        _;
        _locked = false;
    }

    // ── Constructor ─────────────────────────────────────────────────────────────
    constructor(
        address _aavePool,
        address _swapRouter,
        address _weth,
        address _usdt
    ) {
        owner      = msg.sender;
        aavePool   = IPool(_aavePool);
        swapRouter = ISwapRouter(_swapRouter);
        WETH       = IERC20(_weth);
        USDT       = IERC20(_usdt);

        // One-time max approvals for fixed addresses.
        // USDT has no approve-from-nonzero restriction when starting from 0.
        _maxApprove(_weth, _swapRouter);
        _maxApprove(_usdt, _swapRouter);
        _maxApprove(_usdt, _aavePool);   // Aave pulls repayment after executeOperation
    }

    // ── External entry point ────────────────────────────────────────────────────

    /**
     * @notice Execute one arbitrage cycle via Aave flash loan.
     *         Must be called by owner only; protected against reentrancy.
     *
     * @param direction     0 = buy_native_sell_uni, 1 = buy_uni_sell_native.
     * @param flashAmount   USDT raw (6 dec) to borrow from Aave.
     * @param nativeData    Calldata forwarded verbatim to nativeRouter.
     * @param nativeRouter  Native Router from firm-quote txRequest.target.
     * @param poolAmounts   Per-pool WETH raw (18 dec) allocation [fee100, fee500, fee3000].
     * @param minAmountOut  dir0: min total USDT (6 dec) from Uniswap. dir1: pass 0.
     * @param wethAmount    dir1: exact total WETH raw to buy (= sum of poolAmounts).
     * @param deadline      Firm-quote expiry timestamp; reverts if block.timestamp > deadline.
     */
    function executeArbitrage(
        uint8              direction,
        uint256            flashAmount,
        bytes     calldata nativeData,
        address            nativeRouter,
        uint256[3] calldata poolAmounts,
        uint256            minAmountOut,
        uint256            wethAmount,
        uint256            deadline
    ) external onlyOwner nonReentrant {
        // For direction 1: verify poolAmounts sum matches wethAmount (catches Python rounding bugs).
        if (direction == 1) {
            uint256 s = poolAmounts[0] + poolAmounts[1] + poolAmounts[2];
            if (s != wethAmount) revert PoolAmountMismatch(s, wethAmount);
        }

        bytes memory params = abi.encode(FlashParams({
            direction:    direction,
            nativeData:   nativeData,
            nativeRouter: nativeRouter,
            poolAmounts:  [poolAmounts[0], poolAmounts[1], poolAmounts[2]],
            minAmountOut: minAmountOut,
            wethAmount:   wethAmount,
            deadline:     deadline,
            flashAmount:  flashAmount
        }));

        // Aave pulls (flashAmount + premium) from this contract after executeOperation returns.
        aavePool.flashLoanSimple(address(this), address(USDT), flashAmount, params, 0);
    }

    // ── Aave callback ───────────────────────────────────────────────────────────

    /**
     * @notice Called by Aave Pool during flashLoanSimple.
     *         Executes the two-leg swap and ensures repayment approval is in place.
     */
    function executeOperation(
        address, /* asset — always USDT; checked implicitly by repay path */
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata params
    ) external override returns (bool) {
        if (msg.sender != address(aavePool)) revert InvalidCaller();
        if (initiator  != address(this))     revert InvalidInitiator();
        // asset is always USDT — no need to check (constructor guarantees it)

        FlashParams memory p = abi.decode(params, (FlashParams));
        uint256 repay = amount + premium;

        if (p.direction == 0) {
            _buyNativeSellUni(p, repay);
        } else if (p.direction == 1) {
            _buyUniSellNative(p, repay);
        } else {
            revert InvalidDirection();
        }

        // Aave pulls repay after this function returns; approval is set in constructor.
        return true;
    }

    // ── Direction 0: Native buy → Uniswap sell ──────────────────────────────────

    function _buyNativeSellUni(FlashParams memory p, uint256 repay) internal {
        // Step 1: let Native Router pull USDT (gives us WETH in return).
        _ensureApproved(address(USDT), p.nativeRouter);
        (bool ok,) = p.nativeRouter.call(p.nativeData);
        if (!ok) revert NativeCallFailed();

        // Step 2: sell all received WETH across the three pools.
        uint256 usdtReceived = _sellWethAcrossPools(p.poolAmounts, p.deadline);

        // Step 3: aggregate slippage check.
        if (usdtReceived < p.minAmountOut) {
            revert SlippageExceeded(usdtReceived, p.minAmountOut);
        }

        // Step 4: profitability check — we must be able to repay Aave.
        uint256 bal = USDT.balanceOf(address(this));
        if (bal < repay) revert InsufficientForRepay(bal, repay);

        emit ArbitrageExecuted(0, p.flashAmount, bal - repay);
    }

    // ── Direction 1: Uniswap buy → Native sell ──────────────────────────────────

    function _buyUniSellNative(FlashParams memory p, uint256 repay) internal {
        // Step 1: buy WETH across the three pools (exactOutputSingle per pool).
        _buyWethAcrossPools(p.poolAmounts, p.deadline);

        // Step 2: let Native Router pull WETH (gives us USDT in return).
        _ensureApproved(address(WETH), p.nativeRouter);
        (bool ok,) = p.nativeRouter.call(p.nativeData);
        if (!ok) revert NativeCallFailed();

        // Step 3: profitability / repay check.
        uint256 bal = USDT.balanceOf(address(this));
        if (bal < repay) revert InsufficientForRepay(bal, repay);

        emit ArbitrageExecuted(1, p.flashAmount, bal - repay);
    }

    // ── Uniswap swap helpers ─────────────────────────────────────────────────────

    /**
     * @dev Sell WETH into USDT across up to three pools.
     *      Per-pool amount is given by poolAmounts[i]; zero entries are skipped.
     *      Per-pool amountOutMinimum = 0; aggregate slippage is checked in caller.
     */
    function _sellWethAcrossPools(
        uint256[3] memory amounts,
        uint256 deadline
    ) internal returns (uint256 totalUsdt) {
        uint24[3] memory fees = [FEE_0, FEE_1, FEE_2];
        for (uint256 i; i < 3; ++i) {
            if (amounts[i] == 0) continue;
            totalUsdt += swapRouter.exactInputSingle(
                ISwapRouter.ExactInputSingleParams({
                    tokenIn:           address(WETH),
                    tokenOut:          address(USDT),
                    fee:               fees[i],
                    recipient:         address(this),
                    deadline:          deadline,
                    amountIn:          amounts[i],
                    amountOutMinimum:  0,
                    sqrtPriceLimitX96: 0
                })
            );
        }
    }

    /**
     * @dev Buy WETH from USDT across up to three pools.
     *      Each pool receives exactly amounts[i] WETH (exactOutputSingle).
     *      amountInMaximum = current USDT balance; reverts if balance insufficient.
     */
    function _buyWethAcrossPools(
        uint256[3] memory amounts,
        uint256 deadline
    ) internal {
        uint24[3] memory fees = [FEE_0, FEE_1, FEE_2];
        for (uint256 i; i < 3; ++i) {
            if (amounts[i] == 0) continue;
            swapRouter.exactOutputSingle(
                ISwapRouter.ExactOutputSingleParams({
                    tokenIn:          address(USDT),
                    tokenOut:         address(WETH),
                    fee:              fees[i],
                    recipient:        address(this),
                    deadline:         deadline,
                    amountOut:        amounts[i],
                    amountInMaximum:  USDT.balanceOf(address(this)),
                    sqrtPriceLimitX96: 0
                })
            );
        }
    }

    // ── Approval helper ──────────────────────────────────────────────────────────

    function _ensureApproved(address token, address spender) internal {
        if (!_approved[token][spender]) {
            _maxApprove(token, spender);
        }
    }

    function _maxApprove(address token, address spender) internal {
        _safeTokenCall(
            token,
            abi.encodeWithSelector(IERC20.approve.selector, spender, type(uint256).max)
        );
        _approved[token][spender] = true;
    }

    function _safeTokenCall(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length != 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }

    // ── Owner operations ─────────────────────────────────────────────────────────

    /// @notice Withdraw all balance of `token` to owner.
    function withdraw(address token) external onlyOwner {
        uint256 bal = IERC20(token).balanceOf(address(this));
        if (bal > 0) {
            _safeTokenCall(token, abi.encodeWithSelector(IERC20.transfer.selector, owner, bal));
        }
    }

    /// @notice Withdraw any ETH accidentally sent to the contract.
    function withdrawETH() external onlyOwner {
        (bool ok,) = payable(owner).call{value: address(this).balance}("");
        if (!ok) revert ETHTransferFailed();
    }

    receive() external payable {}
}
