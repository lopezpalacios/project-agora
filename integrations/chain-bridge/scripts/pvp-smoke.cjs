/* Real Noto-for-Noto atomic PvP experiment against the pinned local Paladin v1.0.0 devnet.
 * This is an executable smoke test, not a production settlement system.
 */
const fs = require("fs");
const path = require("path");
const sdk = require("@lfdecentralizedtrust/paladin-sdk");
const { ethers } = require("ethers");
const PaladinClient = sdk.default;
const { NotoFactory, NotoInstance, TransactionType } = sdk;

const ROOT = path.resolve(__dirname, "..");
const atomArtifact = JSON.parse(fs.readFileSync(path.join(ROOT, "artifacts/Atom.json"), "utf8"));
const atomFactoryArtifact = JSON.parse(fs.readFileSync(path.join(ROOT, "artifacts/AtomFactory.json"), "utf8"));
const NODE1 = "http://127.0.0.1:31548";
const NODE2 = "http://127.0.0.1:31648";
const NODE3 = "http://127.0.0.1:31748";
const BESU1 = "http://127.0.0.1:31545";
const TIMEOUT = 180000;

function log(...args) { console.log(...args); }
function fail(message) { console.error("FAILED: " + message); process.exit(1); }

async function deployPublic(paladin, from, artifact) {
  const txId = await paladin.ptx.sendTransaction({
    type: TransactionType.PUBLIC,
    abi: artifact.abi,
    bytecode: artifact.bytecode,
    function: "",
    from: from.lookup,
    data: {},
  });
  const receipt = await paladin.pollForReceipt(txId, TIMEOUT);
  if (!receipt?.contractAddress) fail("public deployment did not return a contract address");
  return { address: receipt.contractAddress, receipt };
}

async function getLockReceipt(paladin, future) {
  const receipt = await future.waitForReceipt(TIMEOUT, true);
  if (!receipt?.domainReceipt) fail("private receipt missing domain receipt");
  const info = receipt.domainReceipt.lockInfo;
  if (!info) fail("receipt missing lockInfo: " + JSON.stringify(receipt.domainReceipt).slice(0, 400));
  return { receipt, info };
}

