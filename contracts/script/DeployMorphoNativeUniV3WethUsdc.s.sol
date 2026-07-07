// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {MorphoNativeUniV3WethUsdcArb} from "../src/MorphoNativeUniV3WethUsdcArb.sol";

contract DeployMorphoNativeUniV3WethUsdc is Script {
    address constant MORPHO_BLUE = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant USDC = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;

    address constant UNIV3_WETH_USDC_005 = 0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640;
    address constant UNIV3_WETH_USDC_001 = 0xE0554a476A092703abdB3Ef35c80e0D76d32939F;

    function run() external {
        vm.startBroadcast();
        MorphoNativeUniV3WethUsdcArb arb =
            new MorphoNativeUniV3WethUsdcArb(MORPHO_BLUE, WETH, USDC);

        arb.setUniPool(UNIV3_WETH_USDC_005, true);
        arb.setUniPool(UNIV3_WETH_USDC_001, true);

        vm.stopBroadcast();

        console2.log("MorphoNativeUniV3WethUsdcArb deployed at:", address(arb));
        console2.log("Owner:", arb.owner());
        console2.log(">> Add to .env: MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS=", address(arb));
        console2.log(">> TODO: setNativeRouter(nativeRouterTarget,true) after observing firm quote target");
    }
}
