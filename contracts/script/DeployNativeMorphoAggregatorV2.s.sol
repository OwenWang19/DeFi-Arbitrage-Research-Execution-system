// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {NativeMorphoAggregatorArbV2} from "../src/NativeMorphoAggregatorArbV2.sol";

contract DeployNativeMorphoAggregatorV2 is Script {
    address constant MORPHO_BLUE = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;
    address constant USDC = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant ONEINCH_ROUTER_V6 = 0x111111125421cA6dc452d289314280a0f8842A65;
    address constant ZEROX_ALLOWANCE_HOLDER = 0x0000000000001fF3684f28c67538d4D072C22734;
    address constant OKX_ROUTER = 0x5E1f62Dac767b0491e3CE72469C217365D5B48cC;
    address constant OKX_APPROVAL = 0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f;

    function run() external {
        vm.startBroadcast();
        NativeMorphoAggregatorArbV2 arb = new NativeMorphoAggregatorArbV2(MORPHO_BLUE, USDC, WETH);
        arb.setAggregatorRouter(ONEINCH_ROUTER_V6, true);
        arb.setAggregatorSpender(ONEINCH_ROUTER_V6, true);
        arb.setAggregatorRouter(ZEROX_ALLOWANCE_HOLDER, true);
        arb.setAggregatorSpender(ZEROX_ALLOWANCE_HOLDER, true);
        arb.setAggregatorRouter(OKX_ROUTER, true);
        arb.setAggregatorSpender(OKX_APPROVAL, true);
        vm.stopBroadcast();

        console2.log("NativeMorphoAggregatorArbV2 deployed at:", address(arb));
        console2.log("Owner:", arb.owner());
        console2.log(">> Add to .env: AGG_CONTRACT_ADDRESS=", address(arb));
        console2.log(">> Add to .env: AGG_SUPPORTS_SEPARATE_SPENDER=1");
    }
}
