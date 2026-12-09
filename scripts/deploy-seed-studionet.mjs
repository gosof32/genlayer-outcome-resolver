// Deploy Outcome Resolver to GenLayer Studionet and seed one demo question.
//
//   npm install
//   DRY_RUN=1 node scripts/deploy-seed-studionet.mjs                 # print the plan, touch nothing
//   node scripts/deploy-seed-studionet.mjs                           # deploy + seed a demo question
//   RESOLVE=1 node scripts/deploy-seed-studionet.mjs                # also run resolve(<question id>) once
//   CONTRACT=0x... node scripts/deploy-seed-studionet.mjs           # use an existing deployment
//
// Demo question: QUESTION (default "Does example.com say 'Example Domain'?"),
// SOURCE_URL (default https://example.com), EVIDENCE (default "Example Domain"),
// DEADLINE_DAYS (default 7). The question has no funds attached: create_question
// is not payable and resolve() is free apart from gas. The throwaway signer is
// funded by Studionet's sim_fundAccount faucet call only. For a real question,
// run with PRIVATE_KEY set to an account that holds test GEN.
// NOTE: RESOLVE=1 works any time while the question is OPEN and before its
// deadline (unlike a period check, there is nothing to wait for).
//
// Constructor: none (limits are constants in the contract).
// Signer: PRIVATE_KEY if set, otherwise a throwaway key in the git-ignored artifacts/keys.json,
// funded with Studionet's sim_fundAccount faucet call. State goes to deployments/studionet.json.

import fs from "node:fs";

const DRY = !!process.env.DRY_RUN;
const DO_RESOLVE = process.env.RESOLVE === "1";
const QUESTION = (process.env.QUESTION || "Does example.com say 'Example Domain'?").trim();
const SOURCE_URL = (process.env.SOURCE_URL || "https://example.com").trim();
const EVIDENCE = (process.env.EVIDENCE || "Example Domain").trim();
const DEADLINE_DAYS = Number(process.env.DEADLINE_DAYS || 7);
const KEYS = new URL("../artifacts/keys.json", import.meta.url);
const OUT = new URL("../deployments/studionet.json", import.meta.url);
const CODE = new URL("../contracts/outcome_resolver.py", import.meta.url);

if (DRY) {
  const deadline = Math.floor(Date.now() / 1000) + DEADLINE_DAYS * 86400;
  console.log("DRY RUN: no network calls, no transactions, no signing.\n");
  console.log(`1. deploy contracts/outcome_resolver.py (${fs.statSync(CODE).size} bytes)`);
  console.log("   constructor args: none");
  console.log(`2. create_question(question="${QUESTION}", source_url=${SOURCE_URL}, evidence="${EVIDENCE}", deadline=${deadline} = now + ${DEADLINE_DAYS} days)`);
  console.log("3. any time before the deadline: resolve(<question id>) settles it — YES if the evidence string is on the source, NO if it is not, UNDECIDED if the source is unreadable; expire(<question id>) after the deadline marks it EXPIRED");
  process.exit(0);
}

const { createClient, createAccount, generatePrivateKey } = await import("genlayer-js");
const { studionet } = await import("genlayer-js/chains");
const client = createClient({ chain: studionet });
const json = (v) => JSON.parse(JSON.stringify(v, (_, x) => (typeof x === "bigint" ? x.toString() : x instanceof Map ? Object.fromEntries(x) : x)));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const state = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, "utf8")) : { transactions: [] };

function save(extra = {}) {
  fs.mkdirSync(new URL("../deployments/", import.meta.url), { recursive: true });
  Object.assign(state, extra, { network: "studionet", rpc: "https://studio.genlayer.com/api", updated_at: new Date().toISOString() });
  fs.writeFileSync(OUT, JSON.stringify(json(state), null, 2) + "\n");
}

async function retry(fn, tries = 6) {
  for (let i = 1; ; i++) {
    try { return await fn(); } catch (e) { if (i >= tries) throw e; await sleep(3000 * i); }
  }
}

