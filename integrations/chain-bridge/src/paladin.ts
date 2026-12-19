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

export function errorMessage(error: any): string {
  if (!error) return "unknown error";
  return String(error.shortMessage || error.message || error);
}
