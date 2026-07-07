// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IMorphoBlue, IMorphoFlashLoanCallback} from "./interfaces/IMorphoBlue.sol";
import {IUniswapV3Pool} from "./interfaces/IUniswapV3Pool.sol";
import {IUniswapV3SwapCallback} from "./interfaces/IUniswapV3Callback.sol";

/**
 * @title MorphoNativeUniV3WethUsdcArb
 * @notice Dedicated WETH/USDC executor:
 *         Morpho flash liquidity -> Native firm quote -> Uniswap V3 pool split.
 *
 * Directions:
 *   0: borrow WETH -> Native WETH to USDC -> UniV3 USDC to WETH -> repay WETH
 *   1: borrow USDC -> Native USDC to WETH -> UniV3 WETH to USDC -> repay USDC
 *
 * This contract is intentionally separate from callback router, multi-leg, and
 * aggregator strategies.
 */
contract MorphoNativeUniV3WethUsdcArb is IMorphoFlashLoanCallback, IUniswapV3SwapCallback {
    uint8 private constant DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI = 0;
    uint8 private constant DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI = 1;

    address public immutable owner;
    IMorphoBlue public immutable morpho;
    IERC20 public immutable WETH;
    IERC20 public immutable USDC;

    mapping(address router => bool) public allowedNativeRouter;
    mapping(address pool => bool) public allowedUniPool;

    bool public paused;
    bool private _locked;
    address private _activePool;

    struct UniV3Leg {
        address pool;
        bool zeroForOne;
        int256 amountSpecified;
        uint160 sqrtPriceLimitX96;
    }

    struct ExecuteParams {
        uint8 direction;
        uint256 flashAmount;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
        uint256 minNativeAmountOut;
        UniV3Leg[] uniLegs;
        uint256 minUniAmountOut;
        uint256 minProfit;
        uint256 deadline;
        uint256 coinbaseBribeWei;
    }

    struct CallbackData {
        address pool;
        address token0;
        address token1;
    }

    event NativeRouterSet(address indexed router, bool allowed);
    event UniPoolSet(address indexed pool, bool allowed);
    event PausedSet(bool paused);
    event MorphoNativeUniV3ArbExecuted(
        uint8 indexed direction,
        address indexed flashToken,
        uint256 flashAmount,
        uint256 uniLegCount,
        uint256 profit,
        uint256 coinbaseBribeWei
    );

    error Unauthorized();
    error Reentrant();
    error Paused();
    error InvalidCaller();
    error InvalidDirection();
    error InvalidRouter();
    error InvalidPool();
    error InvalidValue(uint256 expected, uint256 actual);
    error InvalidAmountSpecified();
    error Expired();
    error NativeCallFailed();
    error InsufficientNativeOutput(uint256 actual, uint256 minimum);
    error InsufficientUniOutput(uint256 actual, uint256 minimum);
    error InsufficientProfit(uint256 actual, uint256 minimum);
    error TokenCallFailed(address token, bytes data);
    error CoinbaseBribeFailed();
    error ETHTransferFailed();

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

    constructor(address _morpho, address _weth, address _usdc) {
        owner = msg.sender;
        morpho = IMorphoBlue(_morpho);
        WETH = IERC20(_weth);
        USDC = IERC20(_usdc);
    }

    receive() external payable {}

    function setNativeRouter(address router, bool allowed) external onlyOwner {
        allowedNativeRouter[router] = allowed;
        emit NativeRouterSet(router, allowed);
    }

    function setUniPool(address pool, bool allowed) external onlyOwner {
        allowedUniPool[pool] = allowed;
        emit UniPoolSet(pool, allowed);
    }

    function setPaused(bool value) external onlyOwner {
        paused = value;
        emit PausedSet(value);
    }

    function executeArb(ExecuteParams calldata p) external payable onlyOwner nonReentrant {
        if (paused) revert Paused();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();
        if (!allowedNativeRouter[p.nativeRouter]) revert InvalidRouter();
        if (p.direction > DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI) revert InvalidDirection();
        if (p.uniLegs.length == 0) revert InvalidPool();

        for (uint256 i = 0; i < p.uniLegs.length; i++) {
            if (!allowedUniPool[p.uniLegs[i].pool]) revert InvalidPool();
            if (p.uniLegs[i].amountSpecified <= 0) revert InvalidAmountSpecified();
        }

        uint256 expectedValue = p.nativeValue + p.coinbaseBribeWei;
        if (msg.value != expectedValue) revert InvalidValue(expectedValue, msg.value);

        morpho.flashLoan(_flashToken(p.direction), p.flashAmount, abi.encode(p));

        if (p.coinbaseBribeWei > 0) {
            (bool ok,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!ok) revert CoinbaseBribeFailed();
        }
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        if (msg.sender != address(morpho)) revert InvalidCaller();

        ExecuteParams memory p = abi.decode(data, (ExecuteParams));
        if (assets != p.flashAmount) revert InsufficientProfit(assets, p.flashAmount);

        if (p.direction == DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI) {
            _runBorrowWethPath(p, assets);
        } else if (p.direction == DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI) {
            _runBorrowUsdcPath(p, assets);
        } else {
            revert InvalidDirection();
        }
    }

    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata data
    ) external override {
        if (!_locked || msg.sender != _activePool) revert InvalidCaller();

        CallbackData memory p = abi.decode(data, (CallbackData));
        if (msg.sender != p.pool) revert InvalidCaller();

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

    function _runBorrowWethPath(ExecuteParams memory p, uint256 assets) internal {
        uint256 wethBuffer = _bufferBalance(WETH, assets);

        uint256 nativeOut = _callNativeExactIn(
            address(WETH),
            p.nativeRouter,
            p.nativeValue,
            p.nativeData,
            assets,
            USDC
        );
        if (nativeOut < p.minNativeAmountOut) {
            revert InsufficientNativeOutput(nativeOut, p.minNativeAmountOut);
        }

        uint256 uniOut = _executeUniLegs(WETH, p.uniLegs);
        if (uniOut < p.minUniAmountOut) revert InsufficientUniOutput(uniOut, p.minUniAmountOut);

        uint256 profit = _checkedProfit(WETH, wethBuffer, assets, p.minProfit);
        _approveExact(address(WETH), address(morpho), assets);
        emit MorphoNativeUniV3ArbExecuted(
            p.direction,
            address(WETH),
            assets,
            p.uniLegs.length,
            profit,
            p.coinbaseBribeWei
        );
    }

    function _runBorrowUsdcPath(ExecuteParams memory p, uint256 assets) internal {
        uint256 usdcBuffer = _bufferBalance(USDC, assets);

        uint256 nativeOut = _callNativeExactIn(
            address(USDC),
            p.nativeRouter,
            p.nativeValue,
            p.nativeData,
            assets,
            WETH
        );
        if (nativeOut < p.minNativeAmountOut) {
            revert InsufficientNativeOutput(nativeOut, p.minNativeAmountOut);
        }

        uint256 uniOut = _executeUniLegs(USDC, p.uniLegs);
        if (uniOut < p.minUniAmountOut) revert InsufficientUniOutput(uniOut, p.minUniAmountOut);

        uint256 profit = _checkedProfit(USDC, usdcBuffer, assets, p.minProfit);
        _approveExact(address(USDC), address(morpho), assets);
        emit MorphoNativeUniV3ArbExecuted(
            p.direction,
            address(USDC),
            assets,
            p.uniLegs.length,
            profit,
            p.coinbaseBribeWei
        );
    }

    function _callNativeExactIn(
        address tokenIn,
        address router,
        uint256 value,
        bytes memory data,
        uint256 amountIn,
        IERC20 tokenOut
    ) internal returns (uint256 amountOut) {
        uint256 beforeOut = tokenOut.balanceOf(address(this));
        _approveExact(tokenIn, router, amountIn);
        (bool ok,) = router.call{value: value}(data);
        _approveExact(tokenIn, router, 0);
        if (!ok) revert NativeCallFailed();
        uint256 afterOut = tokenOut.balanceOf(address(this));
        amountOut = afterOut > beforeOut ? afterOut - beforeOut : 0;
    }

    function _executeUniLegs(
        IERC20 outputToken,
        UniV3Leg[] memory legs
    ) internal returns (uint256 amountOut) {
        uint256 beforeOut = outputToken.balanceOf(address(this));

        for (uint256 i = 0; i < legs.length; i++) {
            UniV3Leg memory leg = legs[i];
            if (!allowedUniPool[leg.pool]) revert InvalidPool();
            if (leg.amountSpecified <= 0) revert InvalidAmountSpecified();

            address token0 = IUniswapV3Pool(leg.pool).token0();
            address token1 = IUniswapV3Pool(leg.pool).token1();
            if (!_isWethUsdcPool(token0, token1)) revert InvalidPool();
            address uniOutputToken = leg.zeroForOne ? token1 : token0;
            if (uniOutputToken != address(outputToken)) revert InvalidPool();

            _activePool = leg.pool;
            IUniswapV3Pool(leg.pool).swap(
                address(this),
                leg.zeroForOne,
                leg.amountSpecified,
                leg.sqrtPriceLimitX96,
                abi.encode(CallbackData({pool: leg.pool, token0: token0, token1: token1}))
            );
        }
        _activePool = address(0);

        uint256 afterOut = outputToken.balanceOf(address(this));
        amountOut = afterOut > beforeOut ? afterOut - beforeOut : 0;
    }

    function _bufferBalance(IERC20 token, uint256 borrowed) internal view returns (uint256) {
        uint256 balance = token.balanceOf(address(this));
        return balance >= borrowed ? balance - borrowed : 0;
    }

    function _checkedProfit(
        IERC20 token,
        uint256 buffer,
        uint256 borrowed,
        uint256 minProfit
    ) internal view returns (uint256 profit) {
        uint256 balance = token.balanceOf(address(this));
        uint256 baseline = buffer + borrowed;
        profit = balance > baseline ? balance - baseline : 0;
        if (profit < minProfit) revert InsufficientProfit(profit, minProfit);
    }

    function _isWethUsdcPool(address token0, address token1) internal view returns (bool) {
        address weth = address(WETH);
        address usdc = address(USDC);
        return (token0 == weth && token1 == usdc) || (token0 == usdc && token1 == weth);
    }

    function _flashToken(uint8 direction) internal view returns (address) {
        if (direction == DIR_BORROW_WETH_SELL_NATIVE_BUY_UNI) return address(WETH);
        if (direction == DIR_BORROW_USDC_BUY_NATIVE_SELL_UNI) return address(USDC);
        revert InvalidDirection();
    }

    function rescueToken(address token, address to, uint256 amount) external onlyOwner {
        _safeTokenCall(token, abi.encodeWithSelector(IERC20.transfer.selector, to, amount));
    }

    function rescueETH(address to, uint256 amount) external onlyOwner {
        (bool ok,) = payable(to).call{value: amount}("");
        if (!ok) revert ETHTransferFailed();
    }

    function _approveExact(address token, address spender, uint256 amount) internal {
        _safeTokenCall(token, abi.encodeWithSelector(IERC20.approve.selector, spender, 0));
        if (amount > 0) {
            _safeTokenCall(token, abi.encodeWithSelector(IERC20.approve.selector, spender, amount));
        }
    }

    function _safeTokenCall(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length > 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }
}
