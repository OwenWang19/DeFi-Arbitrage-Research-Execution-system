// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {NativeUniCallbackArb} from "../src/NativeUniCallbackArb.sol";
import {IUniswapV3SwapCallback} from "../src/interfaces/IUniswapV3Callback.sol";

contract NativeUniCallbackArbTest is Test {
    MockERC20 weth;
    MockERC20 usdt;
    MockNativeRouter nativeRouter;
    MockUniswapV3Pool pool;
    NativeUniCallbackArb bot;

    address owner = makeAddr("owner");
    address attacker = makeAddr("attacker");
    address builder = makeAddr("builder");

    function setUp() public {
        weth = new MockERC20("Wrapped Ether", "WETH", 18);
        usdt = new MockERC20("Tether USD", "USDT", 6);
        nativeRouter = new MockNativeRouter();
        pool = new MockUniswapV3Pool(address(weth), address(usdt));

        vm.prank(owner);
        bot = new NativeUniCallbackArb(address(weth), address(usdt));
        vm.coinbase(builder);

        weth.mint(address(pool), 1_000 ether);
        usdt.mint(address(pool), 5_000_000e6);
        weth.mint(address(nativeRouter), 1_000 ether);
        usdt.mint(address(nativeRouter), 5_000_000e6);
    }

    function test_onlyOwnerCanExecute() public {
        vm.prank(attacker);
        vm.expectRevert(NativeUniCallbackArb.Unauthorized.selector);
        bot.executeCallbackArb(_params(true, int256(10 ether), "", address(usdt), address(usdt), 0));
    }

    function test_directCallbackRejected() public {
        vm.expectRevert(NativeUniCallbackArb.InvalidCallback.selector);
        bot.uniswapV3SwapCallback(1 ether, -2_000e6, "");
    }

    function test_buyNativeSellUni_singlePoolCallback() public {
        uint256 usdtFromUni = 21_000e6;
        uint256 usdtToNative = 20_000e6;
        uint256 wethFromNative = 11 ether;
        uint256 wethOwedToUni = 10 ether;

        pool.setNextSwap(usdtFromUni);
        nativeRouter.setSwap(address(usdt), address(weth), usdtToNative, wethFromNative);

        bytes memory nativeData = abi.encodeWithSelector(
            MockNativeRouter.swapExactIn.selector,
            address(usdt),
            address(weth),
            usdtToNative,
            wethFromNative
        );

        vm.prank(owner);
        bot.executeCallbackArb(
            _params(
                true,                  // token0(WETH) -> token1(USDT)
                int256(wethOwedToUni), // exact input owed to pool in callback
                nativeData,
                address(usdt),
                address(usdt),
                1_000e6
            )
        );

        assertEq(weth.balanceOf(address(pool)), 1_000 ether + wethOwedToUni);
        assertEq(usdt.balanceOf(address(bot)), 1_000e6);
        assertEq(weth.balanceOf(address(bot)), 1 ether);
    }

    function test_buyUniSellNative_singlePoolCallback() public {
        uint256 wethFromUni = 10 ether;
        uint256 wethToNative = 10 ether;
        uint256 usdtFromNative = 21_000e6;
        uint256 usdtOwedToUni = 20_000e6;

        pool.setNextSwap(usdtOwedToUni);
        nativeRouter.setSwap(address(weth), address(usdt), wethToNative, usdtFromNative);

        bytes memory nativeData = abi.encodeWithSelector(
            MockNativeRouter.swapExactIn.selector,
            address(weth),
            address(usdt),
            wethToNative,
            usdtFromNative
        );

        vm.prank(owner);
        bot.executeCallbackArb(
            _params(
                false,                 // token1(USDT) -> token0(WETH)
                -int256(wethFromUni),  // exact WETH output from pool
                nativeData,
                address(weth),
                address(usdt),
                1_000e6
            )
        );

        assertEq(usdt.balanceOf(address(pool)), 5_000_000e6 + usdtOwedToUni);
        assertEq(usdt.balanceOf(address(bot)), 1_000e6);
        assertEq(weth.balanceOf(address(bot)), 0);
    }

    function test_minProfitReverts() public {
        uint256 usdtFromUni = 21_000e6;
        uint256 usdtToNative = 20_000e6;
        uint256 wethFromNative = 11 ether;
        uint256 wethOwedToUni = 10 ether;

        pool.setNextSwap(usdtFromUni);
        nativeRouter.setSwap(address(usdt), address(weth), usdtToNative, wethFromNative);

        bytes memory nativeData = abi.encodeWithSelector(
            MockNativeRouter.swapExactIn.selector,
            address(usdt),
            address(weth),
            usdtToNative,
            wethFromNative
        );

        vm.prank(owner);
        vm.expectRevert(
            abi.encodeWithSelector(NativeUniCallbackArb.InsufficientProfit.selector, 1_000e6, 2_000e6)
        );
        bot.executeCallbackArb(
            _params(true, int256(wethOwedToUni), nativeData, address(usdt), address(usdt), 2_000e6)
        );
    }

    function test_coinbaseBribePaid() public {
        uint256 usdtFromUni = 21_000e6;
        uint256 usdtToNative = 20_000e6;
        uint256 wethFromNative = 11 ether;
        uint256 wethOwedToUni = 10 ether;
        uint256 bribe = 0.01 ether;

        pool.setNextSwap(usdtFromUni);
        nativeRouter.setSwap(address(usdt), address(weth), usdtToNative, wethFromNative);

        bytes memory nativeData = abi.encodeWithSelector(
            MockNativeRouter.swapExactIn.selector,
            address(usdt),
            address(weth),
            usdtToNative,
            wethFromNative
        );

        uint256 beforeBuilder = builder.balance;
        vm.deal(owner, bribe);
        vm.prank(owner);
        bot.executeCallbackArb{value: bribe}(
            _params(
                true,
                int256(wethOwedToUni),
                nativeData,
                address(usdt),
                address(usdt),
                1_000e6,
                bribe
            )
        );

        assertEq(builder.balance, beforeBuilder + bribe);
        assertEq(usdt.balanceOf(address(bot)), 1_000e6);
    }

    function _params(
        bool zeroForOne,
        int256 amountSpecified,
        bytes memory nativeData,
        address nativeTokenIn,
        address profitToken,
        uint256 minProfit
    ) internal view returns (NativeUniCallbackArb.ExecuteParams memory) {
        return _params(zeroForOne, amountSpecified, nativeData, nativeTokenIn, profitToken, minProfit, 0);
    }

    function _params(
        bool zeroForOne,
        int256 amountSpecified,
        bytes memory nativeData,
        address nativeTokenIn,
        address profitToken,
        uint256 minProfit,
        uint256 coinbaseBribeWei
    ) internal view returns (NativeUniCallbackArb.ExecuteParams memory) {
        return NativeUniCallbackArb.ExecuteParams({
            pool: address(pool),
            zeroForOne: zeroForOne,
            amountSpecified: amountSpecified,
            sqrtPriceLimitX96: 0,
            nativeData: nativeData,
            nativeRouter: address(nativeRouter),
            nativeTokenIn: nativeTokenIn,
            profitToken: profitToken,
            minProfit: minProfit,
            deadline: block.timestamp + 60,
            nativeValue: 0,
            coinbaseBribeWei: coinbaseBribeWei
        });
    }
}

