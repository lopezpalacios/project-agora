import fs from "node:fs";
import { ethers } from "ethers";
import EASArtifact from "../artifacts/EAS.json";
import SchemaRegistryArtifact from "../artifacts/SchemaRegistry.json";
import { SCHEMAS_PATH } from "./config";
import { loadState, saveState, EasRecord } from "./state";
import {
  callPublic,
  deployPublic,
  eventsFromTransaction,
  getProvider,
  verifierFor,
} from "./paladin";

interface SchemaDefinition {
  name: string;
  schema: string;
  description: string;
  version: string;
  extra_field: string;
}

interface SchemaDocument {
  version: string;
  fields: string;
  schemas: SchemaDefinition[];
}

const schemaDocument = JSON.parse(fs.readFileSync(SCHEMAS_PATH, "utf8")) as SchemaDocument;
const knownSchemas = new Map(schemaDocument.schemas.map((s) => [s.name, s]));

function schemaTypes(schema: string): string[] {
  return schema.split(",").map((field) => field.trim().split(/\s+/)[0]);
}

function schemaFieldNames(schema: string): string[] {
  return schema.split(",").map((field) => field.trim().split(/\s+/)[1]);
}

function schemaUid(schema: string): string {
  return ethers.solidityPackedKeccak256(
    ["string", "address", "bool"],
    [schema, ethers.ZeroAddress, true],
  );
}

function registryContract(address: string): ethers.Contract {
  return new ethers.Contract(address, SchemaRegistryArtifact.abi, getProvider());
}

function easContract(address: string): ethers.Contract {
  return new ethers.Contract(address, EASArtifact.abi, getProvider());
}

export async function ensureEas(adminIdentity: string): Promise<EasRecord & { schemas: string[] }> {
  const state = loadState();
  let record = state.eas;
  if (!record) {
    const registryReceipt = await deployPublic(
      adminIdentity,
      SchemaRegistryArtifact.abi,
      SchemaRegistryArtifact.bytecode,
      {},
    );
    if (!registryReceipt.contractAddress) throw new Error("SchemaRegistry deployment returned no address");
    const easReceipt = await deployPublic(
      adminIdentity,
      EASArtifact.abi,
      EASArtifact.bytecode,
      { registry: registryReceipt.contractAddress },
    );
    if (!easReceipt.contractAddress) throw new Error("EAS deployment returned no address");
    const network = await getProvider().getNetwork();
    record = {
      schema_registry: registryReceipt.contractAddress,
      eas: easReceipt.contractAddress,
      chain_id: network.chainId.toString(),
      deployed_tx: easReceipt.transactionHash,
      schema_uids: {},
    };
    state.eas = record;
    saveState(state);
  }
  const registry = registryContract(record.schema_registry);
  for (const schema of schemaDocument.schemas) {
    const uid = schemaUid(schema.schema);
    const onchain = await registry.getSchema(uid);
    if (onchain.uid && onchain.uid !== ethers.ZeroHash) {
      record.schema_uids[schema.name] = uid;
      continue;
    }
    await callPublic(adminIdentity, SchemaRegistryArtifact.abi, "register", record.schema_registry, {
      schema: schema.schema,
      resolver: ethers.ZeroAddress,
      revocable: true,
    });
    record.schema_uids[schema.name] = uid;
    saveState(state);
  }
  state.eas = record;
  saveState(state);
  return { ...record, schemas: Object.keys(record.schema_uids) };
}

function validateFields(schema: SchemaDefinition, values: Record<string, unknown>): void {
  const expected = schemaFieldNames(schema.schema);
  const actual = Object.keys(values);
  for (const name of expected) {
    if (!(name in values)) throw new Error(`evidence field missing: ${name}`);
  }
  for (const name of actual) {
    if (!expected.includes(name)) throw new Error(`evidence field not in schema: ${name}`);
  }
  for (const [name, value] of Object.entries(values)) {
    const field = schema.schema.split(",").map((f) => f.trim().split(/\s+/)).find((f) => f[1] === name);
    if (!field) continue;
    if (field[0] === "bytes32") {
      if (typeof value !== "string" || !ethers.isHexString(value, 32)) {
        throw new Error(`evidence field ${name} must be a 32-byte hex value`);
      }
    } else if (field[0] === "uint64") {
      if (!Number.isSafeInteger(Number(value)) || Number(value) < 0) {
        throw new Error(`evidence field ${name} must be a non-negative safe integer`);
      }
    } else if (field[0] === "string") {
      if (typeof value !== "string" || value.includes("<") || value.includes(">")) {
        throw new Error(`evidence field ${name} must be a safe string without markup`);
      }
    }
  }
}

