// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IUniswapV3Pool} from "./interfaces/IUniswapV3Pool.sol";
import {IUniswapV3SwapCallback} from "./interfaces/IUniswapV3Callback.sol";

/**
 * @title NativeUniCallbackArb
 * @notice Native RFQ vs Uniswap V3 arbitrage using direct pool.swap callbacks.
 *
 * This contract is intentionally separate from ArbitrageBot:
 *   - ArbitrageBot keeps the Aave flash-loan execution path.
 *   - NativeUniCallbackArb uses one Uniswap V3 pool as the temporary funding source.
 *、
 
 * High-level execution model:
 *   1. Off-chain code finds one candidate pool and direction.
 *   2. Off-chain code obtains a Native firm quote for this contract as taker.
 *   3. The owner calls executeCallbackArb with the selected Uniswap pool,
 *      pool.swap parameters, Native router calldata, expected profit token,
 *      minProfit, and optional coinbase bribe.
 *   4. This contract calls Uniswap V3 pool.swap.
 *   5. The pool immediately calls uniswapV3SwapCallback before the swap can
 *      finish. Inside the callback this contract executes the Native router
 *      calldata, receives the asset needed to repay Uniswap, and transfers the
 *      owed token amount back to the pool.
 *   6. After pool.swap returns, this contract checks realized profit by
 *      comparing profitToken balance before and after the swap.
 *
 * The contract is token-generic at execution time. The constructor stores WETH
 * and USDT for historical compatibility, but executeCallbackArb receives
 * nativeTokenIn and profitToken per call, so the same deployment can execute
 * WETH/USDT and WETH/USDC callback opportunities.
 */