contract MockUniswapV3Pool {
    address public immutable token0;
    address public immutable token1;

    uint256 public nextAmountOut;

    constructor(address _token0, address _token1) {
        token0 = _token0;
        token1 = _token1;
    }

    function setNextSwap(uint256 amountOut) external {
        nextAmountOut = amountOut;
    }

    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1) {
        uint256 amountOut = nextAmountOut;
        require(amountOut > 0, "missing next swap");
        nextAmountOut = 0;

        if (amountSpecified < 0) {
            uint256 exactOut = uint256(-amountSpecified);
            if (zeroForOne) {
                MockERC20(token1).transfer(recipient, exactOut);
                IUniswapV3SwapCallback(recipient).uniswapV3SwapCallback(
                    int256(amountOut),
                    -int256(exactOut),
                    data
                );
                amount0 = int256(amountOut);
                amount1 = -int256(exactOut);
            } else {
                MockERC20(token0).transfer(recipient, exactOut);
                IUniswapV3SwapCallback(recipient).uniswapV3SwapCallback(
                    -int256(exactOut),
                    int256(amountOut),
                    data
                );
                amount0 = -int256(exactOut);
                amount1 = int256(amountOut);
            }
            return (amount0, amount1);
        }

        uint256 amountIn = uint256(amountSpecified);
        if (zeroForOne) {
            MockERC20(token1).transfer(recipient, amountOut);
            IUniswapV3SwapCallback(recipient).uniswapV3SwapCallback(
                int256(amountIn),
                -int256(amountOut),
                data
            );
            amount0 = int256(amountIn);
            amount1 = -int256(amountOut);
        } else {
            MockERC20(token0).transfer(recipient, amountOut);
            IUniswapV3SwapCallback(recipient).uniswapV3SwapCallback(
                -int256(amountOut),
                int256(amountIn),
                data
            );
            amount0 = -int256(amountOut);
            amount1 = int256(amountIn);
        }
    }
}

contract MockNativeRouter {
    address public tokenIn;
    address public tokenOut;
    uint256 public amountIn;
    uint256 public amountOut;

    function setSwap(address _tokenIn, address _tokenOut, uint256 _amountIn, uint256 _amountOut) external {
        tokenIn = _tokenIn;
        tokenOut = _tokenOut;
        amountIn = _amountIn;
        amountOut = _amountOut;
    }

    function swapExactIn(address _tokenIn, address _tokenOut, uint256 _amountIn, uint256 _amountOut) external {
        require(_tokenIn == tokenIn, "token in");
        require(_tokenOut == tokenOut, "token out");
        require(_amountIn == amountIn, "amount in");
        require(_amountOut == amountOut, "amount out");

        MockERC20(_tokenIn).transferFrom(msg.sender, address(this), _amountIn);
        MockERC20(_tokenOut).transfer(msg.sender, _amountOut);
    }
}

contract MockERC20 {
    string public name;
    string public symbol;
    uint8 public immutable decimals;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    constructor(string memory _name, string memory _symbol, uint8 _decimals) {
        name = _name;
        symbol = _symbol;
        decimals = _decimals;
    }

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        require(balanceOf[msg.sender] >= amount, "balance");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        require(balanceOf[from] >= amount, "balance");
        uint256 allowed = allowance[from][msg.sender];
        require(allowed >= amount, "allowance");
        if (allowed != type(uint256).max) {
            allowance[from][msg.sender] = allowed - amount;
        }
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}
