import fs from "node:fs";
import path from "node:path";
import { RUNTIME_DIR, STATE_PATH } from "./config";

export interface TokenRecord {
  issuer_id: string;
  address: string;
  name: string;
  symbol: string;
  notary_identity: string;
  deployed_tx: string;
  deployed_at: string;
  /** Derived from confirmed mint and burn receipts; Noto v1 has no totalSupply. */
  supply: string;
}

export interface PvpLegRecord {
  index: number;
  token_address: string;
  issuer_id?: string;
  from_identity: string;
  to_identity: string;
  amount: string;
  lock_id: string;
  lock_tx: string;
  prepare_tx: string;
  lock_info: any;
  delegated?: boolean;
  delegate_tx?: string;
}

export interface PvpHandleRecord {
  id: string;
  transaction_id: string;
  state: "PREPARED" | "DELEGATED" | "COMMITTED" | "ABORTED";
  atom_address: string;
  atom_factory: string;
  admin_identity: string;
  legs: PvpLegRecord[];
  create_tx: string;
  delegate_txs: string[];
  commit_tx?: string;
  created_at: string;
  committed_at?: string;
}

export interface EasRecord {
  schema_registry: string;
  eas: string;
  chain_id: string;
  deployed_tx: string;
  schema_uids: Record<string, string>;
}

export interface PenteGroupRecord {
  id: string;
  salt: string;
  privacy_group_address: string;
  approval_contract: string;
  members: string[];
  name: string;
  created_at: string;
}

export interface BridgeState {
  version: number;
  tokens: Record<string, TokenRecord>;
  atom_factory?: string;
  pvp_handles: Record<string, PvpHandleRecord>;
  applied_operations: Record<string, { type: string; issuer_id?: string; amount_minor?: string; tx?: string }>;
  eas?: EasRecord;
  pente_groups: Record<string, PenteGroupRecord>;
}

function emptyState(): BridgeState {
  return {
    version: 1,
    tokens: {},
    pvp_handles: {},
    applied_operations: {},
    pente_groups: {},
  };
}

let cached: BridgeState | undefined;

export function loadState(): BridgeState {
  if (cached) return cached;
  if (!fs.existsSync(STATE_PATH)) {
    cached = emptyState();
    return cached;
  }
  const parsed = JSON.parse(fs.readFileSync(STATE_PATH, "utf8")) as BridgeState;
  cached = { ...emptyState(), ...parsed };
  cached.tokens ||= {};
  cached.pvp_handles ||= {};
  cached.applied_operations ||= {};
  cached.pente_groups ||= {};
  return cached;
}

export function saveState(state: BridgeState = loadState()): void {
  fs.mkdirSync(RUNTIME_DIR, { recursive: true });
  const tmp = `${STATE_PATH}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(state, null, 2) + "\n", { mode: 0o600 });
  fs.renameSync(tmp, STATE_PATH);
  cached = state;
}
