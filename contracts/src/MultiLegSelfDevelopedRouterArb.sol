// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IMorphoBlue, IMorphoFlashLoanCallback} from "./interfaces/IMorphoBlue.sol";
import {IUniswapV3Pool} from "./interfaces/IUniswapV3Pool.sol";
import {IUniswapV3SwapCallback} from "./interfaces/IUniswapV3Callback.sol";

interface ILitePsm {
    function buyGem(address usr, uint256 gemAmt) external;
}

/**
 * @title MultiLegSelfDevelopedRouterArb
 * @notice Dedicated self-developed router executor:
 *         Morpho USDC flash liquidity -> Native firm quote -> WETH split across
 *         direct UniV3 USDC/WETH legs and UniV3 DAI/WETH -> LitePSM DAI->USDC.
 */
contract MultiLegSelfDevelopedRouterArb is IMorphoFlashLoanCallback, IUniswapV3SwapCallback {
    uint8 public constant OUTPUT_USDC = 0;
    uint8 public constant OUTPUT_DAI = 1;

    address public owner;
    IMorphoBlue public immutable morpho;
    IERC20 public immutable WETH;
    IERC20 public immutable USDC;
    IERC20 public immutable DAI;
    ILitePsm public immutable LITE_PSM;

    mapping(address router => bool) public allowedNativeRouter;
    mapping(address pool => bool) public allowedUniPool;
    mapping(address executor => bool) public authorizedExecutor;

    bool public paused;
    bool private _locked;
    address private _activePool;

    struct UniV3Leg {
        address pool;
        bool zeroForOne;
        int256 amountSpecified;
        uint160 sqrtPriceLimitX96;
        uint8 outputToken;
        uint256 minAmountOut;
    }

    struct ExecuteParams {
        uint256 flashAmount;
        address nativeRouter;
        bytes nativeData;
        uint256 nativeValue;
        uint256 minNativeAmountOut;
        UniV3Leg[] uniLegs;
        uint256 psmGemAmount;
        uint256 psmMaxDaiIn;
        uint256 minPsmAmountOut;
        uint256 minTotalRouterUsdcOut;
        uint256 minProfitDelta;
        address profitReceiver;
        uint256 deadline;
        uint256 coinbaseBribeWei;
        uint256 maxCoinbaseBribeWei;
    }

    struct CallbackPayload {
        ExecuteParams params;
        uint256 startUsdc;
    }

    struct CallbackData {
        address pool;
        address token0;
        address token1;
    }

    event OwnerTransferred(address indexed oldOwner, address indexed newOwner);
    event AuthorizedExecutorSet(address indexed executor, bool allowed);
    event NativeRouterSet(address indexed router, bool allowed);
    event UniPoolSet(address indexed pool, bool allowed);
    event PausedSet(bool paused);
    event SelfDevelopedRouterArbExecuted(
        uint256 flashAmount,
        uint256 nativeWethOut,
        uint256 routerUsdcOut,
        uint256 profit,
        address indexed profitReceiver,
        uint256 coinbaseBribeWei
    );

    error Unauthorized();
    error Reentrant();
    error Paused();
    error InvalidCaller();
    error InvalidRouter();
    error InvalidPool();
    error InvalidReceiver();
    error InvalidOutputToken();
    error InvalidValue(uint256 expected, uint256 actual);
    error InvalidAmount();
    error Expired();
    error NativeCallFailed();
    error InsufficientNativeOutput(uint256 actual, uint256 minimum);
    error InsufficientLegOutput(address pool, uint256 actual, uint256 minimum);
    error InsufficientPsmOutput(uint256 actual, uint256 minimum);
    error ExcessivePsmDaiSpent(uint256 actual, uint256 maximum);
    error InsufficientRouterOutput(uint256 actual, uint256 minimum);
    error BalanceCheckFailed(uint256 actual, uint256 required);
    error BribeTooHigh(uint256 actual, uint256 maximum);
    error TokenCallFailed(address token, bytes data);
    error CoinbaseBribeFailed();
    error ETHTransferFailed();

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    modifier onlyAuthorized() {
        if (msg.sender != owner && !authorizedExecutor[msg.sender]) revert Unauthorized();
        _;
    }

    modifier nonReentrant() {
        if (_locked) revert Reentrant();
        _locked = true;
        _;
        _locked = false;
    }

    constructor(
        address _morpho,
        address _weth,
        address _usdc,
        address _dai,
        address _litePsm
    ) {
        owner = msg.sender;
        morpho = IMorphoBlue(_morpho);
        WETH = IERC20(_weth);
        USDC = IERC20(_usdc);
        DAI = IERC20(_dai);
        LITE_PSM = ILitePsm(_litePsm);
        authorizedExecutor[msg.sender] = true;
    }

    receive() external payable {}

    function transferOwnership(address newOwner) external onlyOwner {
        if (newOwner == address(0)) revert InvalidReceiver();
        emit OwnerTransferred(owner, newOwner);
        owner = newOwner;
        authorizedExecutor[newOwner] = true;
    }

    function setAuthorizedExecutor(address executor, bool allowed) external onlyOwner {
        authorizedExecutor[executor] = allowed;
        emit AuthorizedExecutorSet(executor, allowed);
    }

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

    function executeArb(ExecuteParams calldata p) external payable onlyAuthorized nonReentrant {
        if (paused) revert Paused();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();
        if (!allowedNativeRouter[p.nativeRouter]) revert InvalidRouter();
        if (p.uniLegs.length == 0) revert InvalidPool();
        if (p.flashAmount == 0 || p.minNativeAmountOut == 0) revert InvalidAmount();
        if (p.profitReceiver == address(0)) revert InvalidReceiver();
        if (p.coinbaseBribeWei > p.maxCoinbaseBribeWei) {
            revert BribeTooHigh(p.coinbaseBribeWei, p.maxCoinbaseBribeWei);
        }

        for (uint256 i = 0; i < p.uniLegs.length; i++) {
            _validateLegBasic(p.uniLegs[i]);
        }

        uint256 expectedValue = p.nativeValue + p.coinbaseBribeWei;
        if (msg.value != expectedValue) revert InvalidValue(expectedValue, msg.value);

        uint256 startUsdc = USDC.balanceOf(address(this));
        morpho.flashLoan(address(USDC), p.flashAmount, abi.encode(CallbackPayload({
            params: p,
            startUsdc: startUsdc
        })));

        if (p.coinbaseBribeWei > 0) {
            (bool bribeOk,) = payable(block.coinbase).call{value: p.coinbaseBribeWei}("");
            if (!bribeOk) revert CoinbaseBribeFailed();
        }

        _sweepUsdcProfit(startUsdc, p.profitReceiver);
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        if (msg.sender != address(morpho)) revert InvalidCaller();

        CallbackPayload memory payload = abi.decode(data, (CallbackPayload));
        ExecuteParams memory p = payload.params;
        if (assets != p.flashAmount) revert InvalidAmount();

        uint256 nativeWethOut = _callNativeExactIn(
            address(USDC),
            p.nativeRouter,
            p.nativeValue,
            p.nativeData,
            assets,
            WETH
        );
        if (nativeWethOut < p.minNativeAmountOut) {
            revert InsufficientNativeOutput(nativeWethOut, p.minNativeAmountOut);
        }

        uint256 beforeRouterUsdc = USDC.balanceOf(address(this));
        _executeUniLegs(p.uniLegs);

        if (p.psmGemAmount > 0) {
            uint256 psmOut = _executePsmBuyGem(p.psmGemAmount, p.psmMaxDaiIn);
            if (psmOut < p.minPsmAmountOut) {
                revert InsufficientPsmOutput(psmOut, p.minPsmAmountOut);
            }
        }

        uint256 afterRouterUsdc = USDC.balanceOf(address(this));
        uint256 routerUsdcOut = afterRouterUsdc > beforeRouterUsdc
            ? afterRouterUsdc - beforeRouterUsdc
            : 0;
        if (routerUsdcOut < p.minTotalRouterUsdcOut) {
            revert InsufficientRouterOutput(routerUsdcOut, p.minTotalRouterUsdcOut);
        }

        uint256 requiredUsdc = payload.startUsdc + assets + p.minProfitDelta;
        uint256 actualUsdc = USDC.balanceOf(address(this));
        if (actualUsdc < requiredUsdc) revert BalanceCheckFailed(actualUsdc, requiredUsdc);

        _approveExact(address(USDC), address(morpho), assets);
        emit SelfDevelopedRouterArbExecuted(
            assets,
            nativeWethOut,
            routerUsdcOut,
            actualUsdc - payload.startUsdc - assets,
            p.profitReceiver,
            p.coinbaseBribeWei
        );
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

    function _executeUniLegs(UniV3Leg[] memory legs) internal {
        for (uint256 i = 0; i < legs.length; i++) {
            UniV3Leg memory leg = legs[i];
            _validateLegBasic(leg);

            address token0 = IUniswapV3Pool(leg.pool).token0();
            address token1 = IUniswapV3Pool(leg.pool).token1();
            address outputToken = _legOutputAddress(leg.outputToken);
            if (!_isWethToOutputPool(token0, token1, outputToken, leg.zeroForOne)) {
                revert InvalidPool();
            }

            uint256 beforeOut = IERC20(outputToken).balanceOf(address(this));
            _activePool = leg.pool;
            IUniswapV3Pool(leg.pool).swap(
                address(this),
                leg.zeroForOne,
                leg.amountSpecified,
                leg.sqrtPriceLimitX96,
                abi.encode(CallbackData({pool: leg.pool, token0: token0, token1: token1}))
            );
            uint256 actualOut = IERC20(outputToken).balanceOf(address(this)) - beforeOut;
            if (actualOut < leg.minAmountOut) {
                revert InsufficientLegOutput(leg.pool, actualOut, leg.minAmountOut);
            }
        }
        _activePool = address(0);
    }

    function _executePsmBuyGem(
        uint256 gemAmount,
        uint256 maxDaiIn
    ) internal returns (uint256 usdcOut) {
        if (maxDaiIn == 0) revert InvalidAmount();
        uint256 beforeUsdc = USDC.balanceOf(address(this));
        uint256 beforeDai = DAI.balanceOf(address(this));

        _approveExact(address(DAI), address(LITE_PSM), maxDaiIn);
        LITE_PSM.buyGem(address(this), gemAmount);
        _approveExact(address(DAI), address(LITE_PSM), 0);

        uint256 daiSpent = beforeDai - DAI.balanceOf(address(this));
        if (daiSpent > maxDaiIn) revert ExcessivePsmDaiSpent(daiSpent, maxDaiIn);
        usdcOut = USDC.balanceOf(address(this)) - beforeUsdc;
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
        amountOut = tokenOut.balanceOf(address(this)) - beforeOut;
    }

    function _validateLegBasic(UniV3Leg memory leg) internal view {
        if (!allowedUniPool[leg.pool]) revert InvalidPool();
        if (leg.amountSpecified <= 0) revert InvalidAmount();
        if (leg.outputToken != OUTPUT_USDC && leg.outputToken != OUTPUT_DAI) {
            revert InvalidOutputToken();
        }
    }

    function _legOutputAddress(uint8 outputToken) internal view returns (address) {
        if (outputToken == OUTPUT_USDC) return address(USDC);
        if (outputToken == OUTPUT_DAI) return address(DAI);
        revert InvalidOutputToken();
    }

    function _isWethToOutputPool(
        address token0,
        address token1,
        address outputToken,
        bool zeroForOne
    ) internal view returns (bool) {
        if (zeroForOne) {
            return token0 == address(WETH) && token1 == outputToken;
        }
        return token1 == address(WETH) && token0 == outputToken;
    }

    function _sweepUsdcProfit(uint256 startUsdc, address profitReceiver) internal {
        uint256 balance = USDC.balanceOf(address(this));
        if (balance > startUsdc) {
            _safeTokenCall(
                address(USDC),
                abi.encodeWithSelector(IERC20.transfer.selector, profitReceiver, balance - startUsdc)
            );
        }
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
