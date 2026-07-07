// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IERC20} from "./interfaces/IERC20.sol";
import {IMorphoBlue, IMorphoFlashLoanCallback} from "./interfaces/IMorphoBlue.sol";

/**
 * @title MultiLegMorphoNativeArb
 * @notice Independent, generic multi-leg arbitrage executor for the
 *         "many small edges chained together" thesis (Template Family A/B in
 *         docs/strategies/multileg-morpho-native.md).
 *
 *         This contract is deliberately NOT coupled to any single venue. It
 *         executes an arbitrary, owner-approved list of `RouteStep`s inside an
 *         optional Morpho Blue flash-loan callback, then enforces a multi-token
 *         post-trade balance / profit-basket check before sweeping everything
 *         back to a profit receiver.
 *
 *         Design goals (see strategy doc):
 *           - Morpho Blue flash liquidity (free flash loan) OR pure pre-funded
 *             working-capital mode (flash.amount == 0).
 *           - Pre-funded working capital that is swept home at the end.
 *           - Multi-token profit accounting (a "profit basket", not one token).
 *           - Native PMM / CreditVault as a normal allowlisted leg target.
 *           - Direct builder payment (coinbase or explicit builder address),
 *             hard-bounded per execution.
 *
 *         Safety model:
 *           - Only owner or an authorized executor may run a route.
 *           - Every step target must be allowlisted. Every token that is
 *             approved or balance-checked must be allowlisted. Selectors can be
 *             optionally allowlisted.
 *           - Approvals are exact and reset to zero after each step, never
 *             unbounded to unknown targets.
 *           - No delegatecall anywhere. Only plain CALL to allowlisted targets.
 *           - The flash loan must be repaid (Morpho pulls it) or the tx reverts.
 *           - The post-trade balance / profit check must pass or the tx reverts.
 *
 *         This is an isolated line. It does not import or mutate any existing
 *         callback router, curve router, or aggregator strategy code.
 */
