// Runs workflow/execute_plan.js with stubbed agent()/parallel()/phase()/log()/args and prints
// what happened as JSON: {meta, phases, calls, logs, result, error}. Each call records its
// label, phase, effort, model, schema (the property names), schema_full (the whole schema) and prompt.
//   node workflow_harness.mjs SCRIPT SCENARIO.json
// SCENARIO: {"args": {...}, "responses": {"<agent label>": <object> | null | [<per call>...]}}
// Labels without a response get a default: implement → DONE, review → approve (with
// codex_ok: true for the Codex relay, recorded: true), fix → one commit, record → ok,
// suite → exit 0 with "2 passed", Page · refresh → rendered and published; implement and fix
// return questions: [].
import fs from "node:fs";

const [scriptPath, scenarioPath] = process.argv.slice(2);
const src = fs.readFileSync(scriptPath, "utf8");
const scen = JSON.parse(fs.readFileSync(scenarioPath, "utf8"));

const m = src.match(/^export const meta = (\{[\s\S]*?\n\})\n/m);
if (!m) {
  console.log(JSON.stringify({error: "no `export const meta = {...}` block"}));
  process.exit(0);
}
const meta = new Function("return (" + m[1] + ")")();
const body = src.slice(m.index + m[0].length);

const SHA_A = "a".repeat(40);
const SHA_B = "b".repeat(40);
const SHA_C = "c".repeat(40);
const APPROVE = {codex_ok: true, verdict: "approve", counts: {critical: 0, high: 0, medium: 0, low: 0}, path: "x.json", recorded: true};

function defaults(label) {
  if (label === "Page · refresh") return {rendered: true, published: true, attempted: true, error: ""};
  if (/implement$/.test(label)) {
    return {status: "DONE", base: SHA_A, head: SHA_B, commits: ["bbbbbbb feat: task"], tests: "2 passed",
            deviations: [], concerns: [], questions: []};
  }
  if (/review \d+( \(claude\))?( \(retry\))?$/i.test(label)) return APPROVE;
  if (/fix( \d+)?$/i.test(label)) return {head: SHA_C, commits: ["ccccccc fix: finding"], fixed: ["t"], declined: [], tests: "2 passed", questions: []};
  if (/record( \(retry\))?$/.test(label)) return {ok: true, output: "ok"};
  if (/suite$/.test(label)) return {exit: 0, line: "2 passed"};
  return null;
}

const calls = [];
const logs = [];
const phases = [];
let current = null;
const seen = {};

async function agent(prompt, opts = {}) {
  const label = opts.label || "?";
  calls.push({label, phase: opts.phase ?? current, effort: opts.effort ?? null, model: opts.model ?? null,
              schema: opts.schema ? Object.keys(opts.schema.properties) : null,
              schema_full: opts.schema ?? null, prompt});
  const r = scen.responses || {};
  let resp;
  if (Object.prototype.hasOwnProperty.call(r, label)) {
    const v = r[label];
    if (Array.isArray(v)) {
      const i = (seen[label] = (seen[label] ?? -1) + 1);
      resp = v[Math.min(i, v.length - 1)];
    } else {
      resp = v;
    }
  } else {
    resp = defaults(label);
  }
  return resp === null || resp === undefined ? null : JSON.parse(JSON.stringify(resp));
}
async function parallel(thunks) {
  const out = [];
  for (const t of thunks) {
    try { out.push(await t()); } catch { out.push(null); }
  }
  return out;
}
function phase(title) { phases.push(title); current = title; }
function log(msg) { logs.push(String(msg)); }

Date.now = () => { throw new Error("Date.now() is not allowed in a workflow"); };
Math.random = () => { throw new Error("Math.random() is not allowed in a workflow"); };

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
let result = null;
let error = null;
try {
  const fn = new AsyncFunction("agent", "parallel", "phase", "log", "args", body);
  result = await fn(agent, parallel, phase, log, scen.args);
} catch (e) {
  error = String(e && e.message ? e.message : e);
}
console.log(JSON.stringify({meta, phases, calls, logs, result, error}));
