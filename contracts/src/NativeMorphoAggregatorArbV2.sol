// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IMorphoBlue, IMorphoFlashLoanCallback} from "./interfaces/IMorphoBlue.sol";

/**
 * @title NativeMorphoAggregatorArbV2
 * @notice V2 adds separate aggregatorApprovalSpender support for providers
 *         such as OKX where ERC-20 allowance target differs from tx.to.
 */
contract NativeMorphoAggregatorArbV2 is IMorphoFlashLoanCallback {
    address public immutable owner;
    IMorphoBlue public immutable morpho;
    IERC20 public immutable USDC;
    IERC20 public immutable WETH;

    mapping(address router => bool) public allowedNativeRouter;
    mapping(address router => bool) public allowedAggregatorRouter;
    mapping(address spender => bool) public allowedAggregatorSpender;

    bool public paused;
    bool private _locked;

    struct ExecuteParams {
        uint256 flashAmount;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
        address aggregatorRouter;
        address aggregatorApprovalSpender;
        bytes aggregatorData;
        uint256 aggregatorValue;
        uint256 minProfit;
        uint256 deadline;
        uint256 nativeWethIn;
        uint256 minAggregatorWethOut;
        uint256 coinbaseBribeWei;
    }

    event NativeRouterSet(address indexed router, bool allowed);
    event AggregatorRouterSet(address indexed router, bool allowed);
    event AggregatorSpenderSet(address indexed spender, bool allowed);
    event PausedSet(bool paused);
    event AggregatorArbExecuted(uint256 flashAmount, uint256 profit, uint256 coinbaseBribeWei);

    error Unauthorized();
    error Reentrant();
    error Paused();
    error InvalidCaller();
    error InvalidRouter();
    error InvalidSpender();
    error InvalidValue(uint256 expected, uint256 actual);
    error Expired();
    error NativeCallFailed();
    error AggregatorCallFailed();
    error InsufficientWeth(uint256 actual, uint256 expected);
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

    constructor(address _morpho, address _usdc, address _weth) {
        owner = msg.sender;
        morpho = IMorphoBlue(_morpho);
        USDC = IERC20(_usdc);
        WETH = IERC20(_weth);
    }

    receive() external payable {}

    function setNativeRouter(address router, bool allowed) external onlyOwner {
        allowedNativeRouter[router] = allowed;
        emit NativeRouterSet(router, allowed);
    }

    function setAggregatorRouter(address router, bool allowed) external onlyOwner {
        allowedAggregatorRouter[router] = allowed;
        emit AggregatorRouterSet(router, allowed);
    }

    function setAggregatorSpender(address spender, bool allowed) external onlyOwner {
        allowedAggregatorSpender[spender] = allowed;
        emit AggregatorSpenderSet(spender, allowed);
    }

    function setPaused(bool value) external onlyOwner {
        paused = value;
        emit PausedSet(value);
    }

    function executeAggregatorArb(ExecuteParams calldata p)
        external
        payable
        onlyOwner
        nonReentrant
    {
        if (paused) revert Paused();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();
        if (!allowedNativeRouter[p.nativeRouter]) revert InvalidRouter();
        if (!allowedAggregatorRouter[p.aggregatorRouter]) revert InvalidRouter();
        if (!allowedAggregatorSpender[p.aggregatorApprovalSpender]) revert InvalidSpender();

        uint256 expectedValue = p.nativeValue + p.aggregatorValue + p.coinbaseBribeWei;
        if (msg.value != expectedValue) revert InvalidValue(expectedValue, msg.value);

        morpho.flashLoan(address(USDC), p.flashAmount, abi.encode(p));

        if (p.coinbaseBribeWei > 0) {
            (bool ok,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!ok) revert CoinbaseBribeFailed();
        }
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        if (msg.sender != address(morpho)) revert InvalidCaller();

        ExecuteParams memory p = abi.decode(data, (ExecuteParams));
        if (assets != p.flashAmount) revert InsufficientProfit(assets, p.flashAmount);

        uint256 usdcBefore = USDC.balanceOf(address(this));
        uint256 bufferBefore = usdcBefore >= assets ? usdcBefore - assets : 0;
        _executeAggregatorLeg(p);
        _executeNativeLeg(p);

        uint256 requiredBalance = bufferBefore + assets + p.minProfit;
        uint256 usdcAfter = USDC.balanceOf(address(this));
        if (usdcAfter < requiredBalance) {
            uint256 actualProfit = usdcAfter > bufferBefore + assets ? usdcAfter - bufferBefore - assets : 0;
            revert InsufficientProfit(actualProfit, p.minProfit);
        }

        _approveExact(address(USDC), address(morpho), assets);
        emit AggregatorArbExecuted(assets, usdcAfter - bufferBefore - assets, p.coinbaseBribeWei);
    }

    function _executeAggregatorLeg(ExecuteParams memory p) internal returns (uint256 wethBought) {
        uint256 wethBefore = WETH.balanceOf(address(this));
        _approveExact(address(USDC), p.aggregatorApprovalSpender, p.flashAmount);
        (bool aggOk,) = p.aggregatorRouter.call{value: p.aggregatorValue}(p.aggregatorData);
        _approveExact(address(USDC), p.aggregatorApprovalSpender, 0);
        if (!aggOk) revert AggregatorCallFailed();

        uint256 wethAfterAggregator = WETH.balanceOf(address(this));
        wethBought = wethAfterAggregator > wethBefore ? wethAfterAggregator - wethBefore : 0;
        if (wethBought < p.minAggregatorWethOut) {
            revert InsufficientWeth(wethBought, p.minAggregatorWethOut);
        }
        if (wethBought < p.nativeWethIn) {
            revert InsufficientWeth(wethBought, p.nativeWethIn);
        }
    }

    function _executeNativeLeg(ExecuteParams memory p) internal {
        _approveExact(address(WETH), p.nativeRouter, p.nativeWethIn);
        (bool nativeOk,) = p.nativeRouter.call{value: p.nativeValue}(p.nativeData);
        _approveExact(address(WETH), p.nativeRouter, 0);
        if (!nativeOk) revert NativeCallFailed();
    }

    function rescueToken(address token, address to, uint256 amount) external onlyOwner {
        _callToken(token, abi.encodeWithSelector(IERC20.transfer.selector, to, amount));
    }

    function rescueETH(address to, uint256 amount) external onlyOwner {
        (bool ok,) = payable(to).call{value: amount}("");
        if (!ok) revert ETHTransferFailed();
    }

    function _approveExact(address token, address spender, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(IERC20.approve.selector, spender, amount));
    }

    function _callToken(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length != 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }
}