(async () => {
  const p1 = new PaladinClient({ url: NODE1 });
  const p2 = new PaladinClient({ url: NODE2 });
  const p3 = new PaladinClient({ url: NODE3 });
  const provider = new ethers.JsonRpcProvider(BESU1);

  const [notaryA] = p1.getVerifiers("pvpNotaryA@node1");
  const [notaryB] = p2.getVerifiers("pvpNotaryB@node2");
  const [alice] = p2.getVerifiers("pvpAlice@node2");
  const [bob] = p3.getVerifiers("pvpBob@node3");

  log("STEP 1: deploy two Noto currency tokens");
  const tokenAFuture = await new NotoFactory(p1, "noto").newNoto(notaryA, {
    name: "PVP EUR TEST", symbol: "PEUR", notary: notaryA, notaryMode: "basic",
  }).waitForDeploy(TIMEOUT);
  if (!tokenAFuture) fail("token A deploy failed");
  const tokenB = await new NotoFactory(p2, "noto").newNoto(notaryB, {
    name: "PVP USD TEST", symbol: "PUSD", notary: notaryB, notaryMode: "basic",
  }).waitForDeploy(TIMEOUT);
  if (!tokenB) fail("token B deploy failed");
  log("TOKEN_A=" + tokenAFuture.address + " TOKEN_B=" + tokenB.address);

  log("STEP 2: issue local test deposits");
  let r = await tokenAFuture.mint(notaryA, { to: alice, amount: 1000, data: "0x" }).waitForReceipt(TIMEOUT);
  if (!r?.success) fail("token A mint failed");
  log("MINT_A_TX=" + r.transactionHash);
  r = await tokenB.mint(notaryB, { to: bob, amount: 1000, data: "0x" }).waitForReceipt(TIMEOUT);
  if (!r?.success) fail("token B mint failed");
  log("MINT_B_TX=" + r.transactionHash);

  log("STEP 3: deploy AtomFactory from the base ledger");
  const atomFactory = await deployPublic(p1, notaryA, atomFactoryArtifact);
  log("ATOM_FACTORY=" + atomFactory.address + " TX=" + atomFactory.receipt.transactionHash);

  log("STEP 4: lock and prepare token A (alice -> bob)");
  r = await tokenAFuture.using(p2).lock(alice, { amount: 100, data: "0x" }).waitForReceipt(TIMEOUT, true);
  if (!r?.domainReceipt?.lockInfo?.lockId) fail("token A lock receipt missing lock id");
  const lockA = r.domainReceipt.lockInfo.lockId;
  r = await tokenAFuture.using(p2).prepareUnlock(alice, {
    lockId: lockA, from: alice, recipients: [{ to: bob, amount: 100 }], unlockData: "0x", data: "0x",
  }).waitForReceipt(TIMEOUT, true);
  const unlockCallA = r?.domainReceipt?.lockInfo?.unlockCall;
  if (!unlockCallA) fail("token A prepare unlock missing unlockCall");
  log("LOCK_A=" + lockA + " UNLOCK_CALL_A_LEN=" + unlockCallA.length);

  log("STEP 5: lock and prepare token B (bob -> alice)");
  r = await tokenB.using(p3).lock(bob, { amount: 100, data: "0x" }).waitForReceipt(TIMEOUT, true);
  if (!r?.domainReceipt?.lockInfo?.lockId) fail("token B lock receipt missing lock id");
  const lockB = r.domainReceipt.lockInfo.lockId;
  r = await tokenB.using(p3).prepareUnlock(bob, {
    lockId: lockB, from: bob, recipients: [{ to: alice, amount: 100 }], unlockData: "0x", data: "0x",
  }).waitForReceipt(TIMEOUT, true);
  const unlockCallB = r?.domainReceipt?.lockInfo?.unlockCall;
  if (!unlockCallB) fail("token B prepare unlock missing unlockCall");
  log("LOCK_B=" + lockB + " UNLOCK_CALL_B_LEN=" + unlockCallB.length);

  log("STEP 6: create Atom with both Noto unlock operations");
  const txId = await p1.ptx.sendTransaction({
    type: TransactionType.PUBLIC,
    abi: atomFactoryArtifact.abi,
    function: "create",
    to: atomFactory.address,
    from: notaryA.lookup,
    data: { operations: [
      { contractAddress: tokenAFuture.address, callData: unlockCallA },
      { contractAddress: tokenB.address, callData: unlockCallB },
    ] },
  });
  const createReceipt = await p1.pollForReceipt(txId, TIMEOUT);
  if (!createReceipt?.success) fail("Atom creation failed");
  const txReceipt = await provider.getTransactionReceipt(createReceipt.transactionHash);
  const atomFactoryIface = new ethers.Interface(atomFactoryArtifact.abi);
  let atomAddress;
  for (const rawLog of txReceipt.logs) {
    try {
      const parsed = atomFactoryIface.parseLog({ topics: rawLog.topics, data: rawLog.data });
      if (parsed && parsed.name === "AtomDeployed") atomAddress = parsed.args.addr;
    } catch (_) {}
  }
  if (!atomAddress) fail("AtomDeployed event not found");
  log("ATOM=" + atomAddress + " CREATE_TX=" + createReceipt.transactionHash);

  log("STEP 7: delegate both locks to the Atom");
  r = await tokenAFuture.using(p2).delegateLock(alice, { lockId: lockA, delegate: atomAddress, data: "0x" }).waitForReceipt(TIMEOUT);
  if (!r?.success) fail("delegate A failed");
  log("DELEGATE_A_TX=" + r.transactionHash);
  r = await tokenB.using(p3).delegateLock(bob, { lockId: lockB, delegate: atomAddress, data: "0x" }).waitForReceipt(TIMEOUT);
  if (!r?.success) fail("delegate B failed");
  log("DELEGATE_B_TX=" + r.transactionHash);

  log("STEP 8: atomically execute both legs");
  const atomIface = new ethers.Interface(atomArtifact.abi);
  const executeData = atomIface.encodeFunctionData("execute", []);
  const atomTxId = await p1.ptx.sendTransaction({
    type: TransactionType.PUBLIC,
    to: atomAddress,
    from: notaryA.lookup,
    data: { "0x": executeData },
  });
  const executeReceipt = await p1.pollForReceipt(atomTxId, TIMEOUT);
  if (!executeReceipt?.success) fail("Atom execute failed");
  log("EXECUTE_TX=" + executeReceipt.transactionHash);

  await new Promise((resolve) => setTimeout(resolve, 3000));
  const aliceA = await tokenAFuture.using(p2).balanceOf(alice, { account: alice.lookup });
  const bobA = await tokenAFuture.using(p3).balanceOf(bob, { account: bob.lookup });
  const aliceB = await tokenB.using(p2).balanceOf(alice, { account: alice.lookup });
  const bobB = await tokenB.using(p3).balanceOf(bob, { account: bob.lookup });
  log("BALANCES=" + JSON.stringify({ aliceA, bobA, aliceB, bobB }));
  const expected = { aliceA: 900, bobA: 100, aliceB: 100, bobB: 900 };
  for (const [name, want] of Object.entries(expected)) {
    const got = { aliceA, bobA, aliceB, bobB }[name].totalBalance;
    if (String(got) !== String(want)) fail(`${name} balance ${got} != ${want}`);
  }
  log("PVP_ATOMIC_SETTLEMENT_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
