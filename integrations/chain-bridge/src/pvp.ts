import fs from "node:fs";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { NotoInstance } from "@lfdecentralizedtrust/paladin-sdk";
import { REPO_ROOT, TIMEOUT_MS } from "./config";
import { loadState, saveState, PvpHandleRecord, PvpLegRecord } from "./state";
import {
  callPublic,
  clientForNode,
  deployPublic,
  eventsFromTransaction,
  identityNode,
  verifierFor,
  waitForReceipt,
} from "./paladin";

const atomArtifact = JSON.parse(
  fs.readFileSync(path.join(REPO_ROOT, "integrations/chain-bridge/artifacts/Atom.json"), "utf8"),
);
const atomFactoryArtifact = JSON.parse(
  fs.readFileSync(path.join(REPO_ROOT, "integrations/chain-bridge/artifacts/AtomFactory.json"), "utf8"),
);

function jsonSafe(value: any): any {
  return JSON.parse(
    JSON.stringify(value, (_key, v) => (typeof v === "bigint" ? v.toString() : v)),
  );
}

export async function ensureAtomFactory(adminIdentity: string): Promise<string> {
  const state = loadState();
  if (state.atom_factory) return state.atom_factory;
  const receipt = await deployPublic(
    adminIdentity,
    atomFactoryArtifact.abi,
    atomFactoryArtifact.bytecode,
    {},
  );
  if (!receipt.contractAddress) throw new Error("AtomFactory deployment returned no address");
  state.atom_factory = receipt.contractAddress;
  saveState(state);
  return receipt.contractAddress;
}

export async function preparePvp(request: {
  transaction_id: string;
  legs: Array<{
    token_address: string;
    issuer_id?: string;
    from_identity: string;
    to_identity: string;
    amount: string;
  }>;
  admin_identity?: string;
}): Promise<any> {
  if (!request.transaction_id || !Array.isArray(request.legs) || request.legs.length < 2) {
    throw new Error("atomic PvP requires a transaction_id and at least two legs");
  }
  const state = loadState();
  const existing = Object.values(state.pvp_handles).find(
    (handle) => handle.transaction_id === request.transaction_id,
  );
  if (existing) return summary(existing);
  const adminIdentity = request.admin_identity || "orchestrator@node3";
  const legs: PvpLegRecord[] = [];
  for (let i = 0; i < request.legs.length; i++) {
    const input = request.legs[i];
    if (!input.token_address || !input.from_identity || !input.to_identity || !input.amount) {
      throw new Error("each PvP leg requires token_address, from_identity, to_identity and amount");
    }
    if (BigInt(input.amount) <= 0n) throw new Error("each PvP leg amount must be positive");
    const fromClient = clientForNode(identityNode(input.from_identity));
    const from = verifierFor(input.from_identity);
    const [to] = fromClient.getVerifiers(input.to_identity);
    const instance = new NotoInstance(fromClient, input.token_address);
    const lockReceipt = await waitForReceipt(
      fromClient,
      instance.lock(from, { amount: input.amount, data: "0x" } as any, `agora:pvp:${request.transaction_id}:leg:${i}:lock`),
      true,
    );
    const lockInfo = lockReceipt.domainReceipt?.lockInfo;
    if (!lockInfo?.lockId) throw new Error(`leg ${i} lock receipt has no lock id`);
    const prepareReceipt = await waitForReceipt(
      fromClient,
      instance.prepareUnlock(
        from,
        {
          lockId: lockInfo.lockId,
          from,
          recipients: [{ to, amount: input.amount }],
          unlockData: "0x",
          data: "0x",
        } as any,
        `agora:pvp:${request.transaction_id}:leg:${i}:prepare`,
      ),
      true,
    );
    const preparedInfo = prepareReceipt.domainReceipt?.lockInfo;
    if (!preparedInfo?.unlockCall) throw new Error(`leg ${i} prepare receipt has no unlockCall`);
    legs.push({
      index: i,
      token_address: input.token_address,
      issuer_id: input.issuer_id,
      from_identity: input.from_identity,
      to_identity: input.to_identity,
      amount: input.amount,
      lock_id: lockInfo.lockId,
      lock_tx: lockReceipt.transactionHash,
      prepare_tx: prepareReceipt.transactionHash,
      lock_info: jsonSafe({ lock: lockInfo, prepared: preparedInfo }),
    });
  }
  const atomFactory = await ensureAtomFactory(adminIdentity);
  const createReceipt = await callPublic(adminIdentity, atomFactoryArtifact.abi, "create", atomFactory, {
    operations: legs.map((leg) => ({
      contractAddress: leg.token_address,
      callData: leg.lock_info.prepared.unlockCall,
    })),
  });
  if (!createReceipt.success) throw new Error("Atom creation failed");
  const events = await eventsFromTransaction(createReceipt.transactionHash, atomFactoryArtifact.abi);
  const deployed = events.find((event) => event.name === "AtomDeployed");
  if (!deployed) throw new Error("Atom creation receipt has no AtomDeployed event");
  const handle: PvpHandleRecord = {
    id: randomUUID(),
    transaction_id: request.transaction_id,
    state: "PREPARED",
    atom_address: deployed.args.addr,
    atom_factory: atomFactory,
    admin_identity: adminIdentity,
    legs,
    create_tx: createReceipt.transactionHash,
    delegate_txs: [],
    created_at: new Date().toISOString(),
  };
  state.pvp_handles[handle.id] = handle;
  saveState(state);
  return summary(handle);
}

