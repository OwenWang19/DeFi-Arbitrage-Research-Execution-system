// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @notice Minimal Aave V3 Pool interface — only flashLoanSimple is needed.
interface IPool {
    /**
     * @param receiverAddress  Contract that implements IFlashLoanSimpleReceiver.
     * @param asset            Token to borrow.
     * @param amount           Raw token amount.
     * @param params           Arbitrary bytes forwarded to executeOperation.
     * @param referralCode     Pass 0.
     */
    function flashLoanSimple(
        address receiverAddress,
        address asset,
        uint256 amount,
        bytes   calldata params,
        uint16  referralCode
    ) external;
}

/// @notice Callback interface implemented by ArbitrageBot.
interface IFlashLoanSimpleReceiver {
    /**
     * Called by Aave Pool during flashLoanSimple.
     * Must approve Pool to pull (amount + premium) before returning true.
     *
     * @param asset      Borrowed token address.
     * @param amount     Borrowed amount (raw).
     * @param premium    Flash-loan fee (raw).  Aave V3 = 0.05% = 5 bps.
     * @param initiator  Must equal address(this) — guards against 3rd-party misuse.
     * @param params     Bytes passed through from flashLoanSimple.
     * @return           Must return true or Aave reverts.
     */
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes   calldata params
    ) external returns (bool);
}
