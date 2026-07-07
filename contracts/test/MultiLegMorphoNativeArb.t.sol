// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {MultiLegMorphoNativeArb} from "../src/MultiLegMorphoNativeArb.sol";
import {IMorphoFlashLoanCallback} from "../src/interfaces/IMorphoBlue.sol";

/**
 * @notice Unit tests for the independent multi-leg Morpho/Native executor.
 *
 * These run fully on mocks (no RPC needed), covering the safety surface:
 *  - authorized vs unauthorized access
 *  - allowlist enforcement (target / token / spender / selector)
 *  - Morpho flash-loan repay happy path
 *  - balance / profit-basket check failure reverts
 *  - multi-token sweep to profit receiver
 *  - bounded direct builder payment
 *  - working-capital-only mode (no flash loan)
 *
 * A mainnet-fork test that replays the reference tx legs is described in
 * docs/strategies/multileg-morpho-native.md; it requires ETH_RPC_HTTP and the
 * Native firm-quote calldata, so it is kept out of the default mock suite.
 */
contract MultiLegMorphoNativeArbTest is Test {
    MockERC20 usdc;
    MockERC20 dai;
    MockERC20 weth;
    MockMorpho morpho;
    MockSwap dexA; // USDC -> DAI (cheap stable conversion)
    MockSwap dexB; // DAI  -> WETH (buy WETH cheap)
    MockSwap native; // WETH -> USDC (sell WETH dear: the "outlet")
    MultiLegMorphoNativeArb bot;

    address owner = makeAddr("owner");
    address executor = makeAddr("executor");
    address attacker = makeAddr("attacker");
    address builder = makeAddr("builder");
    address profitReceiver = makeAddr("profitReceiver");

    function setUp() public {
        usdc = new MockERC20("USD Coin", "USDC", 6);
        dai = new MockERC20("Dai", "DAI", 18);
        weth = new MockERC20("Wrapped Ether", "WETH", 18);

        morpho = new MockMorpho();
        dexA = new MockSwap();
        dexB = new MockSwap();
        native = new MockSwap();

        vm.prank(owner);
        bot = new MultiLegMorphoNativeArb(address(morpho));

        vm.startPrank(owner);
        address[] memory tokens = new address[](3);
        tokens[0] = address(usdc);
        tokens[1] = address(dai);
        tokens[2] = address(weth);
        bot.setAllowedTokens(tokens, true);

        address[] memory targets = new address[](3);
        targets[0] = address(dexA);
        targets[1] = address(dexB);
        targets[2] = address(native);
        bot.setAllowedTargets(targets, true);
        bot.setAllowedSpenders(targets, true);

        bot.setAuthorizedExecutor(executor, true);
        vm.stopPrank();

        // Fund liquidity venues.
        usdc.mint(address(morpho), 10_000_000e6); // flash source
        dai.mint(address(dexA), 20_000_000e18);
        weth.mint(address(dexB), 10_000 ether);
        usdc.mint(address(native), 20_000_000e6);

        vm.coinbase(builder);
    }

    // ── helpers ────────────────────────────────────────────────────────────

    /// Build a profitable Template-A-style route:
    ///   flash 100_000 USDC -> DAI (1:1.001) -> WETH (cheap) -> USDC (dear)
    function _profitableParams(uint256 minUsdcFinal, uint256 builderWei, uint256 maxBuilderWei)
        internal
        view
        returns (MultiLegMorphoNativeArb.ExecuteParams memory p)
    {
        uint256 flashUsdc = 100_000e6;
        uint256 daiOut = 100_100e18; // small stable edge
        uint256 wethOut = 30 ether; // buy WETH
        uint256 usdcOut = 100_500e6; // sell WETH dear -> gross +500 USDC

        MultiLegMorphoNativeArb.RouteStep[] memory steps = new MultiLegMorphoNativeArb.RouteStep[](3);
        steps[0] = MultiLegMorphoNativeArb.RouteStep({
            target: address(dexA),
            value: 0,
            callData: abi.encodeWithSelector(
                MockSwap.swap.selector, address(usdc), address(dai), flashUsdc, daiOut
            ),
            approveToken: address(usdc),
            approveSpender: address(dexA),
            approveAmount: flashUsdc,
            descriptionHash: keccak256("USDC->DAI")
        });
        steps[1] = MultiLegMorphoNativeArb.RouteStep({
            target: address(dexB),
            value: 0,
            callData: abi.encodeWithSelector(
                MockSwap.swap.selector, address(dai), address(weth), daiOut, wethOut
            ),
            approveToken: address(dai),
            approveSpender: address(dexB),
            approveAmount: daiOut,
            descriptionHash: keccak256("DAI->WETH")
        });
        steps[2] = MultiLegMorphoNativeArb.RouteStep({
            target: address(native),
            value: 0,
            callData: abi.encodeWithSelector(
                MockSwap.swap.selector, address(weth), address(usdc), wethOut, usdcOut
            ),
            approveToken: address(weth),
            approveSpender: address(native),
            approveAmount: wethOut,
            descriptionHash: keccak256("WETH->USDC(Native)")
        });

        address[] memory checkTokens = new address[](1);
        checkTokens[0] = address(usdc);
        uint256[] memory mins = new uint256[](1);
        mins[0] = minUsdcFinal; // must include flash repay (100_000e6) while held

        address[] memory sweep = new address[](3);
        sweep[0] = address(usdc);
        sweep[1] = address(dai);
        sweep[2] = address(weth);

        uint256[] memory minProfitDelta = new uint256[](0);

        p = MultiLegMorphoNativeArb.ExecuteParams({
            flashToken: address(usdc),
            flashAmount: flashUsdc,
            steps: steps,
            check: MultiLegMorphoNativeArb.BalanceCheck({
                tokens: checkTokens,
                minFinalBalance: mins,
                profitReceiver: profitReceiver,
                sweepTokens: sweep,
                minProfitDelta: minProfitDelta,
                useStartBalance: false
            }),
            builderRecipient: address(0), // -> block.coinbase
            builderPaymentWei: builderWei,
            maxBuilderPaymentWei: maxBuilderWei,
            deadline: block.timestamp + 60,
            requiredTarget: address(native)
        });
    }

    // ── tests ────────────────────────────────────────────────────────────

    function test_unauthorizedCannotExecute() public {
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(attacker);
        vm.expectRevert(MultiLegMorphoNativeArb.Unauthorized.selector);
        bot.executeArb(p);
    }

    function test_directCallbackRejected() public {
        // Not Morpho, and not in execution.
        vm.prank(attacker);
        vm.expectRevert(MultiLegMorphoNativeArb.InvalidCaller.selector);
        bot.onMorphoFlashLoan(1, "");
    }

    function test_authorizedExecutorHappyPath() public {
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(executor);
        bot.executeArb(p);

        // Flash repaid, profit + working capital swept to receiver.
        assertEq(usdc.balanceOf(address(bot)), 0, "bot usdc dust");
        assertEq(weth.balanceOf(address(bot)), 0, "bot weth dust");
        assertEq(dai.balanceOf(address(bot)), 0, "bot dai dust");
        assertEq(usdc.balanceOf(profitReceiver), 500e6, "profit swept");
    }

    function test_ownerCanExecute() public {
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(owner);
        bot.executeArb(p);
        assertEq(usdc.balanceOf(profitReceiver), 500e6);
    }

    function test_targetAllowlistEnforced() public {
        MockSwap rogue = new MockSwap();
        usdc.mint(address(rogue), 1_000_000e6);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        p.steps[0].target = address(rogue); // not allowlisted

        vm.prank(executor);
        vm.expectRevert(abi.encodeWithSelector(MultiLegMorphoNativeArb.TargetNotAllowed.selector, address(rogue)));
        bot.executeArb(p);
    }

    function test_requiredTargetEnforced() public {
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        address missingNativeTarget = makeAddr("missingNativeTarget");
        p.requiredTarget = missingNativeTarget;

        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(MultiLegMorphoNativeArb.RequiredTargetMissing.selector, missingNativeTarget)
        );
        bot.executeArb(p);
    }

    function test_tokenAllowlistEnforcedOnApprove() public {
        vm.prank(owner);
        bot.setAllowedToken(address(usdc), false);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        // flashToken check trips first
        vm.prank(executor);
        vm.expectRevert(abi.encodeWithSelector(MultiLegMorphoNativeArb.TokenNotAllowed.selector, address(usdc)));
        bot.executeArb(p);
    }

    function test_spenderAllowlistEnforced() public {
        vm.prank(owner);
        bot.setAllowedSpender(address(dexA), false);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(executor);
        vm.expectRevert(abi.encodeWithSelector(MultiLegMorphoNativeArb.SpenderNotAllowed.selector, address(dexA)));
        bot.executeArb(p);
    }

    function test_selectorAllowlistEnforced() public {
        vm.startPrank(owner);
        bot.setSelectorCheckEnabled(true);
        // allow nothing
        vm.stopPrank();
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(MultiLegMorphoNativeArb.SelectorNotAllowed.selector, MockSwap.swap.selector)
        );
        bot.executeArb(p);

        // now allow the selector -> passes
        vm.prank(owner);
        bot.setAllowedSelector(MockSwap.swap.selector, true);
        vm.prank(executor);
        bot.executeArb(p);
        assertEq(usdc.balanceOf(profitReceiver), 500e6);
    }

    function test_profitCheckRevertsWhenTooLow() public {
        // Require more USDC than the route can produce while flash is held.
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(101_000e6, 0, 0);
        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(
                MultiLegMorphoNativeArb.BalanceCheckFailed.selector, address(usdc), 100_500e6, 101_000e6
            )
        );
        bot.executeArb(p);
    }

    function test_flashNotRepaidReverts() public {
        // Make the final outlet underdeliver so the contract can't repay Morpho.
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(0, 0, 0);
        // weth -> usdc returns only 50_000 USDC, far below 100_000 flash repay.
        p.steps[2].callData =
            abi.encodeWithSelector(MockSwap.swap.selector, address(weth), address(usdc), 30 ether, 50_000e6);
        vm.prank(executor);
        vm.expectRevert(); // MockMorpho repay transferFrom fails -> bubbles up
        bot.executeArb(p);
    }

    function test_builderPaymentBounded() public {
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 1 ether, 0.5 ether);
        vm.deal(executor, 1 ether);
        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(MultiLegMorphoNativeArb.BuilderPaymentTooHigh.selector, 1 ether, 0.5 ether)
        );
        bot.executeArb{value: 1 ether}(p);
    }

    function test_builderPaymentPaid() public {
        uint256 bribe = 0.05 ether;
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, bribe, 0.1 ether);
        vm.deal(executor, bribe);
        uint256 beforeBal = builder.balance;
        vm.prank(executor);
        bot.executeArb{value: bribe}(p);
        assertEq(builder.balance, beforeBal + bribe, "builder paid");
        assertEq(usdc.balanceOf(profitReceiver), 500e6, "profit still swept");
    }

    function test_explicitBuilderRecipient() public {
        address titan = makeAddr("titanBuilder");
        uint256 bribe = 0.02 ether;
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, bribe, 0.1 ether);
        p.builderRecipient = titan;
        vm.deal(executor, bribe);
        vm.prank(executor);
        bot.executeArb{value: bribe}(p);
        assertEq(titan.balance, bribe, "explicit builder paid");
    }

    function test_workingCapitalOnlyModeNoFlash() public {
        // Pre-fund the bot with USDC working capital; run route without flash.
        usdc.mint(address(bot), 100_000e6);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        p.flashAmount = 0;
        // min final balance now just needs to be >= produced amount (no repay).
        p.check.minFinalBalance[0] = 100_500e6;
        vm.prank(executor);
        bot.executeArb(p);
        // All swept home (working capital + profit).
        assertEq(usdc.balanceOf(profitReceiver), 100_500e6);
        assertEq(usdc.balanceOf(address(bot)), 0);
    }

    function test_startBalanceBaselineProtectsPrefundedInventory() public {
        // Pre-fund 1,000 USDC. The route underdelivers and would leave 800 USDC
        // after flash repay, so old absolute minFinalBalance logic could pass
        // while silently consuming 200 USDC of working capital.
        usdc.mint(address(bot), 1_000e6);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(0, 0, 0);
        p.steps[2].callData =
            abi.encodeWithSelector(MockSwap.swap.selector, address(weth), address(usdc), 30 ether, 99_800e6);

        p.check.minFinalBalance[0] = 0;
        p.check.minProfitDelta = new uint256[](1);
        p.check.minProfitDelta[0] = 500e6;
        p.check.useStartBalance = true;

        vm.prank(executor);
        vm.expectRevert(
            abi.encodeWithSelector(
                MultiLegMorphoNativeArb.BalanceCheckFailed.selector, address(usdc), 100_800e6, 101_500e6
            )
        );
        bot.executeArb(p);
    }

    function test_startBalanceBaselineHappyPath() public {
        usdc.mint(address(bot), 1_000e6);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(0, 0, 0);
        p.check.minFinalBalance[0] = 0;
        p.check.minProfitDelta = new uint256[](1);
        p.check.minProfitDelta[0] = 500e6;
        p.check.useStartBalance = true;

        vm.prank(executor);
        bot.executeArb(p);
        assertEq(usdc.balanceOf(profitReceiver), 1_500e6, "baseline plus profit swept");
    }

    function test_pausedBlocksExecution() public {
        vm.prank(owner);
        bot.setPaused(true);
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(100_500e6, 0, 0);
        vm.prank(executor);
        vm.expectRevert(MultiLegMorphoNativeArb.Paused.selector);
        bot.executeArb(p);
    }

    function test_multiTokenProfitBasket() public {
        // Leave leftover WETH as part of the profit basket (under-sell on outlet
        // but keep some WETH), check both USDC and WETH minimums.
        MultiLegMorphoNativeArb.ExecuteParams memory p = _profitableParams(0, 0, 0);
        // Only sell 29 WETH on the outlet, keep 1 WETH as basket profit.
        uint256 sellWeth = 29 ether;
        p.steps[2].callData =
            abi.encodeWithSelector(MockSwap.swap.selector, address(weth), address(usdc), sellWeth, 100_400e6);
        p.steps[2].approveAmount = sellWeth;

        address[] memory checkTokens = new address[](2);
        checkTokens[0] = address(usdc);
        checkTokens[1] = address(weth);
        uint256[] memory mins = new uint256[](2);
        mins[0] = 100_400e6; // includes 100_000 repay + 400 profit
        mins[1] = 1 ether; // leftover WETH basket profit
        p.check.tokens = checkTokens;
        p.check.minFinalBalance = mins;

        vm.prank(executor);
        bot.executeArb(p);
        assertEq(usdc.balanceOf(profitReceiver), 400e6, "usdc profit");
        assertEq(weth.balanceOf(profitReceiver), 1 ether, "weth basket profit");
        // unused wethOut - sellWeth = 1 ether swept; bot empty
        assertEq(weth.balanceOf(address(bot)), 0);
    }
}

// ─── Mocks ──────────────────────────────────────────────────────────────────

contract MockMorpho {
    function flashLoan(address token, uint256 assets, bytes calldata data) external {
        MockERC20(token).transfer(msg.sender, assets);
        IMorphoFlashLoanCallback(msg.sender).onMorphoFlashLoan(assets, data);
        // Pull repayment (requires prior approval) - reverts if not repaid.
        require(MockERC20(token).transferFrom(msg.sender, address(this), assets), "repay");
    }
}

/// Generic mock venue: pulls `amountIn` of tokenIn via transferFrom, sends
/// `amountOut` of tokenOut. Models any swap leg (DEX / PSM / Native outlet).
contract MockSwap {
    function swap(address tokenIn, address tokenOut, uint256 amountIn, uint256 amountOut) external {
        require(MockERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn), "in");
        require(MockERC20(tokenOut).transfer(msg.sender, amountOut), "out");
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
