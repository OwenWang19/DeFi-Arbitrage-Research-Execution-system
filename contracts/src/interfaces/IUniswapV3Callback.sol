// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @notice Minimal callback interface required by Uniswap V3 pools.
/// @dev A Uniswap V3 pool calls this function on msg.sender during pool.swap.
///      The callback implementer must repay every positive token delta before
///      returning, otherwise the pool swap reverts.
interface IUniswapV3SwapCallback {
    /**
     * @notice Called by a Uniswap V3 pool during swap execution.
     * @dev Positive deltas are amounts owed by the callback recipient to the
     *      pool. Negative deltas are amounts the pool sent to the recipient.
     *
     * @param amount0Delta Token0 amount delta. If positive, token0 must be paid to the pool.
     * @param amount1Delta Token1 amount delta. If positive, token1 must be paid to the pool.
     * @param data Opaque bytes originally passed into pool.swap.
     */
    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata data
    ) external;
}
