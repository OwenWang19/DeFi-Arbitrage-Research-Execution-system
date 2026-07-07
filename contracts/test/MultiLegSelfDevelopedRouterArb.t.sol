// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {MultiLegSelfDevelopedRouterArb} from "../src/MultiLegSelfDevelopedRouterArb.sol";
import {IMorphoFlashLoanCallback} from "../src/interfaces/IMorphoBlue.sol";
import {IUniswapV3SwapCallback} from "../src/interfaces/IUniswapV3Callback.sol";

contract MultiLegSelfDevelopedRouterArbTest is Test {
    SelfDevMockERC20 usdc;
    SelfDevMockERC20 dai;
    SelfDevMockERC20 weth;
    SelfDevMockMorpho morpho;
    SelfDevMockNative native;
    SelfDevMockPsm psm;
    SelfDevMockUniV3Pool directPool;
    SelfDevMockUniV3Pool daiPool;
    MultiLegSelfDevelopedRouterArb bot;

    address owner = makeAddr("owner");
    address executor = makeAddr("executor");
    address attacker = makeAddr("attacker");
    address builder = makeAddr("builder");
    address profitReceiver = makeAddr("profitReceiver");

    function setUp() public {
        usdc = new SelfDevMockERC20("USD Coin", "USDC", 6);
        dai = new SelfDevMockERC20("Dai", "DAI", 18);
        weth = new SelfDevMockERC20("Wrapped Ether", "WETH", 18);
        morpho = new SelfDevMockMorpho();
        native = new SelfDevMockNative();
        psm = new SelfDevMockPsm(address(dai), address(usdc));
        directPool = new SelfDevMockUniV3Pool(address(weth), address(usdc));
        daiPool = new SelfDevMockUniV3Pool(address(dai), address(weth));

        vm.prank(owner);
        bot = new MultiLegSelfDevelopedRouterArb(
            address(morpho),
            address(weth),
            address(usdc),
            address(dai),
            address(psm)
        );

        vm.startPrank(owner);
        bot.setAuthorizedExecutor(executor, true);
        bot.setNativeRouter(address(native), true);
        bot.setUniPool(address(directPool), true);
        bot.setUniPool(address(daiPool), true);
        vm.stopPrank();

        usdc.mint(address(morpho), 10_000_000e6);
        weth.mint(address(native), 10_000 ether);
        usdc.mint(address(directPool), 20_000_000e6);
        dai.mint(address(daiPool), 20_000_000e18);
        usdc.mint(address(psm), 20_000_000e6);

        directPool.setQuote(40 ether, 70_000e6);
        daiPool.setQuote(20 ether, 35_000e18);

        vm.coinbase(builder);
    }

    function _happyParams(
        uint256 minProfitDelta,
        uint256 coinbaseBribeWei,
        uint256 maxCoinbaseBribeWei
    ) internal view returns (MultiLegSelfDevelopedRouterArb.ExecuteParams memory p) {
        MultiLegSelfDevelopedRouterArb.UniV3Leg[] memory legs =
            new MultiLegSelfDevelopedRouterArb.UniV3Leg[](2);
        legs[0] = MultiLegSelfDevelopedRouterArb.UniV3Leg({
            pool: address(directPool),
            zeroForOne: true,
            amountSpecified: int256(40 ether),
            sqrtPriceLimitX96: 1,
            outputToken: 0,
            minAmountOut: 70_000e6
        });
        legs[1] = MultiLegSelfDevelopedRouterArb.UniV3Leg({
            pool: address(daiPool),
            zeroForOne: false,
            amountSpecified: int256(20 ether),
            sqrtPriceLimitX96: 1,
            outputToken: 1,
            minAmountOut: 35_000e18
        });

        p = MultiLegSelfDevelopedRouterArb.ExecuteParams({
            flashAmount: 100_000e6,
            nativeRouter: address(native),
            nativeData: abi.encodeWithSelector(
                SelfDevMockNative.swapExactIn.selector,
                address(usdc),
                address(weth),
                100_000e6,
                60 ether
            ),
            nativeValue: 0,
            minNativeAmountOut: 60 ether,
            uniLegs: legs,
            psmGemAmount: 35_000e6,
            psmMaxDaiIn: 35_000e18,
            minPsmAmountOut: 35_000e6,
            minTotalRouterUsdcOut: 105_000e6,
            minProfitDelta: minProfitDelta,
            profitReceiver: profitReceiver,
            deadline: block.timestamp + 60,
            coinbaseBribeWei: coinbaseBribeWei,
            maxCoinbaseBribeWei: maxCoinbaseBribeWei
        });
    }

    function test_happyPathSplitsDirectAndDaiPsmThenSweepsProfit() public {
        MultiLegSelfDevelopedRouterArb.ExecuteParams memory p = _happyParams(1_000e6, 0, 0);

        vm.prank(executor);
        bot.executeArb(p);

        assertEq(usdc.balanceOf(profitReceiver), 5_000e6, "profit swept");
        assertEq(usdc.balanceOf(address(bot)), 0, "bot usdc");
        assertEq(weth.balanceOf(address(bot)), 0, "bot weth");
        assertEq(dai.balanceOf(address(bot)), 0, "bot dai");
    }

    function test_minProfitDeltaProtectsGasBribeMarginBudget() public {
        MultiLegSelfDevelopedRouterArb.ExecuteParams memory p = _happyParams(6_000e6, 0, 0);

        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(
                MultiLegSelfDevelopedRouterArb.BalanceCheckFailed.selector,
                105_000e6,
                106_000e6
            )
        );
        bot.executeArb(p);
    }

    function test_builderBribeIsBoundedAndPaid() public {
        uint256 bribe = 0.02 ether;
        MultiLegSelfDevelopedRouterArb.ExecuteParams memory p = _happyParams(1_000e6, bribe, bribe);
        vm.deal(executor, bribe);

        uint256 beforeBuilder = builder.balance;
        vm.prank(executor);
        bot.executeArb{value: bribe}(p);

        assertEq(builder.balance, beforeBuilder + bribe, "builder paid");
        assertEq(usdc.balanceOf(profitReceiver), 5_000e6, "profit swept");
    }

    function test_rejectsUnauthorizedExecutor() public {
        MultiLegSelfDevelopedRouterArb.ExecuteParams memory p = _happyParams(1_000e6, 0, 0);

        vm.prank(attacker);
        vm.expectRevert(MultiLegSelfDevelopedRouterArb.Unauthorized.selector);
        bot.executeArb(p);
    }

    function test_rejectsWrongPsmBudget() public {
        MultiLegSelfDevelopedRouterArb.ExecuteParams memory p = _happyParams(1_000e6, 0, 0);
        p.psmMaxDaiIn = 34_999e18;

        vm.prank(executor);
        vm.expectRevert();
        bot.executeArb(p);
    }
}