async function waitFinal(hash) {
  for (;;) {
    const tx = await retry(() => client.getTransaction({ hash }));
    const name = tx?.statusName ?? tx?.status_name ?? tx?.status;
    if (["FINALIZED", "CANCELED", "UNDETERMINED", "LEADER_TIMEOUT", "VALIDATORS_TIMEOUT"].includes(name)) return json(tx);
    await sleep(5000);
  }
}

function leaderReturn(tx) {
  const leader = tx.consensus_data?.leader_receipt?.[0] ?? tx.consensus_data?.leader_receipt ?? {};
  return leader.result?.payload?.readable ?? leader.result?.payload ?? null;
}

async function send(label, fn) {
  process.stdout.write(`- ${label} ... `);
  const hash = await retry(fn);
  state.transactions.push({ label, hash, submitted_at: new Date().toISOString() });
  save();
  const tx = await waitFinal(hash);
  const rec = state.transactions[state.transactions.length - 1];
  Object.assign(rec, { status: tx.statusName ?? tx.status_name ?? tx.status, returnValue: leaderReturn(tx) });
  save();
  console.log(`${rec.status} ${JSON.stringify(rec.returnValue ?? "").slice(0, 400)}`);
  return { tx, rec };
}

async function main() {
  let key = process.env.PRIVATE_KEY;
  if (!key) {
    if (!fs.existsSync(KEYS)) {
      fs.mkdirSync(new URL("../artifacts/", import.meta.url), { recursive: true });
      fs.writeFileSync(KEYS, JSON.stringify({ deployer: generatePrivateKey() }, null, 2));
    }
    key = JSON.parse(fs.readFileSync(KEYS, "utf8")).deployer;
  }
  const account = createAccount(key);
  if (!state.account) {
    if (!process.env.PRIVATE_KEY) await retry(() => client.request({ method: "sim_fundAccount", params: [account.address, 10_000_000_000_000] }));
    save({ account: account.address });
  }
  if (process.env.CONTRACT) save({ contract: process.env.CONTRACT });
  if (!state.contract) {
    const code = fs.readFileSync(CODE, "utf8");
    const { tx } = await send("deploy", () => client.deployContract({ account, code, args: [] }));
    const address = tx.data?.contract_address ?? tx.recipient ?? tx.to_address ?? tx.txDataDecoded?.contractAddress;
    if (!address) throw new Error("no contract address in the deploy receipt");
    save({ contract: address, constructor_args: [] });
    console.log(`  contract: ${address}`);
  }
  const C = state.contract;
  const deadline = Math.floor(Date.now() / 1000) + DEADLINE_DAYS * 86400;
  const write = (functionName, args, value = 0n) => () => client.writeContract({ account, address: C, functionName, args, value });
  const read = (functionName, args) => retry(() => client.readContract({ address: C, functionName, args }));

  if (!state.question) {
    const { rec } = await send(
      `create_question("${QUESTION}", ${SOURCE_URL}, "${EVIDENCE}", ${deadline})`,
      write("create_question", [QUESTION, SOURCE_URL, EVIDENCE, deadline]),
    );
    const qid = Number(rec.returnValue);
    if (!qid) throw new Error("no question id in the create_question return value");
    save({ question: { id: qid, asker: account.address, question: QUESTION, source_url: SOURCE_URL, evidence: EVIDENCE, deadline } });
    console.log(`\nDemo question #${qid} created. Resolve it any time before its deadline (${new Date(deadline * 1000).toISOString()}).`);
    console.log(`  resolve(${qid}) settles it — YES if "${EVIDENCE}" is on ${SOURCE_URL}, NO if not, UNDECIDED if the source is unreadable. expire(${qid}) after the deadline marks it EXPIRED.`);
  }
  if (DO_RESOLVE) {
    await send(`resolve(${state.question.id})`, write("resolve", [state.question.id]));
    save({ final_state: { question: json(await read("get_question", [state.question.id])), stats: json(await read("get_stats", [])) } });
    console.log(JSON.stringify(state.final_state, null, 2));
  }
}

main().catch((e) => { save(); console.error(e); process.exit(1); });
