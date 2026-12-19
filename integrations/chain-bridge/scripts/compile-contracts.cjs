/* Compile the pinned Paladin Atom/AtomFactory contracts and the Agora Pente
 * approval registry using the same Solidity settings as Paladin v1.0.0.
 *
 * The compiled artifacts needed by the bridge are committed under ../../artifacts.
 * To regenerate them, install the pinned compiler tooling deliberately:
 *   npm install --no-save solc@0.8.30 @openzeppelin/contracts@5.3.0 \
 *       @openzeppelin/contracts-upgradeable@5.3.0
 * then run: node scripts/compile-contracts.cjs
 */
const fs = require("fs");
const path = require("path");
const solc = require("solc");

const root = path.resolve(__dirname, "..");
const sources = {
  "external/Atom.sol": fs.readFileSync(path.join(root, "external/Atom.sol"), "utf8"),
  "external/AtomFactory.sol": fs.readFileSync(path.join(root, "external/AtomFactory.sol"), "utf8"),
  "contracts/PrivateApprovalRegistry.sol": fs.readFileSync(
    path.join(root, "contracts/PrivateApprovalRegistry.sol"),
    "utf8",
  ),
};
const input = {
  language: "Solidity",
  sources: Object.fromEntries(Object.entries(sources).map(([name, content]) => [name, { content }])),
  settings: {
    optimizer: { enabled: true, runs: 200 },
    viaIR: true,
    evmVersion: "shanghai",
    outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } },
  },
};
function findImports(importPath) {
  const candidates = [
    path.join(root, importPath),
    path.join(root, "node_modules", importPath),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return { contents: fs.readFileSync(candidate, "utf8") };
    }
  }
  return { error: `not found: ${importPath}` };
}
const output = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports }));
const errors = output.errors || [];
for (const e of errors) {
  console.log(`${e.severity.toUpperCase()}: ${e.formattedMessage}`);
}
if (errors.some((e) => e.severity === "error")) process.exit(1);
fs.mkdirSync(path.join(root, "artifacts"), { recursive: true });
for (const [sourceName, contracts] of Object.entries(output.contracts || {})) {
  for (const [contractName, artifact] of Object.entries(contracts)) {
    const outPath = path.join(root, "artifacts", `${contractName}.json`);
    fs.writeFileSync(
      outPath,
      JSON.stringify({ contractName, sourceName, abi: artifact.abi, bytecode: artifact.evm.bytecode.object }, null, 2),
    );
    console.log(`wrote ${outPath}`);
  }
}
fs.writeFileSync(
  path.join(root, "artifacts", "compiler-settings.json"),
  JSON.stringify({
    solc: solc.version(),
    settings: input.settings,
    sources: Object.keys(sources),
    paladinTag: "v1.0.0",
  }, null, 2) + "\n",
);
