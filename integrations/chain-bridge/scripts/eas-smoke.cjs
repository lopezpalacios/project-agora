const sdk = require("@lfdecentralizedtrust/paladin-sdk");
const { ethers } = require("ethers");
const { EAS__factory, SchemaRegistry__factory } = require("@ethereum-attestation-service/eas-contracts");
const PaladinClient = sdk.default;
const { TransactionType } = sdk;
const TIMEOUT = 180000;
const p1 = new PaladinClient({ url: "http://127.0.0.1:31548" });
const provider = new ethers.JsonRpcProvider("http://127.0.0.1:31545");

async function deploy(abi, bytecode, data, label) {
  const [as] = p1.getVerifiers("easAdmin@node1");
  const txId = await p1.ptx.sendTransaction({
    type: TransactionType.PUBLIC, abi, bytecode, function: "", from: as.lookup, data,
  });
  const r = await p1.pollForReceipt(txId, TIMEOUT);
  console.log(label, "success=", r?.success, "address=", r?.contractAddress, "tx=", r?.transactionHash, "failure=", r?.failureMessage);
  if (!r?.contractAddress) process.exit(1);
  return r.contractAddress;
}
(async () => {
  console.log("Deploying SchemaRegistry...");
  const schemaRegistry = await deploy(SchemaRegistry__factory.abi, SchemaRegistry__factory.bytecode, {}, "SCHEMA_REGISTRY");
  console.log("Deploying EAS...");
  const eas = await deploy(EAS__factory.abi, EAS__factory.bytecode, { registry: schemaRegistry }, "EAS");
  console.log("ADDRESSES", JSON.stringify({ schemaRegistry, eas }));
})().catch(e => { console.error(e.message, e.shortMessage, e.details); process.exit(1); });
