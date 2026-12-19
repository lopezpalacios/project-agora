import fs from "node:fs";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { PenteFactory } from "@lfdecentralizedtrust/paladin-sdk";
import { PENTE_DOMAIN, REPO_ROOT, TIMEOUT_MS } from "./config";
import { loadState, saveState, PenteGroupRecord } from "./state";
import { clientForNode, identityNode, verifierFor } from "./paladin";

const artifact = JSON.parse(
  fs.readFileSync(path.join(REPO_ROOT, "integrations/chain-bridge/artifacts/PrivateApprovalRegistry.json"), "utf8"),
);
const groupCache = new Map<string, any>();

function methodAbi(name: string): any {
  const method = artifact.abi.find((entry: any) => entry.type === "function" && entry.name === name);
  if (!method) throw new Error(`missing ABI method ${name}`);
  return method;
}

function groupFor(record: PenteGroupRecord): any {
  const cached = groupCache.get(record.id);
  if (cached) return cached;
  const firstMemberClient = clientForNode(identityNode(record.members[0]));
  throw new Error(
    `privacy group ${record.name} is not loaded in this bridge process; ` +
      `recreate it or restart with a persisted group cache (PoC limitation). ` +
      `member clients: ${firstMemberClient ? "available" : "unavailable"}`,
  );
}

export async function createApprovalGroup(request: {
  name: string;
  members: string[];
  admin_identity?: string;
}): Promise<any> {
  if (!request.name || !Array.isArray(request.members) || request.members.length < 2) {
    throw new Error("a group name and at least two members are required");
  }
  const state = loadState();
  const existing = Object.values(state.pente_groups).find((g) => g.name === request.name);
  if (existing) return existing;
  const memberVerifiers = request.members.map((identity) => verifierFor(identity));
  const client = clientForNode(identityNode(request.members[0]));
  const factory = new PenteFactory(client, PENTE_DOMAIN);
  const group = await factory
    .newPrivacyGroup({
      members: memberVerifiers,
      evmVersion: "shanghai",
      externalCallsEnabled: true,
    } as any)
    .waitForDeploy(TIMEOUT_MS);
  if (!group) throw new Error("Pente privacy group deployment failed");
  const contractAddress = await group
    .deploy({
      abi: artifact.abi,
      bytecode: artifact.bytecode,
      from: verifierFor(request.members[0]).lookup,
    })
    .waitForDeploy(TIMEOUT_MS);
  if (!contractAddress) throw new Error("privacy approval contract deployment failed");
  const id = randomUUID();
  const record: PenteGroupRecord = {
    id,
    salt: group.salt,
    privacy_group_address: group.address,
    approval_contract: contractAddress,
    members: request.members,
    name: request.name,
    created_at: new Date().toISOString(),
  };
  state.pente_groups[id] = record;
  saveState(state);
  groupCache.set(id, group);
  return record;
}

function findGroup(groupId: string): PenteGroupRecord {
  const record = loadState().pente_groups[groupId];
  if (!record) throw new Error(`unknown Pente approval group: ${groupId}`);
  return record;
}

export async function approvePrivately(request: {
  group_id: string;
  payment_id: string;
  policy_hash: string;
  approver_identity: string;
}): Promise<any> {
  const record = findGroup(request.group_id);
  if (!record.members.includes(request.approver_identity)) {
    throw new Error("approver is not a member of the privacy group");
  }
  const group = groupFor(record);
  const client = clientForNode(identityNode(request.approver_identity));
  const approver = verifierFor(request.approver_identity);
  const receipt = await group
    .using(client)
    .sendTransaction({
      from: approver.lookup,
      to: record.approval_contract,
      methodAbi: methodAbi("approve"),
      data: { paymentId: request.payment_id, policyHash: request.policy_hash },
    })
    .waitForReceipt(TIMEOUT_MS, true);
  if (receipt?.success === false) throw new Error("private approval transaction failed");
  return {
    group_id: record.id,
    privacy_group_address: record.privacy_group_address,
    transaction_hash: receipt?.transactionHash,
    transaction_id: receipt?.id,
    approver_identity: request.approver_identity,
    success: true,
  };
}

export async function readPrivateApproval(request: {
  group_id: string;
  payment_id: string;
  approver_identity: string;
  reader_identity: string;
}): Promise<any> {
  const record = findGroup(request.group_id);
  const group = groupFor(record);
  const client = clientForNode(identityNode(request.reader_identity));
  const reader = verifierFor(request.reader_identity);
  const approver = verifierFor(request.approver_identity);
  const approverAddress = await approver.address();
  const result = await group.using(client).call({
    from: reader.lookup,
    to: record.approval_contract,
    methodAbi: methodAbi("isApproved"),
    data: { paymentId: request.payment_id, approver: approverAddress },
  });
  return {
    group_id: record.id,
    approved: Boolean(result["0"] ?? result[0] ?? result),
    reader_identity: request.reader_identity,
    raw: result,
  };
}

export async function privateApprovalCount(request: {
  group_id: string;
  payment_id: string;
  reader_identity: string;
}): Promise<any> {
  const record = findGroup(request.group_id);
  const group = groupFor(record);
  const client = clientForNode(identityNode(request.reader_identity));
  const reader = verifierFor(request.reader_identity);
  const result = await group.using(client).call({
    from: reader.lookup,
    to: record.approval_contract,
    methodAbi: methodAbi("approvalCount"),
    data: { paymentId: request.payment_id },
  });
  const value = result["0"] ?? result[0] ?? result;
  return { group_id: record.id, approval_count: String(value) };
}

export function listGroups(): PenteGroupRecord[] {
  return Object.values(loadState().pente_groups);
}
