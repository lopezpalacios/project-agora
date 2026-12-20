import http from "node:http";
import {
  BRIDGE_HOST,
  BRIDGE_PORT,
  BRIDGE_TOKEN,
  RUNTIME_DIR,
} from "./config";
import { loadState } from "./state";
import {
  balance,
  burn,
  ensureToken,
  metadata,
  mint,
  supply,
  transfer,
} from "./tokens";
import { abortPvp, commitPvp, preparePvp, pvpStatus } from "./pvp";
import { attestEvidence, easStatus, ensureEas, revokeEvidence, verifyEvidence } from "./eas";
import {
  approvePrivately,
  createApprovalGroup,
  listGroups,
  privateApprovalCount,
  readPrivateApproval,
} from "./pente";
import { errorMessage, networkStatus } from "./paladin";

let serial: Promise<unknown> = Promise.resolve();
function serialized<T>(fn: () => Promise<T>): Promise<T> {
  const next = serial.then(fn, fn);
  serial = next.then(
    () => undefined,
    () => undefined,
  );
  return next;
}

function json(res: http.ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body, (_key, value) => (typeof value === "bigint" ? value.toString() : value));
  res.writeHead(status, {
    "content-type": "application/json",
    "content-length": Buffer.byteLength(payload),
    "cache-control": "no-store",
  });
  res.end(payload);
}

async function bodyOf(req: http.IncomingMessage): Promise<any> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > 1_048_576) throw new Error("request body exceeds 1 MiB");
    chunks.push(chunk as Buffer);
  }
  if (chunks.length === 0) return {};
  const text = Buffer.concat(chunks).toString("utf8");
  if (!text.trim()) return {};
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("request body is not valid JSON");
  }
}

async function route(req: http.IncomingMessage, url: URL): Promise<any> {
  const method = req.method || "GET";
  if (method === "GET") {
    if (url.pathname === "/health") {
      const state = loadState();
      return {
        status: "ok",
        service: "agora-chain-bridge",
        token_count: Object.keys(state.tokens).length,
        pvp_handles: Object.keys(state.pvp_handles).length,
        pente_groups: Object.keys(state.pente_groups).length,
        eas_deployed: Boolean(state.eas),
        runtime_dir: RUNTIME_DIR,
        adapter: { paladin: "v1.0.0", noto: true, pente: true, eas: true },
      };
    }
    if (url.pathname === "/network/status") return networkStatus();
    if (url.pathname === "/eas/status") return easStatus();
    if (url.pathname === "/pente/groups") return { groups: listGroups() };
    const pvpMatch = /^\/pvp\/([^/]+)$/.exec(url.pathname);
    if (pvpMatch) return pvpStatus(decodeURIComponent(pvpMatch[1]));
    throw Object.assign(new Error(`no route: ${method} ${url.pathname}`), { statusCode: 404 });
  }
  if (method !== "POST") {
    throw Object.assign(new Error("only GET and POST are supported"), { statusCode: 405 });
  }
  const body = await bodyOf(req);
  return serialized(async () => {
    switch (url.pathname) {
      case "/tokens/ensure":
        return ensureToken(body);
      case "/tokens/mint":
        return mint(body);
      case "/tokens/transfer":
        return transfer(body);
      case "/tokens/burn":
        return burn(body);
      case "/tokens/balance":
        return balance(body);
      case "/tokens/supply":
        return supply(body.issuer_id);
      case "/tokens/metadata":
        return metadata(body.issuer_id);
      case "/pvp/prepare":
        return preparePvp(body);
      case "/pvp/commit":
        return commitPvp(body.handle_id);
      case "/pvp/abort":
        return abortPvp(body.handle_id);
      case "/eas/ensure":
        return ensureEas(body.admin_identity || "orchestrator@node3");
      case "/eas/attest":
        return attestEvidence(body);
      case "/eas/verify":
        return verifyEvidence(body.uid);
      case "/eas/revoke":
        return revokeEvidence(body);
      case "/pente/approval-groups":
        return createApprovalGroup(body);
      case "/pente/approve":
        return approvePrivately(body);
      case "/pente/read":
        return readPrivateApproval(body);
      case "/pente/approval-count":
        return privateApprovalCount(body);
      default:
        throw Object.assign(new Error(`no route: ${method} ${url.pathname}`), { statusCode: 404 });
    }
  });
}

export function createBridgeServer(): http.Server {
  return http.createServer((req, res) => {
    const url = new URL(req.url || "/", `http://${req.headers.host || "127.0.0.1"}`);
    if (BRIDGE_TOKEN && req.headers["x-agora-bridge-token"] !== BRIDGE_TOKEN) {
      json(res, 401, { error: "missing or invalid bridge token" });
      return;
    }
    route(req, url)
      .then((result) => json(res, 200, result))
      .catch((error: any) => {
        const status = Number(error?.statusCode || 400);
        console.error(`[agora-bridge] ${req.method} ${url.pathname} failed: ${errorMessage(error)}`);
        json(res, status >= 400 && status < 600 ? status : 400, {
          error: errorMessage(error),
          code: error?.code || "BRIDGE_ERROR",
        });
      });
  });
}

if (require.main === module) {
  const server = createBridgeServer();
  server.requestTimeout = 600_000;
  server.headersTimeout = 610_000;
  server.listen(BRIDGE_PORT, BRIDGE_HOST, () => {
    console.log(`[agora-bridge] listening on http://${BRIDGE_HOST}:${BRIDGE_PORT}`);
    console.log(`[agora-bridge] runtime state: ${RUNTIME_DIR}/chain-bridge-state.json`);
    console.log(`[agora-bridge] auth: ${BRIDGE_TOKEN ? "shared token required" : "localhost-only token disabled"}`);
  });
  const stop = () => server.close(() => process.exit(0));
  process.on("SIGINT", stop);
  process.on("SIGTERM", stop);
}