contract MultiLegMorphoNativeArb is IMorphoFlashLoanCallback {
    // ─── Immutable config ──────────────────────────────────────────────────
    address public immutable owner;
    IMorphoBlue public immutable morpho;

    // ─── Allowlists / auth ─────────────────────────────────────────────────
    mapping(address executor => bool) public authorizedExecutor;
    mapping(address target => bool) public allowedTarget;
    mapping(address spender => bool) public allowedSpender;
    mapping(address token => bool) public allowedToken;
    mapping(bytes4 selector => bool) public allowedSelector;

    bool public selectorCheckEnabled;
    bool public paused;

    // ─── Reentrancy / flow guards ──────────────────────────────────────────
    bool private _locked;
    bool private _inExecution;

    // ─── Route data structures ─────────────────────────────────────────────

    /**
     * @param target          Contract to call (must be allowlisted).
     * @param value           ETH value forwarded with the call.
     * @param callData        ABI-encoded calldata for `target`.
     * @param approveToken    Token to approve before the call (0 = no approval).
     * @param approveSpender  Spender to approve (must be allowlisted spender).
     * @param approveAmount   Exact approval amount, reset to 0 after the call.
     * @param descriptionHash Optional off-chain metadata hash for audit/log.
     */
    struct RouteStep {
        address target;
        uint256 value;
        bytes callData;
        address approveToken;
        address approveSpender;
        uint256 approveAmount;
        bytes32 descriptionHash;
    }

    /**
     * @param tokens          Tokens whose final balance is checked. ERC20 tokens
     *                        must be allowlisted; address(0) checks native ETH.
     * @param minFinalBalance Absolute per-token floor after the route, evaluated
     *                        while the borrowed flash amount is still held.
     * @param profitReceiver  Address that receives swept balances.
     * @param sweepTokens     Tokens swept to profitReceiver at the end. Use
     *                        address(0) to also sweep native ETH.
     * @param minProfitDelta  Per-token minimum increase over the execution-start
     *                        balance when useStartBalance is true.
     * @param useStartBalance If true, execution snapshots each token balance
     *                        before receiving flash liquidity and requires:
     *                        final >= start + minProfitDelta + flashRepayIfSameToken.
     */
    struct BalanceCheck {
        address[] tokens;
        uint256[] minFinalBalance;
        address profitReceiver;
        address[] sweepTokens;
        uint256[] minProfitDelta;
        bool useStartBalance;
    }

    /**
     * @param flashToken          Flash-loan asset (e.g. USDC). Ignored if amount 0.
     * @param flashAmount         Flash-loan amount. 0 = working-capital-only mode.
     * @param steps               Ordered route legs.
     * @param check               Post-trade balance / profit-basket gate + sweep.
     * @param builderRecipient    Direct builder payment recipient. 0 = block.coinbase.
     * @param builderPaymentWei   ETH paid to the builder after settlement.
     * @param maxBuilderPaymentWei Hard cap; builderPaymentWei must be <= this.
     * @param deadline            Unix expiry, 0 = no deadline.
     * @param requiredTarget       Optional target that must appear in steps. This
     *                             is the light on-chain guard for Native-required
     *                             routes; 0 disables the guard.
     */
    struct ExecuteParams {
        address flashToken;
        uint256 flashAmount;
        RouteStep[] steps;
        BalanceCheck check;
        address builderRecipient;
        uint256 builderPaymentWei;
        uint256 maxBuilderPaymentWei;
        uint256 deadline;
        address requiredTarget;
    }

    // ─── Events ────────────────────────────────────────────────────────────
    event AuthorizedExecutorSet(address indexed executor, bool allowed);
    event AllowedTargetSet(address indexed target, bool allowed);
    event AllowedSpenderSet(address indexed spender, bool allowed);
    event AllowedTokenSet(address indexed token, bool allowed);
    event AllowedSelectorSet(bytes4 indexed selector, bool allowed);
    event SelectorCheckSet(bool enabled);
    event PausedSet(bool paused);

    event RouteExecuted(
        address indexed executor,
        address indexed flashToken,
        uint256 flashAmount,
        uint256 stepCount,
        uint256 builderPaymentWei
    );
    event StepExecuted(uint256 indexed index, address indexed target, uint256 value, bytes32 descriptionHash);
    event ProfitChecked(address indexed profitReceiver, uint256 tokenCount);
    event Swept(address indexed token, address indexed to, uint256 amount);
    event BuilderPayment(address indexed recipient, uint256 amount);

    // ─── Errors ────────────────────────────────────────────────────────────
    error Unauthorized();
    error Reentrant();
    error Paused();
    error Expired();
    error NotInExecution();
    error InvalidCaller();
    error InvalidParams();
    error TargetNotAllowed(address target);
    error SpenderNotAllowed(address spender);
    error TokenNotAllowed(address token);
    error SelectorNotAllowed(bytes4 selector);
    error BuilderPaymentTooHigh(uint256 amount, uint256 cap);
    error RequiredTargetMissing(address target);
    error StepCallFailed(uint256 index, bytes ret);
    error BalanceCheckFailed(address token, uint256 actual, uint256 minimum);
    error LengthMismatch();
    error TokenCallFailed(address token, bytes data);
    error ETHTransferFailed();
    error BuilderPaymentFailed();

    // ─── Modifiers ─────────────────────────────────────────────────────────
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

    constructor(address _morpho) {
        if (_morpho == address(0)) revert InvalidParams();
        owner = msg.sender;
        morpho = IMorphoBlue(_morpho);
    }

    receive() external payable {}

    // ─── Admin: allowlists ─────────────────────────────────────────────────

    function setAuthorizedExecutor(address executor, bool allowed) external onlyOwner {
        authorizedExecutor[executor] = allowed;
        emit AuthorizedExecutorSet(executor, allowed);
    }

    function setAllowedTarget(address target, bool allowed) external onlyOwner {
        allowedTarget[target] = allowed;
        emit AllowedTargetSet(target, allowed);
    }

    function setAllowedTargets(address[] calldata targets, bool allowed) external onlyOwner {
        for (uint256 i = 0; i < targets.length; ++i) {
            allowedTarget[targets[i]] = allowed;
            emit AllowedTargetSet(targets[i], allowed);
        }
    }

    function setAllowedSpender(address spender, bool allowed) external onlyOwner {
        allowedSpender[spender] = allowed;
        emit AllowedSpenderSet(spender, allowed);
    }

    function setAllowedSpenders(address[] calldata spenders, bool allowed) external onlyOwner {
        for (uint256 i = 0; i < spenders.length; ++i) {
            allowedSpender[spenders[i]] = allowed;
            emit AllowedSpenderSet(spenders[i], allowed);
        }
    }

    function setAllowedToken(address token, bool allowed) external onlyOwner {
        allowedToken[token] = allowed;
        emit AllowedTokenSet(token, allowed);
    }

    function setAllowedTokens(address[] calldata tokens, bool allowed) external onlyOwner {
        for (uint256 i = 0; i < tokens.length; ++i) {
            allowedToken[tokens[i]] = allowed;
            emit AllowedTokenSet(tokens[i], allowed);
        }
    }

    function setAllowedSelector(bytes4 selector, bool allowed) external onlyOwner {
        allowedSelector[selector] = allowed;
        emit AllowedSelectorSet(selector, allowed);
    }

    function setAllowedSelectors(bytes4[] calldata selectors, bool allowed) external onlyOwner {
        for (uint256 i = 0; i < selectors.length; ++i) {
            allowedSelector[selectors[i]] = allowed;
            emit AllowedSelectorSet(selectors[i], allowed);
        }
    }

    function setSelectorCheckEnabled(bool enabled) external onlyOwner {
        selectorCheckEnabled = enabled;
        emit SelectorCheckSet(enabled);
    }

    function setPaused(bool value) external onlyOwner {
        paused = value;
        emit PausedSet(value);
    }

    // ─── Execution entrypoint ──────────────────────────────────────────────

    /**
     * @notice Execute a multi-leg route, optionally wrapped in a Morpho flash
     *         loan. Defaults to a normal CALL flow; nothing here submits to a
     *         relay or builder automatically. The caller (off-chain executor)
     *         is responsible for shadow/fork simulation before live submission.
     */
    function executeArb(ExecuteParams calldata p) external payable onlyAuthorized nonReentrant {
        if (paused) revert Paused();
        if (p.deadline != 0 && block.timestamp > p.deadline) revert Expired();
        if (p.builderPaymentWei > p.maxBuilderPaymentWei) {
            revert BuilderPaymentTooHigh(p.builderPaymentWei, p.maxBuilderPaymentWei);
        }
        _validateBalanceCheckShape(p.check);
        if (p.requiredTarget != address(0)) {
            _requireStepTarget(p.steps, p.requiredTarget);
        }

        uint256[] memory startBalances = _snapshotBalances(p.check);

        if (p.flashAmount > 0) {
            if (!allowedToken[p.flashToken]) revert TokenNotAllowed(p.flashToken);
            _inExecution = true;
            // Morpho calls onMorphoFlashLoan during this call; steps + repay +
            // balance check happen there. Repayment is pulled after callback.
            morpho.flashLoan(p.flashToken, p.flashAmount, abi.encode(p, startBalances));
            _inExecution = false;
        } else {
            // Working-capital-only mode: no flash loan, no repay approval.
            _runSteps(p.steps);
            _checkBalances(p.check, startBalances, address(0), 0);
        }

        // Settlement happens only after the flash loan (if any) is fully repaid,
        // so we never sweep or bribe with borrowed funds.
        _payBuilder(p.builderRecipient, p.builderPaymentWei);
        _sweep(p.check);

        emit RouteExecuted(msg.sender, p.flashToken, p.flashAmount, p.steps.length, p.builderPaymentWei);
    }

    /// @inheritdoc IMorphoFlashLoanCallback
    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        if (msg.sender != address(morpho)) revert InvalidCaller();
        if (!_inExecution) revert NotInExecution();

        (ExecuteParams memory p, uint256[] memory startBalances) = abi.decode(data, (ExecuteParams, uint256[]));
        if (assets != p.flashAmount) revert InvalidParams();

        _runStepsMem(p.steps);

        // Approve Morpho to pull the repayment after this callback returns.
        _safeApprove(p.flashToken, address(morpho), assets);

        // Balance/profit gate is evaluated while the borrowed `assets` are still
        // held; baseline mode automatically adds the flash repay for flashToken.
        _checkBalancesMem(p.check, startBalances, p.flashToken, assets);
    }

    // ─── Step execution (calldata + memory variants) ───────────────────────

    function _runSteps(RouteStep[] calldata steps) internal {
        for (uint256 i = 0; i < steps.length; ++i) {
            RouteStep calldata s = steps[i];
            _validateStep(s.target, s.approveToken, s.approveSpender, s.callData);

            if (s.approveToken != address(0)) {
                _safeApprove(s.approveToken, s.approveSpender, s.approveAmount);
            }
            (bool ok, bytes memory ret) = s.target.call{value: s.value}(s.callData);
            if (!ok) revert StepCallFailed(i, ret);
            if (s.approveToken != address(0)) {
                _safeApprove(s.approveToken, s.approveSpender, 0);
            }
            emit StepExecuted(i, s.target, s.value, s.descriptionHash);
        }
    }

    function _runStepsMem(RouteStep[] memory steps) internal {
        for (uint256 i = 0; i < steps.length; ++i) {
            RouteStep memory s = steps[i];
            _validateStep(s.target, s.approveToken, s.approveSpender, s.callData);

            if (s.approveToken != address(0)) {
                _safeApprove(s.approveToken, s.approveSpender, s.approveAmount);
            }
            (bool ok, bytes memory ret) = s.target.call{value: s.value}(s.callData);
            if (!ok) revert StepCallFailed(i, ret);
            if (s.approveToken != address(0)) {
                _safeApprove(s.approveToken, s.approveSpender, 0);
            }
            emit StepExecuted(i, s.target, s.value, s.descriptionHash);
        }
    }

    function _validateStep(address target, address approveToken, address approveSpender, bytes memory callData)
        internal
        view
    {
        if (!allowedTarget[target]) revert TargetNotAllowed(target);
        if (approveToken != address(0)) {
            if (!allowedToken[approveToken]) revert TokenNotAllowed(approveToken);
            if (!allowedSpender[approveSpender]) revert SpenderNotAllowed(approveSpender);
        }
        if (selectorCheckEnabled) {
            if (callData.length < 4) revert SelectorNotAllowed(bytes4(0));
            bytes4 selector = bytes4(callData[0]) | (bytes4(callData[1]) >> 8) | (bytes4(callData[2]) >> 16)
                | (bytes4(callData[3]) >> 24);
            if (!allowedSelector[selector]) revert SelectorNotAllowed(selector);
        }
    }

    function _validateBalanceCheckShape(BalanceCheck calldata c) internal pure {
        if (c.tokens.length != c.minFinalBalance.length) revert LengthMismatch();
        if (c.useStartBalance) {
            if (c.tokens.length != c.minProfitDelta.length) revert LengthMismatch();
        } else if (c.minProfitDelta.length != 0 && c.tokens.length != c.minProfitDelta.length) {
            revert LengthMismatch();
        }
    }

    function _requireStepTarget(RouteStep[] calldata steps, address requiredTarget) internal pure {
        for (uint256 i = 0; i < steps.length; ++i) {
            if (steps[i].target == requiredTarget) return;
        }
        revert RequiredTargetMissing(requiredTarget);
    }

    function _snapshotBalances(BalanceCheck calldata c) internal view returns (uint256[] memory startBalances) {
        startBalances = new uint256[](c.tokens.length);
        if (!c.useStartBalance) return startBalances;
        for (uint256 i = 0; i < c.tokens.length; ++i) {
            address token = c.tokens[i];
            if (token != address(0) && !allowedToken[token]) revert TokenNotAllowed(token);
            startBalances[i] = _balanceOf(token);
        }
    }

    // ─── Balance / profit check (calldata + memory variants) ───────────────

    function _checkBalances(
        BalanceCheck calldata c,
        uint256[] memory startBalances,
        address flashToken,
        uint256 flashAmount
    ) internal {
        for (uint256 i = 0; i < c.tokens.length; ++i) {
            address token = c.tokens[i];
            if (token != address(0) && !allowedToken[token]) revert TokenNotAllowed(token);
            uint256 bal = _balanceOf(token);
            uint256 minimum = _minimumBalance(c, startBalances, i, token, flashToken, flashAmount);
            if (bal < minimum) revert BalanceCheckFailed(token, bal, minimum);
        }
        emit ProfitChecked(c.profitReceiver, c.tokens.length);
    }

    function _checkBalancesMem(
        BalanceCheck memory c,
        uint256[] memory startBalances,
        address flashToken,
        uint256 flashAmount
    ) internal {
        for (uint256 i = 0; i < c.tokens.length; ++i) {
            address token = c.tokens[i];
            if (token != address(0) && !allowedToken[token]) revert TokenNotAllowed(token);
            uint256 bal = _balanceOf(token);
            uint256 minimum = _minimumBalanceMem(c, startBalances, i, token, flashToken, flashAmount);
            if (bal < minimum) revert BalanceCheckFailed(token, bal, minimum);
        }
        emit ProfitChecked(c.profitReceiver, c.tokens.length);
    }

    function _minimumBalance(
        BalanceCheck calldata c,
        uint256[] memory startBalances,
        uint256 i,
        address token,
        address flashToken,
        uint256 flashAmount
    ) internal pure returns (uint256 minimum) {
        minimum = c.minFinalBalance[i];
        if (c.useStartBalance) {
            uint256 baselineMinimum = startBalances[i] + c.minProfitDelta[i];
            if (token == flashToken) baselineMinimum += flashAmount;
            if (baselineMinimum > minimum) minimum = baselineMinimum;
        }
    }

    function _minimumBalanceMem(
        BalanceCheck memory c,
        uint256[] memory startBalances,
        uint256 i,
        address token,
        address flashToken,
        uint256 flashAmount
    ) internal pure returns (uint256 minimum) {
        minimum = c.minFinalBalance[i];
        if (c.useStartBalance) {
            uint256 baselineMinimum = startBalances[i] + c.minProfitDelta[i];
            if (token == flashToken) baselineMinimum += flashAmount;
            if (baselineMinimum > minimum) minimum = baselineMinimum;
        }
    }

    // ─── Settlement: builder payment + multi-token sweep ───────────────────

    function _payBuilder(address recipient, uint256 amount) internal {
        if (amount == 0) return;
        address to = recipient == address(0) ? block.coinbase : recipient;
        (bool ok,) = payable(to).call{value: amount}("");
        if (!ok) revert BuilderPaymentFailed();
        emit BuilderPayment(to, amount);
    }

    function _sweep(BalanceCheck calldata c) internal {
        address to = c.profitReceiver;
        if (to == address(0)) return;
        for (uint256 i = 0; i < c.sweepTokens.length; ++i) {
            address token = c.sweepTokens[i];
            if (token == address(0)) {
                uint256 ethBal = address(this).balance;
                if (ethBal > 0) {
                    (bool ok,) = payable(to).call{value: ethBal}("");
                    if (!ok) revert ETHTransferFailed();
                    emit Swept(address(0), to, ethBal);
                }
            } else {
                uint256 bal = IERC20(token).balanceOf(address(this));
                if (bal > 0) {
                    _callToken(token, abi.encodeWithSelector(IERC20.transfer.selector, to, bal));
                    emit Swept(token, to, bal);
                }
            }
        }
    }

    // ─── Owner rescue ──────────────────────────────────────────────────────

    function rescueToken(address token, address to, uint256 amount) external onlyOwner {
        _callToken(token, abi.encodeWithSelector(IERC20.transfer.selector, to, amount));
        emit Swept(token, to, amount);
    }

    function rescueETH(address to, uint256 amount) external onlyOwner {
        (bool ok,) = payable(to).call{value: amount}("");
        if (!ok) revert ETHTransferFailed();
        emit Swept(address(0), to, amount);
    }

    // ─── Internal token helpers ────────────────────────────────────────────

    /// @dev Exact-amount approval. Resets to 0 first so non-standard tokens
    ///      (e.g. USDT) that forbid nonzero->nonzero changes are always safe.
    function _safeApprove(address token, address spender, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(IERC20.approve.selector, spender, 0));
        if (amount > 0) {
            _callToken(token, abi.encodeWithSelector(IERC20.approve.selector, spender, amount));
        }
    }

    function _callToken(address token, bytes memory data) internal {
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok || (ret.length != 0 && !abi.decode(ret, (bool)))) {
            revert TokenCallFailed(token, data);
        }
    }

    function _balanceOf(address token) internal view returns (uint256) {
        if (token == address(0)) return address(this).balance;
        return IERC20(token).balanceOf(address(this));
    }
}