contract SelfDevMockMorpho {
    function flashLoan(address token, uint256 assets, bytes calldata data) external {
        SelfDevMockERC20(token).transfer(msg.sender, assets);
        IMorphoFlashLoanCallback(msg.sender).onMorphoFlashLoan(assets, data);
        require(SelfDevMockERC20(token).transferFrom(msg.sender, address(this), assets), "repay");
    }
}

contract SelfDevMockNative {
    function swapExactIn(address tokenIn, address tokenOut, uint256 amountIn, uint256 amountOut) external {
        require(SelfDevMockERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn), "in");
        require(SelfDevMockERC20(tokenOut).transfer(msg.sender, amountOut), "out");
    }
}

contract SelfDevMockPsm {
    SelfDevMockERC20 public immutable dai;
    SelfDevMockERC20 public immutable usdc;

    constructor(address _dai, address _usdc) {
        dai = SelfDevMockERC20(_dai);
        usdc = SelfDevMockERC20(_usdc);
    }

    function buyGem(address usr, uint256 gemAmt) external {
        uint256 daiIn = gemAmt * 1e12;
        require(dai.transferFrom(msg.sender, address(this), daiIn), "dai in");
        require(usdc.transfer(usr, gemAmt), "usdc out");
    }
}

contract SelfDevMockUniV3Pool {
    address public immutable token0;
    address public immutable token1;
    mapping(uint256 amountIn => uint256 amountOut) public quoteOut;

    constructor(address _token0, address _token1) {
        token0 = _token0;
        token1 = _token1;
    }

    function setQuote(uint256 amountIn, uint256 amountOut) external {
        quoteOut[amountIn] = amountOut;
    }

    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1) {
        require(amountSpecified > 0, "exact in only");
        uint256 amountIn = uint256(amountSpecified);
        uint256 amountOut = quoteOut[amountIn];
        require(amountOut > 0, "missing quote");

        if (zeroForOne) {
            amount0 = int256(amountIn);
            amount1 = -int256(amountOut);
            IUniswapV3SwapCallback(msg.sender).uniswapV3SwapCallback(amount0, amount1, data);
            require(SelfDevMockERC20(token1).transfer(recipient, amountOut), "out1");
        } else {
            amount0 = -int256(amountOut);
            amount1 = int256(amountIn);
            IUniswapV3SwapCallback(msg.sender).uniswapV3SwapCallback(amount0, amount1, data);
            require(SelfDevMockERC20(token0).transfer(recipient, amountOut), "out0");
        }
    }
}

contract SelfDevMockERC20 {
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