export async function attestEvidence(request: {
  schema_name: string;
  fields: Record<string, unknown>;
  attester_identity: string;
  admin_identity?: string;
}): Promise<any> {
  const schema = knownSchemas.get(request.schema_name);
  if (!schema) throw new Error(`unknown EAS schema: ${request.schema_name}`);
  const admin = request.admin_identity || "orchestrator@node3";
  const infrastructure = await ensureEas(admin);
  const uid = infrastructure.schema_uids[schema.name];
  if (!uid) throw new Error(`schema not registered: ${schema.name}`);
  validateFields(schema, request.fields);
  const values = schemaFieldNames(schema.schema).map((name) => request.fields[name]);
  const encoded = ethers.AbiCoder.defaultAbiCoder().encode(schemaTypes(schema.schema), values as any[]);
  const previous = String(request.fields.previousAttestation || ethers.ZeroHash);
  if (previous !== ethers.ZeroHash) {
    const previousAttestation = await easContract(infrastructure.eas).getAttestation(previous);
    if (!previousAttestation.uid || previousAttestation.uid === ethers.ZeroHash) {
      throw new Error("previousAttestation UID does not exist");
    }
  }
  const expiration = Number(request.fields.expiry);
  const receipt = await callPublic(request.attester_identity, EASArtifact.abi, "attest", infrastructure.eas, {
    request: {
      schema: uid,
      data: {
        recipient: ethers.ZeroAddress,
        expirationTime: expiration,
        revocable: true,
        refUID: previous,
        data: encoded,
        value: 0,
      },
    },
  });
  if (!receipt.success) throw new Error("EAS attestation transaction failed");
  const events = await eventsFromTransaction(receipt.transactionHash, EASArtifact.abi);
  const attested = events.find((event) => event.name === "Attested");
  if (!attested) throw new Error("EAS Attested event not found");
  return {
    uid: attested.args.uid,
    schema_uid: uid,
    schema_name: schema.name,
    transaction_hash: receipt.transactionHash,
    transaction_id: receipt.id,
    attester_identity: request.attester_identity,
    eas: infrastructure.eas,
    mode: "EAS_ONCHAIN",
    decoded_fields: request.fields,
  };
}

export async function verifyEvidence(uid: string): Promise<any> {
  const state = loadState();
  if (!state.eas) throw new Error("EAS is not deployed");
  const eas = easContract(state.eas.eas);
  const attestation = await eas.getAttestation(uid);
  if (!attestation.uid || attestation.uid === ethers.ZeroHash) {
    return { valid: false, reasons: ["not_found"], uid, backend: "EAS_ONCHAIN" };
  }
  const reasons: string[] = [];
  if (attestation.revocationTime && BigInt(attestation.revocationTime) > 0n) reasons.push("revoked");
  if (attestation.expirationTime && BigInt(attestation.expirationTime) > 0n) {
    if (BigInt(attestation.expirationTime) <= BigInt(Math.floor(Date.now() / 1000))) reasons.push("expired");
  }
  const registry = registryContract(state.eas.schema_registry);
  const schemaRecord = await registry.getSchema(attestation.schema);
  if (!schemaRecord.uid || schemaRecord.uid === ethers.ZeroHash) reasons.push("schema_not_found");
  const schemaName = schemaDocument.schemas.find((s) => schemaUid(s.schema) === attestation.schema)?.name;
  let decoded: Record<string, unknown> | undefined;
  if (schemaName) {
    const definition = knownSchemas.get(schemaName)!;
    const decodedArray = ethers.AbiCoder.defaultAbiCoder().decode(
      schemaTypes(definition.schema),
      attestation.data,
    );
    decoded = Object.fromEntries(schemaFieldNames(definition.schema).map((name, index) => [name, decodedArray[index]]));
    if (
      decoded.previousAttestation &&
      String(decoded.previousAttestation) !== String(attestation.refUID)
    ) {
      reasons.push("previous_reference_mismatch");
    }
  } else {
    reasons.push("unknown_schema");
  }
  if (attestation.refUID && attestation.refUID !== ethers.ZeroHash) {
    const previous = await eas.getAttestation(attestation.refUID);
    if (!previous.uid || previous.uid === ethers.ZeroHash) reasons.push("previous_attestation_missing");
    else if (previous.revocationTime && BigInt(previous.revocationTime) > 0n) reasons.push("previous_attestation_revoked");
  }
  return {
    valid: reasons.length === 0,
    reasons,
    uid,
    schema_name: schemaName,
    attester: attestation.attester,
    recipient: attestation.recipient,
    schema_uid: attestation.schema,
    ref_uid: attestation.refUID,
    revocation_time: attestation.revocationTime.toString(),
    expiration_time: attestation.expirationTime.toString(),
    decoded_fields: decoded,
    backend: "EAS_ONCHAIN",
  };
}

export async function revokeEvidence(request: {
  uid: string;
  attester_identity: string;
  admin_identity?: string;
}): Promise<any> {
  const state = loadState();
  if (!state.eas) throw new Error("EAS is not deployed");
  const eas = easContract(state.eas.eas);
  const attestation = await eas.getAttestation(request.uid);
  if (!attestation.uid || attestation.uid === ethers.ZeroHash) throw new Error("unknown attestation UID");
  const verifier = verifierFor(request.attester_identity);
  const address = await verifier.address();
  if (String(address).toLowerCase() !== String(attestation.attester).toLowerCase()) {
    throw new Error("only the original attester identity can revoke this EAS attestation");
  }
  const receipt = await callPublic(request.attester_identity, EASArtifact.abi, "revoke", state.eas.eas, {
    request: {
      schema: attestation.schema,
      data: { uid: request.uid, value: 0 },
    },
  });
  if (!receipt.success) throw new Error("EAS revoke failed");
  return {
    uid: request.uid,
    transaction_hash: receipt.transactionHash,
    revoked: true,
    backend: "EAS_ONCHAIN",
  };
}

export function easStatus(): any {
  const record = loadState().eas;
  return {
    deployed: Boolean(record),
    ...(record || {}),
    schemas: schemaDocument.schemas.map((schema) => ({
      name: schema.name,
      schema: schema.schema,
      uid: record?.schema_uids[schema.name],
    })),
    backend: "EAS_ONCHAIN",
  };
}
