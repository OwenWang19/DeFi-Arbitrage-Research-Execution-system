// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {IQuoterV2} from "./interfaces/IQuoterV2.sol";

/**
 * @title QuoteProof
 * @notice Compares a Native firm quote with Uniswap V3 QuoterV2 results.
 *
 * This contract is intentionally separate from ArbitrageBot. It proves and
 * emits a quote-comparison result, but does not execute swaps or flash loans.
 */
contract QuoteProof {
    address public immutable owner;
    IQuoterV2 public immutable quoter;
    address public immutable WETH;
    address public immutable USDT;

    uint24 private constant FEE_0 = 100;
    uint24 private constant FEE_1 = 500;
    uint24 private constant FEE_2 = 3000;

    struct NativeQuote {
        address tokenIn;
        address tokenOut;
        uint256 amountIn;
        uint256 amountOut;
        uint256 deadline;
        bytes32 quoteIdHash;
        bytes32 calldataHash;
    }

    struct Comparison {
        uint8 direction;
        uint256 nativeAmountIn;
        uint256 nativeAmountOut;
        uint256 uniAmountIn;
        uint256 uniAmountOut;
        int256 grossProfitUsdt;
        bytes32 resultHash;
    }

    event QuoteCompared(
        uint8 indexed direction,
        address indexed nativeTokenIn,
        address indexed nativeTokenOut,
        uint256 nativeAmountIn,
        uint256 nativeAmountOut,
        uint256 uniAmountIn,
        uint256 uniAmountOut,
        int256 grossProfitUsdt,
        bytes32 quoteIdHash,
        bytes32 calldataHash,
        bytes32 resultHash
    );

    error Unauthorized();
    error InvalidDirection();
    error InvalidNativeQuote();
    error ExpiredQuote();

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    constructor(address _quoter, address _weth, address _usdt) {
        owner = msg.sender;
        quoter = IQuoterV2(_quoter);
        WETH = _weth;
        USDT = _usdt;
    }

    /**
     * @notice Prove Native-vs-Uniswap quote comparison and emit result.
     * @param direction 0 = buy_native_sell_uni, 1 = buy_uni_sell_native.
     * @param nativeQuote Native firm quote fields supplied by off-chain code.
     * @param poolAmounts Per-pool WETH raw amounts [fee100, fee500, fee3000].
     */
    function proveQuote(
        uint8 direction,
        NativeQuote calldata nativeQuote,
        uint256[3] calldata poolAmounts
    ) external onlyOwner returns (Comparison memory result) {
        if (nativeQuote.deadline != 0 && block.timestamp > nativeQuote.deadline) {
            revert ExpiredQuote();
        }

        if (direction == 0) {
            _validateDirection0(nativeQuote);
            (uint256 uniWethIn, uint256 uniUsdtOut) = _quoteSellWeth(poolAmounts);
            result = _buildResult(direction, nativeQuote, uniWethIn, uniUsdtOut);
        } else if (direction == 1) {
            _validateDirection1(nativeQuote);
            (uint256 uniUsdtIn, uint256 uniWethOut) = _quoteBuyWeth(poolAmounts);
            result = _buildResult(direction, nativeQuote, uniUsdtIn, uniWethOut);
        } else {
            revert InvalidDirection();
        }

        emit QuoteCompared(
            direction,
            nativeQuote.tokenIn,
            nativeQuote.tokenOut,
            nativeQuote.amountIn,
            nativeQuote.amountOut,
            result.uniAmountIn,
            result.uniAmountOut,
            result.grossProfitUsdt,
            nativeQuote.quoteIdHash,
            nativeQuote.calldataHash,
            result.resultHash
        );
    }

    function _validateDirection0(NativeQuote calldata nativeQuote) internal view {
        if (
            nativeQuote.tokenIn != USDT ||
            nativeQuote.tokenOut != WETH ||
            nativeQuote.amountIn == 0 ||
            nativeQuote.amountOut == 0
        ) {
            revert InvalidNativeQuote();
        }
    }

    function _validateDirection1(NativeQuote calldata nativeQuote) internal view {
        if (
            nativeQuote.tokenIn != WETH ||
            nativeQuote.tokenOut != USDT ||
            nativeQuote.amountIn == 0 ||
            nativeQuote.amountOut == 0
        ) {
            revert InvalidNativeQuote();
        }
    }

    function _quoteSellWeth(uint256[3] calldata poolAmounts)
        internal
        returns (uint256 totalWethIn, uint256 totalUsdtOut)
    {
        uint24[3] memory fees = [FEE_0, FEE_1, FEE_2];
        for (uint256 i; i < 3; ++i) {
            uint256 amountIn = poolAmounts[i];
            if (amountIn == 0) continue;
            (uint256 amountOut,,,) = quoter.quoteExactInputSingle(
                IQuoterV2.QuoteExactInputSingleParams({
                    tokenIn: WETH,
                    tokenOut: USDT,
                    amountIn: amountIn,
                    fee: fees[i],
                    sqrtPriceLimitX96: 0
                })
            );
            totalWethIn += amountIn;
            totalUsdtOut += amountOut;
        }
    }

    function _quoteBuyWeth(uint256[3] calldata poolAmounts)
        internal
        returns (uint256 totalUsdtIn, uint256 totalWethOut)
    {
        uint24[3] memory fees = [FEE_0, FEE_1, FEE_2];
        for (uint256 i; i < 3; ++i) {
            uint256 amountOut = poolAmounts[i];
            if (amountOut == 0) continue;
            (uint256 amountIn,,,) = quoter.quoteExactOutputSingle(
                IQuoterV2.QuoteExactOutputSingleParams({
                    tokenIn: USDT,
                    tokenOut: WETH,
                    amount: amountOut,
                    fee: fees[i],
                    sqrtPriceLimitX96: 0
                })
            );
            totalUsdtIn += amountIn;
            totalWethOut += amountOut;
        }
    }

    function _buildResult(
        uint8 direction,
        NativeQuote calldata nativeQuote,
        uint256 uniAmountIn,
        uint256 uniAmountOut
    ) internal view returns (Comparison memory result) {
        int256 grossProfitUsdt;
        if (direction == 0) {
            grossProfitUsdt = int256(uniAmountOut) - int256(nativeQuote.amountIn);
        } else {
            grossProfitUsdt = int256(nativeQuote.amountOut) - int256(uniAmountIn);
        }

        bytes32 resultHash = keccak256(
            abi.encode(
                block.chainid,
                direction,
                nativeQuote.tokenIn,
                nativeQuote.tokenOut,
                nativeQuote.amountIn,
                nativeQuote.amountOut,
                uniAmountIn,
                uniAmountOut,
                grossProfitUsdt,
                nativeQuote.quoteIdHash,
                nativeQuote.calldataHash
            )
        );

        return Comparison({
            direction: direction,
            nativeAmountIn: nativeQuote.amountIn,
            nativeAmountOut: nativeQuote.amountOut,
            uniAmountIn: uniAmountIn,
            uniAmountOut: uniAmountOut,
            grossProfitUsdt: grossProfitUsdt,
            resultHash: resultHash
        });
    }
}
