// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IUniswapV3Pool} from "./interfaces/IUniswapV3Pool.sol";
import {IUniswapV3SwapCallback} from "./interfaces/IUniswapV3Callback.sol";

/**
 * @title NativeRouterCallbackArb
 * @notice First router-style Native/Uniswap V3 callback executor.
 *
 * Version 1 intentionally supports only one direction:
 *   Native quote token -> WETH, then exact-input WETH -> quote token across
 *   multiple Uniswap V3 pools of the same quote token.
 *
 * Each Uniswap leg has its own Native firm quote. This is required because
 * each pool.swap triggers its own callback before later legs have produced
 * their quote-token output.
 */
contract NativeRouterCallbackArb is IUniswapV3SwapCallback {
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

    struct ExecuteRouterParams {
        address quoteToken;
        UniV3Leg[] legs;
        uint256 minProfit;
        uint256 deadline;
        uint256 coinbaseBribeWei;
    }

    struct CallbackData {
        address pool;
        address token0;
        address token1;
        address quoteToken;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
    }

    event RouterCallbackArbExecuted(
        address indexed quoteToken,
        uint256 legCount,
        uint256 profit
    );

    error Unauthorized();
    error Reentrant();
    error InvalidPool();
    error InvalidLeg();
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

    function executeRouterCallbackArb(
        ExecuteRouterParams calldata p
    ) external payable onlyOwner nonReentrant {
        if (p.quoteToken == address(0) || p.legs.length == 0) revert InvalidLeg();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();

        uint256 expectedValue = p.coinbaseBribeWei;
        for (uint256 i = 0; i < p.legs.length; i++) {
            expectedValue += p.legs[i].nativeValue;
        }
        if (msg.value != expectedValue) revert InvalidETHValue(expectedValue, msg.value);

        uint256 beforeBal = IERC20(p.quoteToken).balanceOf(address(this));

        for (uint256 i = 0; i < p.legs.length; i++) {
            _executeLeg(p.quoteToken, p.legs[i]);
        }
        _activePool = address(0);

        uint256 afterBal = IERC20(p.quoteToken).balanceOf(address(this));
        uint256 profit = afterBal > beforeBal ? afterBal - beforeBal : 0;
        if (profit < p.minProfit) revert InsufficientProfit(profit, p.minProfit);

        if (p.coinbaseBribeWei > 0) {
            (bool bribeOk,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!bribeOk) revert CoinbaseBribeFailed();
        }

        emit RouterCallbackArbExecuted(p.quoteToken, p.legs.length, profit);
    }

    function _executeLeg(address quoteToken, UniV3Leg calldata leg) internal {
        if (leg.pool == address(0) || leg.nativeRouter == address(0)) revert InvalidPool();
        if (leg.amountSpecified <= 0) revert InvalidAmountSpecified();

        address token0 = IUniswapV3Pool(leg.pool).token0();
        address token1 = IUniswapV3Pool(leg.pool).token1();
        if (!_isWethQuotePool(token0, token1, quoteToken)) revert InvalidLeg();

        address wethAddress = address(WETH);
        bool expectedZeroForOne = token0 == wethAddress;
        if (leg.zeroForOne != expectedZeroForOne) revert InvalidLeg();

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
                quoteToken: quoteToken,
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

        _ensureApproved(p.quoteToken, p.nativeRouter);

        (bool ok,) = p.nativeRouter.call{value: p.nativeValue}(p.nativeData);
        if (!ok) revert NativeCallFailed();

        _safeTokenCall(
            address(WETH),
            abi.encodeWithSelector(IERC20.transfer.selector, msg.sender, wethOwed)
        );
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

    function _isWethQuotePool(
        address token0,
        address token1,
        address quoteToken
    ) internal view returns (bool) {
        address wethAddress = address(WETH);
        return (
            (token0 == wethAddress && token1 == quoteToken) ||
            (token1 == wethAddress && token0 == quoteToken)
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
