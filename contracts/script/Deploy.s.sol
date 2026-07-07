// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {ArbitrageBot}     from "../src/ArbitrageBot.sol";

/**
 * @notice Deploys ArbitrageBot to Ethereum mainnet.
 *
 * Usage:
 *   forge script contracts/script/Deploy.s.sol \
 *     --rpc-url $ETH_RPC_HTTP          \
 *     --private-key $PRIVATE_KEY       \
 *     --broadcast                      \
 *     --verify                         \
 *     --etherscan-api-key $ETHERSCAN_API_KEY
 *
 * After deployment, copy the printed address into .env as ARBITRAGE_CONTRACT_ADDRESS.
 */
contract Deploy is Script {
    // Mainnet constants — must match config/settings.py
    address constant AAVE_POOL   = 0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2;
    address constant SWAP_ROUTER = 0xE592427A0AEce92De3Edee1F18E0157C05861564;
    address constant WETH        = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant USDT        = 0xdAC17F958D2ee523a2206206994597C13D831ec7;

    function run() external {
        vm.startBroadcast();

        ArbitrageBot bot = new ArbitrageBot(AAVE_POOL, SWAP_ROUTER, WETH, USDT);

        console2.log("ArbitrageBot deployed at:", address(bot));
        console2.log("Owner:", bot.owner());
        console2.log(">> Add to .env:  ARBITRAGE_CONTRACT_ADDRESS=", address(bot));

        vm.stopBroadcast();
    }
}
