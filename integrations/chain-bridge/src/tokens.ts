import { randomUUID } from "node:crypto";
import { NotoFactory, NotoInstance } from "@lfdecentralizedtrust/paladin-sdk";
import { TIMEOUT_MS, NOTO_DOMAIN } from "./config";
import { loadState, saveState, PvpHandleRecord, TokenRecord } from "./state";
import { clientForNode, errorMessage, identityNode, verifierFor, waitForReceipt } from "./paladin";

export interface EnsureTokenRequest {
  issuer_id: string;
  name: string;
  symbol: string;
  notary_identity: string;
}

export function tokenRecord(issuerId: string): TokenRecord {
  const token = loadState().tokens[issuerId];
  if (!token) throw new Error(`token not provisioned for issuer ${issuerId}`);
  return token;
}

function tokenByAddress(address: string): TokenRecord {
  const found = Object.values(loadState().tokens).find(
    (t) => t.address.toLowerCase() === address.toLowerCase(),
  );
  if (!found) throw new Error(`unknown Agora token address: ${address}`);
  return found;
}

export async function ensureToken(request: EnsureTokenRequest): Promise<TokenRecord> {
  const state = loadState();
  const existing = state.tokens[request.issuer_id];
  if (existing) return existing;
  if (!request.issuer_id || !request.name || !request.symbol) {
    throw new Error("issuer_id, name and symbol are required");
  }
  const notary = verifierFor(request.notary_identity);
  const client = clientForNode(identityNode(request.notary_identity));
  const factory = new NotoFactory(client, NOTO_DOMAIN);
  const receipt = await waitForReceipt(
    client,
    factory.newNoto(notary, {
      name: request.name,
      symbol: request.symbol,
      notary,
      notaryMode: "basic",
    } as any),
  );
  if (!receipt.contractAddress) throw new Error("Noto deployment returned no contract address");
  const record: TokenRecord = {
    issuer_id: request.issuer_id,
    address: receipt.contractAddress,
    name: request.name,
    symbol: request.symbol,
    notary_identity: request.notary_identity,
    deployed_tx: receipt.transactionHash,
    deployed_at: new Date().toISOString(),
    supply: "0",
  };
  state.tokens[request.issuer_id] = record;
  saveState(state);
  return record;
}

function lockIdempotency(operation: string, key: string): string {
  return `agora:${operation}:${key}`;
}

export async function mint(request: {
  issuer_id: string;
  holder_identity: string;
  amount: string;
  idempotency_key?: string;
}): Promise<any> {
  const state = loadState();
  const token = tokenRecord(request.issuer_id);
  const notaryClient = clientForNode(identityNode(token.notary_identity));
  const notary = verifierFor(token.notary_identity);
  const holder = verifierFor(request.holder_identity);
  const idem = request.idempotency_key || randomUUID();
  const idempotencyKey = lockIdempotency("mint", idem);
  if (state.applied_operations[idempotencyKey]) {
    return { idempotent_replay: true, ...state.applied_operations[idempotencyKey] };
  }
  const instance = new NotoInstance(notaryClient, token.address);
  const receipt = await waitForReceipt(
    notaryClient,
    instance.mint(notary, { to: holder, amount: request.amount, data: "0x" } as any, idempotencyKey),
  );
  const supply = (BigInt(token.supply) + BigInt(request.amount)).toString();
  state.tokens[request.issuer_id].supply = supply;
  state.applied_operations[idempotencyKey] = {
    type: "mint",
    issuer_id: request.issuer_id,
    amount_minor: request.amount,
    tx: receipt.transactionHash,
  };
  saveState(state);
  return {
    transaction_hash: receipt.transactionHash,
    transaction_id: receipt.id,
    success: true,
    supply_derived: supply,
    adapter: "paladin-noto",
  };
}

