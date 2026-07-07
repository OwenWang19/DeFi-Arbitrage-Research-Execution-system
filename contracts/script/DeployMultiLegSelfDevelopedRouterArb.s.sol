// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {MultiLegSelfDevelopedRouterArb} from "../src/MultiLegSelfDevelopedRouterArb.sol";

/**
 * @title DeployMultiLegSelfDevelopedRouterArb
 * @notice Deploys the isolated self-developed router executor and seeds the
 *         allowlists for the first live/shadow scope:
 *         - UniV3 USDC/WETH direct pools: 1bp, 5bp, 30bp
 *         - UniV3 DAI/WETH virtual USDC pools via LitePSM: 1bp, 5bp, 30bp
 *         - Native firm-quote router target observed in current diagnostics
 */
contract DeployMultiLegSelfDevelopedRouterArb is Script {
    address constant MORPHO_BLUE = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant USDC = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;
    address constant DAI = 0x6B175474E89094C44Da98b954EedeAC495271d0F;
    address constant LITE_PSM_USDC = 0xf6e72Db5454dd049d0788e411b06CfAF16853042;

    address constant EXECUTOR_WALLET = 0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8;
    address constant NATIVE_FIRM_QUOTE_ROUTER = 0xa540ec8C73322200d68E1B86c471A5C850854f22;

    address constant UNIV3_USDC_WETH_005 = 0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640;
    address constant UNIV3_USDC_WETH_030 = 0x8ad599c3A0ff1De082011EFDDc58f1908eb6e6D8;
    address constant UNIV3_USDC_WETH_001 = 0xE0554a476A092703abdB3Ef35c80e0D76d32939F;

    address constant UNIV3_DAI_WETH_005 = 0x60594a405d53811d3BC4766596EFD80fd545A270;
    address constant UNIV3_DAI_WETH_030 = 0x769DB46F39C42ee7AD5f71F4167c47EdD281E767;
    address constant UNIV3_DAI_WETH_001 = 0xC2e9F25Be6257c210d7Adf0D4Cd6E3E881ba25f8;

    function run() external {
        vm.startBroadcast();
        MultiLegSelfDevelopedRouterArb arb =
            new MultiLegSelfDevelopedRouterArb(MORPHO_BLUE, WETH, USDC, DAI, LITE_PSM_USDC);

        arb.setAuthorizedExecutor(EXECUTOR_WALLET, true);
        arb.setNativeRouter(NATIVE_FIRM_QUOTE_ROUTER, true);

        arb.setUniPool(UNIV3_USDC_WETH_005, true);
        arb.setUniPool(UNIV3_USDC_WETH_030, true);
        arb.setUniPool(UNIV3_USDC_WETH_001, true);
        arb.setUniPool(UNIV3_DAI_WETH_005, true);
        arb.setUniPool(UNIV3_DAI_WETH_030, true);
        arb.setUniPool(UNIV3_DAI_WETH_001, true);

        vm.stopBroadcast();

        console2.log("MultiLegSelfDevelopedRouterArb deployed at:", address(arb));
        console2.log("Owner:", arb.owner());
        console2.log("Executor/profitReceiver wallet:", EXECUTOR_WALLET);
        console2.log("Native firm quote router allowlisted:", NATIVE_FIRM_QUOTE_ROUTER);
        console2.log(">> Add to .env: MULTILEG_SELF_DEVELOPED_ROUTER_CONTRACT_ADDRESS=", address(arb));
    }
}
