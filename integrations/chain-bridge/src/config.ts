import path from "node:path";

/** Repository root, resolved from the compiled `dist/` directory. */
export const REPO_ROOT = path.resolve(__dirname, "..", "..", "..");
export const RUNTIME_DIR = process.env.AGORA_BRIDGE_RUNTIME || path.join(REPO_ROOT, "network", ".runtime");
export const STATE_PATH = path.join(RUNTIME_DIR, "chain-bridge-state.json");
export const SCHEMAS_PATH = path.join(REPO_ROOT, "schemas", "eas_schemas.json");
export const TIMEOUT_MS = Number(process.env.AGORA_BRIDGE_TIMEOUT_MS || 180000);
export const BRIDGE_HOST = process.env.AGORA_BRIDGE_HOST || "127.0.0.1";
export const BRIDGE_PORT = Number(process.env.AGORA_BRIDGE_PORT || 31900);
export const BRIDGE_TOKEN = process.env.AGORA_BRIDGE_TOKEN || "";
export const ADMIN_IDENTITY = process.env.AGORA_BRIDGE_ADMIN_IDENTITY || "orchestrator@node4";
export const NOTO_DOMAIN = process.env.AGORA_NOTO_DOMAIN || "noto";
export const PENTE_DOMAIN = process.env.AGORA_PENTE_DOMAIN || "pente";

export interface NodeEndpoints {
  http: string;
  ws: string;
  besu: string;
}

/** Localhost-only lab endpoints. These are fixed by network/besu/kind-config.yaml. */
export const NODES: Record<string, NodeEndpoints> = {
  node1: { http: "http://127.0.0.1:31548", ws: "ws://127.0.0.1:31549", besu: "http://127.0.0.1:31545" },
  node2: { http: "http://127.0.0.1:31648", ws: "ws://127.0.0.1:31649", besu: "http://127.0.0.1:31645" },
  node3: { http: "http://127.0.0.1:31748", ws: "ws://127.0.0.1:31749", besu: "http://127.0.0.1:31745" },
  node4: { http: "http://127.0.0.1:31848", ws: "ws://127.0.0.1:31849", besu: "http://127.0.0.1:31845" },
};
export const BESU_RPC_URL = process.env.AGORA_BESU_RPC_URL || NODES.node1.besu;