export async function transfer(request: {
  issuer_id: string;
  from_identity: string;
  to_identity: string;
  amount: string;
  idempotency_key?: string;
}): Promise<any> {
  const state = loadState();
  const token = tokenRecord(request.issuer_id);
  const fromClient = clientForNode(identityNode(request.from_identity));
  const from = verifierFor(request.from_identity);
  const [to] = fromClient.getVerifiers(request.to_identity);
  const idem = request.idempotency_key || randomUUID();
  const idempotencyKey = lockIdempotency("transfer", idem);
  if (state.applied_operations[idempotencyKey]) {
    return { idempotent_replay: true, ...state.applied_operations[idempotencyKey] };
  }
  const instance = new NotoInstance(fromClient, token.address);
  const receipt = await waitForReceipt(
    fromClient,
    instance.transfer(from, { to, amount: request.amount, data: "0x" } as any, idempotencyKey),
  );
  state.applied_operations[idempotencyKey] = {
    type: "transfer",
    issuer_id: request.issuer_id,
    amount_minor: request.amount,
    tx: receipt.transactionHash,
  };
  saveState(state);
  return {
    transaction_hash: receipt.transactionHash,
    transaction_id: receipt.id,
    success: true,
    adapter: "paladin-noto",
  };
}

export async function burn(request: {
  issuer_id: string;
  holder_identity: string;
  amount: string;
  idempotency_key?: string;
}): Promise<any> {
  const state = loadState();
  const token = tokenRecord(request.issuer_id);
  const holderClient = clientForNode(identityNode(request.holder_identity));
  const holder = verifierFor(request.holder_identity);
  const idem = request.idempotency_key || randomUUID();
  const idempotencyKey = lockIdempotency("burn", idem);
  if (state.applied_operations[idempotencyKey]) {
    return { idempotent_replay: true, ...state.applied_operations[idempotencyKey] };
  }
  const instance = new NotoInstance(holderClient, token.address);
  const receipt = await waitForReceipt(
    holderClient,
    instance.burn(holder, { amount: request.amount, data: "0x" } as any, idempotencyKey),
  );
  const supply = (BigInt(token.supply) - BigInt(request.amount)).toString();
  if (BigInt(supply) < 0n) throw new Error("tracked supply would become negative");
  state.tokens[request.issuer_id].supply = supply;
  state.applied_operations[idempotencyKey] = {
    type: "burn",
    issuer_id: request.issuer_id,
    amount_minor: request.amount,
    tx: receipt.transactionHash,
  };
  saveState(state);
  return {
    transaction_hash: receipt.transactionHash,
    transaction_id: receipt.id,
    success: true,
    supply_derived: supply,
    adapter: "paladin-noto",
  };
}

function lockedFromHandles(token: TokenRecord, identity: string): bigint {
  let total = 0n;
  for (const handle of Object.values(loadState().pvp_handles) as PvpHandleRecord[]) {
    if (!["PREPARED", "DELEGATED"].includes(handle.state)) continue;
    for (const leg of handle.legs) {
      if (leg.token_address.toLowerCase() === token.address.toLowerCase() && leg.from_identity === identity) {
        total += BigInt(leg.amount);
      }
    }
  }
  return total;
}

export async function balance(request: { issuer_id?: string; token_address?: string; identity: string }): Promise<any> {
  const token = request.issuer_id ? tokenRecord(request.issuer_id) : tokenByAddress(request.token_address || "");
  const client = clientForNode(identityNode(request.identity));
  const holder = verifierFor(request.identity);
  const instance = new NotoInstance(client, token.address);
  const result = await instance.balanceOf(holder, { account: holder.lookup });
  const locked = lockedFromHandles(token, request.identity);
  return {
    issuer_id: token.issuer_id,
    token_address: token.address,
    identity: request.identity,
    available: String(result.totalBalance),
    locked: locked.toString(),
    position: (BigInt(result.totalBalance) + locked).toString(),
    overflow: result.overflow,
    adapter: "paladin-noto",
  };
}

export function supply(issuerId: string): any {
  const token = tokenRecord(issuerId);
  return {
    issuer_id: issuerId,
    token_address: token.address,
    supply: token.supply,
    derived_from_confirmed_mint_burn_receipts: true,
    adapter: "paladin-noto",
    noto_total_supply_api: false,
  };
}

export function metadata(issuerId: string): TokenRecord {
  return tokenRecord(issuerId);
}