contract NativeUniCallbackArb is IUniswapV3SwapCallback {
    /// @notice Only this address can execute arbitrages and withdraw balances.
    address public immutable owner;

    /// @notice Canonical WETH token address used by the strategy family.
    IERC20 public immutable WETH;

    /// @notice Historical stable quote token used by the original WETH/USDT path.
    /// @dev Execution does not require profitToken to equal this address.
    IERC20 public immutable USDT;

    /// @dev Tracks whether token approval has already been granted to a router.
    ///      Native firm quote routers can vary, so approvals are cached by
    ///      token/spender pair and set lazily only when first needed.
    mapping(address token => mapping(address spender => bool)) private _approved;

    /// @dev Simple reentrancy guard. It also marks that a callback is expected.
    bool private _locked;

    /// @dev Pool currently allowed to call uniswapV3SwapCallback.
    ///      This prevents arbitrary contracts from directly calling the callback.
    address private _activePool;

    /**
     * @notice Data passed through Uniswap pool.swap into uniswapV3SwapCallback.
     * @dev Uniswap only gives the callback amount deltas and opaque bytes.
     *      Everything needed to execute the Native leg and repay the pool must
     *      be encoded here before pool.swap is called.
     */
    struct CallbackData {
        /// @notice The Uniswap V3 pool that initiated this swap.
        address pool;

        /// @notice Pool token0 cached before callback; used for repayment.
        address token0;

        /// @notice Pool token1 cached before callback; used for repayment.
        address token1;

        /// @notice Native router target returned by the firm quote.
        address nativeRouter;

        /// @notice Token that Native router will pull from this contract.
        /// @dev For buy_native_sell_uni this is usually quote token.
        ///      For buy_uni_sell_native this is usually WETH.
        address nativeTokenIn;

        /// @notice Native router calldata returned by the firm quote.
        bytes nativeData;

        /// @notice ETH value forwarded to Native router, if the quote requires it.
        uint256 nativeValue;
    }

    /**
     * @notice User-supplied execution parameters for one arbitrage attempt.
     * @dev The off-chain bot calculates every field from the current market
     *      snapshot and firm quote. The contract deliberately does not price
     *      the opportunity; it only executes and enforces minProfit.
     */
    struct ExecuteParams {
        /// @notice Selected Uniswap V3 pool for the temporary callback liquidity.
        address pool;

        /// @notice Direction flag passed directly to Uniswap V3 pool.swap.
        /// @dev Meaning is pool-token-order dependent:
        ///      true swaps token0 for token1; false swaps token1 for token0.
        bool zeroForOne;

        /// @notice Amount parameter passed directly to pool.swap.
        /// @dev Positive means exact-input. Negative means exact-output.
        ///      The off-chain code chooses this based on which leg must be exact.
        int256 amountSpecified;

        /// @notice Uniswap V3 price limit passed directly to pool.swap.
        /// @dev Used as slippage protection. If the pool price would cross the
        ///      limit, pool.swap reverts instead of executing at a worse price.
        uint160 sqrtPriceLimitX96;

        /// @notice Native router calldata from the firm quote response.
        bytes nativeData;

        /// @notice Native router target from the firm quote response.
        address nativeRouter;

        /// @notice Token approved to and pulled by the Native router.
        address nativeTokenIn;

        /// @notice Token in which this contract measures realized profit.
        /// @dev USDT for WETH/USDT, USDC for WETH/USDC, etc.
        address profitToken;

        /// @notice Minimum acceptable realized profit in raw profitToken units.
        /// @dev If actual balance increase is less than this, the whole tx reverts.
        uint256 minProfit;

        /// @notice Optional deadline. Zero disables deadline check.
        uint256 deadline;

        /// @notice ETH value forwarded to Native router.
        uint256 nativeValue;

        /// @notice ETH paid to block.coinbase after profit check.
        /// @dev msg.value must equal nativeValue + coinbaseBribeWei.
        uint256 coinbaseBribeWei;
    }

    /// @notice Emitted after a successful callback arbitrage and profit check.
    event CallbackArbExecuted(
        address indexed pool,
        bool zeroForOne,
        int256 amountSpecified,
        address indexed profitToken,
        uint256 profit
    );

    error Unauthorized();                         // caller is not owner
    error Reentrant();                            // nonReentrant guard already locked
    error InvalidPool();                          // missing pool or Native router
    error InvalidCallback();                      // callback caller is not active pool
    error InvalidAmountSpecified();               // zero swap amount is meaningless
    error Expired();                              // off-chain quote/deadline expired
    error InvalidETHValue(uint256 expected, uint256 actual); // msg.value mismatch
    error NativeCallFailed();                     // Native router calldata reverted
    error TokenCallFailed(address token, bytes data); // ERC20 call failed/returned false
    error InsufficientProfit(uint256 actual, uint256 minimum); // minProfit guard failed
    error ETHTransferFailed();                    // owner ETH withdraw failed
    error CoinbaseBribeFailed();                  // block.coinbase ETH transfer failed

    /// @dev Restricts operational functions to the wallet that deployed the contract.
    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    /// @dev Prevents nested executeCallbackArb calls and marks callback window.
    modifier nonReentrant() {
        if (_locked) revert Reentrant();
        _locked = true;
        _;
        _locked = false;
    }

    constructor(address _weth, address _usdt) {
        owner = msg.sender;
        WETH = IERC20(_weth);
        USDT = IERC20(_usdt);
    }

    /**
     * @notice Execute one callback-funded Native/Uniswap arbitrage.
     * @dev `amountSpecified` is passed directly to Uniswap V3 pool.swap.
     *      Positive values use exact-input. Negative values use exact-output,
     *      which is useful when the Native leg requires an exact WETH input.
     *
     * Important safety properties:
     *   - onlyOwner prevents public callers from using balances/approvals.
     *   - nonReentrant allows exactly one expected Uniswap callback.
     *   - _activePool pins the only pool allowed to call the callback.
     *   - msg.value must exactly fund Native ETH value plus coinbase bribe.
     *   - minProfit checks realized balance delta after Uniswap is repaid.
     *
     * @param p Fully-specified execution parameters prepared off-chain.
     */
    function executeCallbackArb(ExecuteParams calldata p) external payable onlyOwner nonReentrant {
        // Basic input validation. The pool and Native router are the two
        // external contracts that will be called during this execution.
        if (p.pool == address(0) || p.nativeRouter == address(0)) revert InvalidPool();
        if (p.amountSpecified == 0) revert InvalidAmountSpecified();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();

        // The contract only accepts the exact ETH amount needed for this run.
        // Extra ETH is rejected so accidental overpayment cannot be stranded.
        uint256 expectedValue = p.nativeValue + p.coinbaseBribeWei;
        if (msg.value != expectedValue) revert InvalidETHValue(expectedValue, msg.value);

        // Profit is measured as the increase in profitToken balance across the
        // entire pool.swap call, including callback execution and pool repayment.
        uint256 beforeBal = IERC20(p.profitToken).balanceOf(address(this));

        // Open the callback window for exactly this pool, then call pool.swap.
        // During pool.swap, Uniswap synchronously calls uniswapV3SwapCallback.
        _activePool = p.pool;
        IUniswapV3Pool(p.pool).swap(
            address(this),
            p.zeroForOne,
            p.amountSpecified,
            p.sqrtPriceLimitX96,
            abi.encode(CallbackData({
                pool: p.pool,
                token0: IUniswapV3Pool(p.pool).token0(),
                token1: IUniswapV3Pool(p.pool).token1(),
                nativeRouter: p.nativeRouter,
                nativeTokenIn: p.nativeTokenIn,
                nativeData: p.nativeData,
                nativeValue: p.nativeValue
            }))
        );
        _activePool = address(0);

        // If Uniswap was repaid but the remaining profit is too small, revert
        // the whole transaction. In a bundle, builders should avoid including
        // reverting transactions after successful simulation.
        uint256 afterBal = IERC20(p.profitToken).balanceOf(address(this));
        uint256 profit = afterBal > beforeBal ? afterBal - beforeBal : 0;
        if (profit < p.minProfit) revert InsufficientProfit(profit, p.minProfit);

        // Pay explicit ETH bribe after the profit check. This keeps bribe
        // payment tied to successful arbitrage execution.
        if (p.coinbaseBribeWei > 0) {
            (bool bribeOk,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!bribeOk) revert CoinbaseBribeFailed();
        }

        emit CallbackArbExecuted(p.pool, p.zeroForOne, p.amountSpecified, p.profitToken, profit);
    }

    /**
     * @notice Uniswap V3 pool callback. Called only during executeCallbackArb.
     * @dev Runs the Native RFQ leg first, then repays whichever token delta is positive.
     *
     * Uniswap V3 callback convention:
     *   - amount0Delta > 0 means this contract owes token0 to the pool.
     *   - amount1Delta > 0 means this contract owes token1 to the pool.
     *   - Negative deltas are amounts the pool sent to this contract.
     *
     * The Native leg is executed before repayment so that the received token can
     * be used to pay the positive delta owed to the pool.
     *
     * @param amount0Delta Token0 delta from pool perspective.
     * @param amount1Delta Token1 delta from pool perspective.
     * @param data Encoded CallbackData supplied to pool.swap.
     */
    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata data
    ) external override {
        // Reject direct calls and callbacks from any pool except the one
        // currently inside executeCallbackArb.
        if (!_locked || msg.sender != _activePool) revert InvalidCallback();
        CallbackData memory p = abi.decode(data, (CallbackData));
        if (msg.sender != p.pool) revert InvalidCallback();

        // Native router needs allowance to pull nativeTokenIn from this contract.
        // Approval is cached so repeated quotes using the same router are cheaper.
        _ensureApproved(p.nativeTokenIn, p.nativeRouter);

        // Execute the exact Native firm quote calldata. If this reverts, the
        // whole Uniswap swap reverts and no pool repayment/profit transfer occurs.
        (bool ok,) = p.nativeRouter.call{value: p.nativeValue}(p.nativeData);
        if (!ok) revert NativeCallFailed();

        // Repay the pool token deltas requested by Uniswap.
        if (amount0Delta > 0) {
            _safeTokenCall(
                p.token0,
                abi.encodeWithSelector(IERC20.transfer.selector, msg.sender, uint256(amount0Delta))
            );
        }
        if (amount1Delta > 0) {
            _safeTokenCall(
                p.token1,
                abi.encodeWithSelector(IERC20.transfer.selector, msg.sender, uint256(amount1Delta))
            );
        }
    }

    /// @dev Lazily approve spender to spend token if this pair was not approved before.
    function _ensureApproved(address token, address spender) internal {
        if (!_approved[token][spender]) {
            _safeTokenCall(
                token,
                abi.encodeWithSelector(IERC20.approve.selector, spender, type(uint256).max)
            );
            _approved[token][spender] = true;
        }
    }

    /// @dev ERC20 helper that supports both standard bool-returning tokens and
    ///      non-standard tokens that return no data.
    function _safeTokenCall(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length != 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }

    /// @notice Withdraw all balance of `token` to owner.
    /// @dev Profits stay in this contract until withdrawn. Call separately for
    ///      each possible profit token, e.g. USDT and USDC.
    function withdraw(address token) external onlyOwner {
        uint256 bal = IERC20(token).balanceOf(address(this));
        if (bal > 0) {
            _safeTokenCall(token, abi.encodeWithSelector(IERC20.transfer.selector, owner, bal));
        }
    }

    /// @notice Withdraw any ETH accidentally left on the contract.
    function withdrawETH() external onlyOwner {
        (bool ok,) = payable(owner).call{value: address(this).balance}("");
        if (!ok) revert ETHTransferFailed();
    }

    /// @notice Allows contract to receive ETH for Native value forwarding or bribe funding.
    receive() external payable {}
}
