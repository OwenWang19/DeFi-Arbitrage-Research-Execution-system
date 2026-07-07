// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Script, console2} from "forge-std/Script.sol";
import {QuoteProof} from "../src/QuoteProof.sol";

/**
 * @notice Deploys QuoteProof to Ethereum mainnet or a fork.
 *
 * Usage:
 *   forge script contracts/script/DeployQuoteProof.s.sol \
 *     --rpc-url $ETH_RPC_HTTP \
 *     --private-key $PRIVATE_KEY \
 *     --broadcast
 *
 * After deployment, copy the printed address into .env as QUOTE_PROOF_CONTRACT_ADDRESS.
 */
contract DeployQuoteProof is Script {
    address constant QUOTER_V2 = 0x61fFE014bA17989E743c5F6cB21bF9697530B21e;
    address constant WETH = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
    address constant USDT = 0xdAC17F958D2ee523a2206206994597C13D831ec7;

    function run() external {
        vm.startBroadcast();

        QuoteProof proof = new QuoteProof(QUOTER_V2, WETH, USDT);

        console2.log("QuoteProof deployed at:", address(proof));
        console2.log("Owner:", proof.owner());
        console2.log(">> Add to .env:  QUOTE_PROOF_CONTRACT_ADDRESS=", address(proof));

        vm.stopBroadcast();
    }
}
