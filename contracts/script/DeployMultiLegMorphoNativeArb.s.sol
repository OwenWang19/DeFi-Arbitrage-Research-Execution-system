// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {MultiLegMorphoNativeArb} from "../src/MultiLegMorphoNativeArb.sol";

/**
 * @title DeployMultiLegMorphoNativeArb
 * @notice Deploys the independent multi-leg Morpho/Native arbitrage executor and
 *         seeds the allowlists with mainnet venue addresses confirmed from
 *         official docs / Etherscan (see docs/strategies/multileg-morpho-native.md).
 *
 *         Native PMM/CreditVault router targets and aggregator approval spenders
 *         are intentionally left to be added via setAllowed* after deployment,
 *         because the exact Native router target comes from the firm-quote
 *         response and aggregator spender/calldata is sourced per-quote.
 */
contract DeployMultiLegMorphoNativeArb is Script {
    // Core infra
    address constant MORPHO_BLUE = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;

    // Tokens
    address constant USDC = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;
    address constant USDT = 0xdAC17F958D2ee523a2206206994597C13D831ec7;
    address constant DAI = 0x6B175474E89094C44Da98b954EedeAC495271d0F;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;

    // Venue targets
    address constant LIFI_DIAMOND = 0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE;
    address constant LITE_PSM_USDC = 0xf6e72Db5454dd049d0788e411b06CfAF16853042;
    address constant UNIV3_ROUTER = 0xE592427A0AEce92De3Edee1F18E0157C05861564; // SwapRouter
    address constant UNIV3_ROUTER02 = 0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45; // SwapRouter02
    address constant UNIV4_POOL_MANAGER = 0x000000000004444c5dc75cB358380D2e3dE08A90;
    address constant ONEINCH_V6 = 0x111111125421cA6dc452d289314280a0f8842A65;
    address constant ZEROX_ALLOWANCE_HOLDER = 0x0000000000001fF3684f28c67538d4D072C22734;
    address constant OKX_ROUTER = 0x5E1f62Dac767b0491e3CE72469C217365D5B48cC; // DexAggregator
    address constant OKX_DEX_ROUTER = 0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183; // OKX DexRouter quote target
    address constant OKX_TOKEN_APPROVE = 0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f; // DexAggregatorCore approval

    function run() external {
        vm.startBroadcast();
        MultiLegMorphoNativeArb arb = new MultiLegMorphoNativeArb(MORPHO_BLUE);

        // Tokens (approve + balance-check eligible)
        address[] memory tokens = new address[](4);
        tokens[0] = USDC;
        tokens[1] = USDT;
        tokens[2] = DAI;
        tokens[3] = WETH;
        arb.setAllowedTokens(tokens, true);

        // Step targets that we can safely allowlist now.
        address[] memory targets = new address[](9);
        targets[0] = LIFI_DIAMOND;
        targets[1] = LITE_PSM_USDC;
        targets[2] = UNIV3_ROUTER;
        targets[3] = UNIV3_ROUTER02;
        targets[4] = UNIV4_POOL_MANAGER;
        targets[5] = ONEINCH_V6;
        targets[6] = ZEROX_ALLOWANCE_HOLDER;
        targets[7] = OKX_ROUTER;
        targets[8] = OKX_DEX_ROUTER;
        arb.setAllowedTargets(targets, true);

        // Approval spenders (some differ from the call target).
        address[] memory spenders = new address[](7);
        spenders[0] = LIFI_DIAMOND;
        spenders[1] = LITE_PSM_USDC;
        spenders[2] = UNIV3_ROUTER;
        spenders[3] = UNIV3_ROUTER02;
        spenders[4] = ONEINCH_V6;
        spenders[5] = ZEROX_ALLOWANCE_HOLDER;
        spenders[6] = OKX_TOKEN_APPROVE;
        arb.setAllowedSpenders(spenders, true);

        vm.stopBroadcast();

        console2.log("MultiLegMorphoNativeArb deployed at:", address(arb));
        console2.log("Owner:", arb.owner());
        console2.log(">> Add to .env: MULTILEG_CONTRACT_ADDRESS=", address(arb));
        console2.log(">> TODO: setAllowedTarget(nativeRouterTarget,true) once confirmed from firm-quote");
        console2.log(">> TODO: setAllowedSpender(nativeRouterTarget,true) for the WETH->Native leg");
        console2.log(">> TODO: setAuthorizedExecutor(executorEOA,true)");
    }
}
