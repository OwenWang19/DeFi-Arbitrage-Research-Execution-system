// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {NativeRouterCallbackArb} from "../src/NativeRouterCallbackArb.sol";

/**
 * @notice Deploys the router/split callback executor.
 *
 * After deployment, copy the printed address into .env as:
 *   CALLBACK_ROUTER_ARBITRAGE_CONTRACT_ADDRESS=<address>
 */
contract DeployNativeRouterCallback is Script {
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;

    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(pk);

        NativeRouterCallbackArb bot = new NativeRouterCallbackArb(WETH);

        vm.stopBroadcast();

        console2.log("NativeRouterCallbackArb deployed at:", address(bot));
        console2.log(">> Add to .env: CALLBACK_ROUTER_ARBITRAGE_CONTRACT_ADDRESS=", address(bot));
    }
}
