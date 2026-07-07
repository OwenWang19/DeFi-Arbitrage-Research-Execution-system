// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IUniswapV3Pool} from "./interfaces/IUniswapV3Pool.sol";
import {IUniswapV3SwapCallback} from "./interfaces/IUniswapV3Callback.sol";

interface ICurve3Pool {
    function exchange(int128 i, int128 j, uint256 dx, uint256 minDy) external returns (uint256);
}

/**
 * @title NativeCurveRouterCallbackArb
 * @notice Native/Uniswap V3 callback executor with Curve quote-token alignment.
 *
 * Supported direction:
 *   Native final quote token -> WETH, then exact-input WETH -> quote token
 *   across Uniswap V3 pools. Pools may output either finalQuoteToken or
 *   oppositeQuoteToken. After all Uniswap legs complete, the contract converts
 *   the newly received oppositeQuoteToken through Curve 3pool into finalQuoteToken
 *   and checks finalQuoteToken profit.
 *
 * Each Uniswap leg still has its own Native firm quote because every pool.swap
 * calls back synchronously before later legs can run.
 */
contract NativeCurveRouterCallbackArb is IUniswapV3SwapCallback {
    address public immutable owner;
    IERC20 public immutable WETH;

    mapping(address token => mapping(address spender => bool)) private _approved;

    bool private _locked;
    address private _activePool;

    struct UniV3Leg {
        address pool;
        bool zeroForOne;
        int256 amountSpecified;
        uint160 sqrtPriceLimitX96;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
    }

    struct CurveLeg {
        address pool;
        address tokenIn;
        address tokenOut;
        int128 i;
        int128 j;
        uint256 minDy;
    }

    struct ExecuteCurveRouterParams {
        address finalQuoteToken;
        address oppositeQuoteToken;
        UniV3Leg[] legs;
        CurveLeg curve;
        uint256 minProfit;
        uint256 deadline;
        uint256 coinbaseBribeWei;
    }

    struct CallbackData {
        address pool;
        address token0;
        address token1;
        address finalQuoteToken;
        address oppositeQuoteToken;
        address poolQuoteToken;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
    }

    event CurveRouterCallbackArbExecuted(
        address indexed finalQuoteToken,
        address indexed oppositeQuoteToken,
        uint256 legCount,
        uint256 oppositeConverted,
        uint256 profit
    );

    error Unauthorized();
    error Reentrant();
    error InvalidPool();
    error InvalidLeg();
    error InvalidCurve();
    error InvalidCallback();
    error InvalidAmountSpecified();
    error Expired();
    error InvalidETHValue(uint256 expected, uint256 actual);
    error NativeCallFailed();
    error TokenCallFailed(address token, bytes data);
    error InsufficientProfit(uint256 actual, uint256 minimum);
    error ETHTransferFailed();
    error CoinbaseBribeFailed();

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

    constructor(address _weth) {
        owner = msg.sender;
        WETH = IERC20(_weth);
    }

    function executeCurveRouterCallbackArb(
        ExecuteCurveRouterParams calldata p
    ) external payable onlyOwner nonReentrant {
        if (
            p.finalQuoteToken == address(0)
                || p.oppositeQuoteToken == address(0)
                || p.finalQuoteToken == p.oppositeQuoteToken
                || p.legs.length == 0
        ) revert InvalidLeg();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();

        uint256 expectedValue = p.coinbaseBribeWei;
        for (uint256 i = 0; i < p.legs.length; i++) {
            expectedValue += p.legs[i].nativeValue;
        }
        if (msg.value != expectedValue) revert InvalidETHValue(expectedValue, msg.value);

        uint256 beforeFinal = IERC20(p.finalQuoteToken).balanceOf(address(this));
        uint256 beforeOpposite = IERC20(p.oppositeQuoteToken).balanceOf(address(this));

        for (uint256 i = 0; i < p.legs.length; i++) {
            _executeLeg(p.finalQuoteToken, p.oppositeQuoteToken, p.legs[i]);
        }
        _activePool = address(0);

        uint256 oppositeDelta = _newBalanceDelta(p.oppositeQuoteToken, beforeOpposite);
        uint256 converted = 0;
        if (oppositeDelta > 0) {
            converted = _exchangeCurve(
                p.curve,
                p.oppositeQuoteToken,
                p.finalQuoteToken,
                oppositeDelta
            );
        }

        uint256 afterFinal = IERC20(p.finalQuoteToken).balanceOf(address(this));
        uint256 profit = afterFinal > beforeFinal ? afterFinal - beforeFinal : 0;
        if (profit < p.minProfit) revert InsufficientProfit(profit, p.minProfit);

        if (p.coinbaseBribeWei > 0) {
            (bool bribeOk,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!bribeOk) revert CoinbaseBribeFailed();
        }

        emit CurveRouterCallbackArbExecuted(
            p.finalQuoteToken,
            p.oppositeQuoteToken,
            p.legs.length,
            converted,
            profit
        );
    }

    function _executeLeg(
        address finalQuoteToken,
        address oppositeQuoteToken,
        UniV3Leg calldata leg
    ) internal {
        if (leg.pool == address(0) || leg.nativeRouter == address(0)) revert InvalidPool();
        if (leg.amountSpecified <= 0) revert InvalidAmountSpecified();

        address token0 = IUniswapV3Pool(leg.pool).token0();
        address token1 = IUniswapV3Pool(leg.pool).token1();
        if (!_isSupportedPool(token0, token1, finalQuoteToken, oppositeQuoteToken)) {
            revert InvalidLeg();
        }

        address wethAddress = address(WETH);
        bool expectedZeroForOne = token0 == wethAddress;
        if (leg.zeroForOne != expectedZeroForOne) revert InvalidLeg();
        address poolQuoteToken = token0 == wethAddress ? token1 : token0;

        _activePool = leg.pool;
        IUniswapV3Pool(leg.pool).swap(
            address(this),
            leg.zeroForOne,
            leg.amountSpecified,
            leg.sqrtPriceLimitX96,
            abi.encode(CallbackData({
                pool: leg.pool,
                token0: token0,
                token1: token1,
                finalQuoteToken: finalQuoteToken,
                oppositeQuoteToken: oppositeQuoteToken,
                poolQuoteToken: poolQuoteToken,
                nativeRouter: leg.nativeRouter,
                nativeData: leg.nativeData,
                nativeValue: leg.nativeValue
            }))
        );
    }

    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata data
    ) external override {
        if (!_locked || msg.sender != _activePool) revert InvalidCallback();

        CallbackData memory p = abi.decode(data, (CallbackData));
        if (msg.sender != p.pool) revert InvalidCallback();

        uint256 wethOwed = _wethOwed(p.token0, p.token1, amount0Delta, amount1Delta);
        if (wethOwed == 0) revert InvalidCallback();

        if (p.poolQuoteToken != p.finalQuoteToken && p.poolQuoteToken != p.oppositeQuoteToken) {
            revert InvalidCallback();
        }
        _ensureApproved(p.poolQuoteToken, p.nativeRouter);

        (bool ok,) = p.nativeRouter.call{value: p.nativeValue}(p.nativeData);
        if (!ok) revert NativeCallFailed();

        _safeTokenCall(
            address(WETH),
            abi.encodeWithSelector(IERC20.transfer.selector, msg.sender, wethOwed)
        );
    }

    function _exchangeCurve(
        CurveLeg calldata curve,
        address expectedTokenIn,
        address expectedTokenOut,
        uint256 amountIn
    ) internal returns (uint256) {
        if (
            curve.pool == address(0)
                || curve.tokenIn != expectedTokenIn
                || curve.tokenOut != expectedTokenOut
        ) revert InvalidCurve();

        _ensureApproved(curve.tokenIn, curve.pool);
        uint256 beforeOut = IERC20(curve.tokenOut).balanceOf(address(this));
        ICurve3Pool(curve.pool).exchange(curve.i, curve.j, amountIn, curve.minDy);
        uint256 afterOut = IERC20(curve.tokenOut).balanceOf(address(this));
        return afterOut > beforeOut ? afterOut - beforeOut : 0;
    }

    function _newBalanceDelta(address token, uint256 beforeBal) internal view returns (uint256) {
        uint256 afterBal = IERC20(token).balanceOf(address(this));
        return afterBal > beforeBal ? afterBal - beforeBal : 0;
    }

    function _wethOwed(
        address token0,
        address token1,
        int256 amount0Delta,
        int256 amount1Delta
    ) internal view returns (uint256) {
        address wethAddress = address(WETH);
        if (amount0Delta > 0 && token0 == wethAddress) return uint256(amount0Delta);
        if (amount1Delta > 0 && token1 == wethAddress) return uint256(amount1Delta);
        return 0;
    }

    function _isSupportedPool(
        address token0,
        address token1,
        address finalQuoteToken,
        address oppositeQuoteToken
    ) internal view returns (bool) {
        address wethAddress = address(WETH);
        return (
            (token0 == wethAddress && (token1 == finalQuoteToken || token1 == oppositeQuoteToken))
                || (token1 == wethAddress && (token0 == finalQuoteToken || token0 == oppositeQuoteToken))
        );
    }

    function _ensureApproved(address token, address spender) internal {
        if (!_approved[token][spender]) {
            _safeTokenCall(
                token,
                abi.encodeWithSelector(IERC20.approve.selector, spender, type(uint256).max)
            );
            _approved[token][spender] = true;
        }
    }

    function _safeTokenCall(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length != 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }

    function withdraw(address token) external onlyOwner {
        uint256 bal = IERC20(token).balanceOf(address(this));
        if (bal > 0) {
            _safeTokenCall(token, abi.encodeWithSelector(IERC20.transfer.selector, owner, bal));
        }
    }

    function withdrawETH() external onlyOwner {
        (bool ok,) = payable(owner).call{value: address(this).balance}("");
        if (!ok) revert ETHTransferFailed();
    }

    receive() external payable {}
}
