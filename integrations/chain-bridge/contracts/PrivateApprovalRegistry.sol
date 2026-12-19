// SPDX-License-Identifier: Apache-2.0
pragma solidity ^0.8.20;

/// @notice Privacy-preserving approval registry for Project Agora's Pente experiment.
/// @dev Deployed *inside* a Pente privacy group. State is only visible to group members.
contract PrivateApprovalRegistry {
    struct Approval {
        bool approved;
        bytes32 policyHash;
        uint64 timestamp;
    }

    mapping(bytes32 => mapping(address => Approval)) private _approvals;
    mapping(bytes32 => uint256) private _approvalCount;

    event ApprovalRecorded(bytes32 indexed paymentId, address indexed approver, bytes32 policyHash, uint64 timestamp);

    error AlreadyApproved();
    error UnknownPayment();

    function approve(bytes32 paymentId, bytes32 policyHash) external {
        if (paymentId == bytes32(0)) revert UnknownPayment();
        Approval storage existing = _approvals[paymentId][msg.sender];
        if (existing.approved) revert AlreadyApproved();
        existing.approved = true;
        existing.policyHash = policyHash;
        existing.timestamp = uint64(block.timestamp);
        _approvalCount[paymentId] += 1;
        emit ApprovalRecorded(paymentId, msg.sender, policyHash, uint64(block.timestamp));
    }

    function isApproved(bytes32 paymentId, address approver) external view returns (bool) {
        return _approvals[paymentId][approver].approved;
    }

    function approvalCount(bytes32 paymentId) external view returns (uint256) {
        return _approvalCount[paymentId];
    }
}
