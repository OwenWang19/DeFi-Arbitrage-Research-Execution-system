// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {NativeUniCallbackArb} from "../src/NativeUniCallbackArb.sol";

/**
 * @notice Deploys the standalone Uniswap V3 callback executor.
 * @dev This script only deploys the callback-based arbitrage contract. It does
 *      not deploy or configure the Python monitor, Native API credentials, or
 *      Flashbots/builder submission path.
 *
 * After deployment, copy the printed address into .env as:
 *   CALLBACK_ARBITRAGE_CONTRACT_ADDRESS=<address>
 */
contract DeployNativeUniCallback is Script {
    /// @notice Canonical WETH address on Ethereum mainnet.
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;

    /// @notice Historical quote token passed to the constructor.
    /// @dev The deployed contract can still execute USDC opportunities because
    ///      executeCallbackArb receives profitToken/nativeTokenIn per call.
    address constant USDT = 0xdAC17F958D2ee523a2206206994597C13D831ec7;

    /// @notice Broadcasts deployment using PRIVATE_KEY from the environment.
    function run() external {
        // Foundry reads PRIVATE_KEY from .env / process env. This should be
        // the wallet that will become owner of NativeUniCallbackArb.
        uint256 pk = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(pk);

        // owner is set to msg.sender inside the constructor, i.e. the deployer.
        NativeUniCallbackArb bot = new NativeUniCallbackArb(WETH, USDT);

        vm.stopBroadcast();

        // Printed address is consumed by the off-chain callback monitor.
        console2.log("NativeUniCallbackArb deployed at:", address(bot));
        console2.log(">> Add to .env: CALLBACK_ARBITRAGE_CONTRACT_ADDRESS=", address(bot));
    }
}