function summary(handle: PvpHandleRecord): any {
  return {
    handle_id: handle.id,
    transaction_id: handle.transaction_id,
    state: handle.state,
    atom_address: handle.atom_address,
    legs: handle.legs.map((leg) => ({
      token_address: leg.token_address,
      from_identity: leg.from_identity,
      to_identity: leg.to_identity,
      amount: leg.amount,
      lock_id: leg.lock_id,
    })),
    create_tx: handle.create_tx,
    commit_tx: handle.commit_tx,
    adapter: "paladin-noto",
  };
}

function getHandle(handleId: string): PvpHandleRecord {
  const handle = loadState().pvp_handles[handleId];
  if (!handle) throw new Error(`unknown PvP handle: ${handleId}`);
  return handle;
}

export async function commitPvp(handleId: string): Promise<any> {
  const state = loadState();
  const handle = state.pvp_handles[handleId];
  if (!handle) throw new Error(`unknown PvP handle: ${handleId}`);
  if (handle.state === "COMMITTED") return summary(handle);
  if (handle.state === "ABORTED") throw new Error("cannot commit an aborted PvP handle");
  for (const leg of handle.legs) {
    if (leg.delegated) continue;
    const client = clientForNode(identityNode(leg.from_identity));
    const from = verifierFor(leg.from_identity);
    const instance = new NotoInstance(client, leg.token_address);
    const receipt = await waitForReceipt(
      client,
      instance.delegateLock(
        from,
        { lockId: leg.lock_id, delegate: handle.atom_address, data: "0x" } as any,
        `agora:pvp:${handle.transaction_id}:leg:${leg.index}:delegate`,
      ),
    );
    leg.delegated = true;
    leg.delegate_tx = receipt.transactionHash;
    handle.delegate_txs.push(receipt.transactionHash);
    handle.state = "DELEGATED";
    saveState(state);
  }
  const receipt = await callPublic(handle.admin_identity, atomArtifact.abi, "execute", handle.atom_address, {});
  if (!receipt.success) throw new Error("Atom execution failed");
  handle.state = "COMMITTED";
  handle.commit_tx = receipt.transactionHash;
  handle.committed_at = new Date().toISOString();
  saveState(state);
  return summary(handle);
}

export async function abortPvp(handleId: string): Promise<any> {
  const state = loadState();
  const handle = state.pvp_handles[handleId];
  if (!handle) throw new Error(`unknown PvP handle: ${handleId}`);
  if (handle.state === "COMMITTED") throw new Error("cannot abort a committed PvP handle");
  if (handle.state === "DELEGATED" || handle.delegate_txs.length > 0) {
    throw new Error(
      "locks have been delegated to the Atom; automatic abort is not safe. " +
        "Operational recovery requires either executing the Atom or a coordinator-supported cancel path.",
    );
  }
  if (handle.state === "ABORTED") return summary(handle);
  for (const leg of handle.legs) {
    const info = leg.lock_info?.prepared || leg.lock_info?.lock;
    const cancel = info?.cancelParams;
    if (!cancel) throw new Error("lock did not provide a cancel path");
    const client = clientForNode(identityNode(leg.from_identity));
    const owner = verifierFor(leg.from_identity);
    const instance = new NotoInstance(client, leg.token_address);
    await waitForReceipt(
      client,
      instance.cancelLock(owner, cancel as any, `agora:pvp:${handle.transaction_id}:leg:${leg.index}:cancel`),
    );
  }
  handle.state = "ABORTED";
  saveState(state);
  return summary(handle);
}

export function pvpStatus(handleId: string): any {
  return summary(getHandle(handleId));
}
