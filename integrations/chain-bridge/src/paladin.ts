import PaladinClient, { TransactionType } from "@lfdecentralizedtrust/paladin-sdk";
import { ethers } from "ethers";
import { NODE_URLS, BESU_RPC_URL, TIMEOUT_MS } from "./config";

const clientCache = new Map<string, any>();
let providerCache: ethers.JsonRpcProvider | undefined;

export function identityNode(identity: string): string {
  const match = /@(node\d+)$/.exec(identity);
  if (!match || !NODE_URLS[match[1]]) {
    throw new Error(`identity must end with a known @nodeN suffix: ${identity}`);
  }
  return match[1];
}

export function clientForNode(node: string): any {
  const existing = clientCache.get(node);
  if (existing) return existing;
  const endpoints = NODE_URLS[node];
  if (!endpoints) throw new Error(`unknown Paladin node: ${node}`);
  const client = new PaladinClient({ url: endpoints.http });
  clientCache.set(node, client);
  return client;
}

export function verifierFor(identity: string): any {
  const client = clientForNode(identityNode(identity));
  const [verifier] = client.getVerifiers(identity);
  if (!verifier) throw new Error(`unable to construct verifier for ${identity}`);
  return verifier;
}

export function getProvider(): ethers.JsonRpcProvider {
  if (!providerCache) providerCache = new ethers.JsonRpcProvider(BESU_RPC_URL);
  return providerCache;
}

export async function waitForReceipt(client: any, future: any, full = false): Promise<any> {
  const receipt = await future.waitForReceipt(TIMEOUT_MS, full);
  if (!receipt) throw new Error("timed out waiting for a Paladin receipt");
  if (receipt.success === false) {
    throw new Error(`Paladin transaction failed: ${receipt.failureMessage || "unknown reason"}`);
  }
  return receipt;
}

export async function deployPublic(
  identity: string,
  abi: any,
  bytecode: string,
  data: Record<string, unknown> = {},
): Promise<any> {
  const client = clientForNode(identityNode(identity));
  const [verifier] = client.getVerifiers(identity);
  const txId = await client.ptx.sendTransaction({
    type: TransactionType.PUBLIC,
    abi,
    bytecode,
    function: "",
    from: verifier.lookup,
    data,
  });
  return waitForReceipt(client, { waitForReceipt: async () => client.pollForReceipt(txId, TIMEOUT_MS) });
}

export async function callPublic(
  identity: string,
  abi: any,
  functionName: string,
  to: string,
  data: Record<string, unknown>,
): Promise<any> {
  const client = clientForNode(identityNode(identity));
  const [verifier] = client.getVerifiers(identity);
  const txId = await client.ptx.sendTransaction({
    type: TransactionType.PUBLIC,
    abi,
    function: functionName,
    to,
    from: verifier.lookup,
    data,
  });
  return waitForReceipt(client, { waitForReceipt: async () => client.pollForReceipt(txId, TIMEOUT_MS) });
}

export async function eventsFromTransaction(txHash: string, abi: any): Promise<any[]> {
  const receipt = await getProvider().getTransactionReceipt(txHash);
  if (!receipt) return [];
  const iface = new ethers.Interface(abi);
  const out: any[] = [];
  for (const log of receipt.logs) {
    try {
      const parsed = iface.parseLog({ topics: log.topics, data: log.data });
      if (parsed) out.push({ name: parsed.name, args: parsed.args, address: log.address });
    } catch {
      // Ignore logs from other contracts.
    }
  }
  return out;
}


export async function networkStatus(): Promise<any> {
  // Only nodes in this allow-list are probed. The verified local lab uses
  // node1-node3; node4 is the unverified future separate corporate topology.
  const names = (process.env.AGORA_BRIDGE_STATUS_NODES || "node1,node2,node3")
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean);
  const nodes = await Promise.all(
    names.map(async (name) => {
      const endpoints = NODE_URLS[name];
      if (!endpoints) {
        return { name, status: "unavailable", error: "unknown node in AGORA_BRIDGE_STATUS_NODES" };
      }
      const startedAt = Date.now();
      try {
        const response = await fetch(endpoints.besu, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify([
            { jsonrpc: "2.0", id: 1, method: "eth_chainId", params: [] },
            { jsonrpc: "2.0", id: 2, method: "eth_blockNumber", params: [] },
          ]),
          signal: AbortSignal.timeout(2500),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const payload: any = await response.json();
        const chainId = Array.isArray(payload) ? payload.find((item) => item.id === 1)?.result : payload.result;
        const blockHex = Array.isArray(payload) ? payload.find((item) => item.id === 2)?.result : undefined;
        if (typeof chainId !== "string" || typeof blockHex !== "string") {
          throw new Error("unexpected JSON-RPC response");
        }
        return {
          name,
          status: "ok",
          block_number: Number.parseInt(blockHex, 16),
          chain_id: Number.parseInt(chainId, 16),
          latency_ms: Date.now() - startedAt,
        };
      } catch (error) {
        return {
          name,
          status: "unavailable",
          latency_ms: Date.now() - startedAt,
          error: errorMessage(error),
        };
      }
    }),
  );
  return {
    checked_at: new Date().toISOString(),
    checked_nodes: names,
    nodes,
    note: "Logical local-lab node checks use JSON-RPC eth_chainId and eth_blockNumber; they are not consensus-health telemetry.",
  };
}

export function errorMessage(error: any): string {
  if (!error) return "unknown error";
  return String(error.shortMessage || error.message || error);
}
