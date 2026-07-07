// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {NativeCurveRouterCallbackArb} from "../src/NativeCurveRouterCallbackArb.sol";

/**
 * @notice Deploys the Curve-enabled router/split callback executor.
 *
 * After deployment, copy the printed address into .env as:
 *   CALLBACK_CURVE_ROUTER_ARBITRAGE_CONTRACT_ADDRESS=<address>
 */
contract DeployNativeCurveRouterCallback is Script {
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;

    function run() external {
        uint256 pk = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(pk);

        NativeCurveRouterCallbackArb bot = new NativeCurveRouterCallbackArb(WETH);

        vm.stopBroadcast();

        console2.log("NativeCurveRouterCallbackArb deployed at:", address(bot));
        console2.log(">> Add to .env: CALLBACK_CURVE_ROUTER_ARBITRAGE_CONTRACT_ADDRESS=", address(bot));
    }
}
