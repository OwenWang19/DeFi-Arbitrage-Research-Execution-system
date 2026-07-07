// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {NativeMorphoAggregatorArb} from "../src/NativeMorphoAggregatorArb.sol";

contract DeployNativeMorphoAggregator is Script {
    address constant MORPHO_BLUE = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;
    address constant USDC = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant ONEINCH_ROUTER_V6 = 0x111111125421cA6dc452d289314280a0f8842A65;

    function run() external {
        vm.startBroadcast();
        NativeMorphoAggregatorArb arb = new NativeMorphoAggregatorArb(MORPHO_BLUE, USDC, WETH);
        arb.setAggregatorRouter(ONEINCH_ROUTER_V6, true);
        vm.stopBroadcast();

        console2.log("NativeMorphoAggregatorArb deployed at:", address(arb));
        console2.log("Owner:", arb.owner());
        console2.log(">> Add to .env: AGG_CONTRACT_ADDRESS=", address(arb));
    }
}
