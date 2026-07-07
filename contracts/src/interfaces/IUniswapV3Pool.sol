// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @notice Minimal Uniswap V3 pool interface for direct pool.swap callback execution.
/// @dev NativeUniCallbackArb only needs token ordering and swap. The full
///      Uniswap V3 pool interface is intentionally not imported to keep the
///      contract dependency surface small.
interface IUniswapV3Pool {
    /// @notice First token in the pool's canonical sorted token order.
    /// @dev Used to decide which token must be repaid when amount0Delta is positive.
    function token0() external view returns (address);

    /// @notice Second token in the pool's canonical sorted token order.
    /// @dev Used to decide which token must be repaid when amount1Delta is positive.
    function token1() external view returns (address);

    /**
     * @notice Execute a Uniswap V3 pool swap and trigger the caller callback.
     * @dev The pool sends/receives tokens according to zeroForOne and
     *      amountSpecified, then calls uniswapV3SwapCallback on recipient.
     *      The recipient must pay back positive deltas before the function returns.
     *
     * @param recipient Address that receives output tokens and receives callback.
     * @param zeroForOne true swaps token0 for token1; false swaps token1 for token0.
     * @param amountSpecified Positive for exact-input, negative for exact-output.
     * @param sqrtPriceLimitX96 Price limit used as slippage protection.
     * @param data Opaque callback data forwarded to uniswapV3SwapCallback.
     * @return amount0 Signed token0 delta from pool perspective.
     * @return amount1 Signed token1 delta from pool perspective.
     */
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}
