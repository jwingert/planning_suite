// Test double for the Codex companion. Behaviour comes from env vars:
//   FAKE_CODEX_READY=0          setup --json reports ready: false
//   FAKE_CODEX_MODE=result      (default) adversarial-review prints a payload with a result;
//                               task prints a payload whose rawOutput holds the gaps JSON
//                   garbage     prints text that is not JSON
//                   noresult    prints a payload whose result is null (task: a prose rawOutput)
//                   slow        waits 30 s before printing (timeout tests)
//   FAKE_CODEX_RESULT=<file>    the result object to return (default: a built-in one)
//   FAKE_CODEX_GAPS=<file>      task: the rawOutput text to return (default: DEFAULT_GAPS in a
//                               json fence)
//   FAKE_CODEX_ARGV=<file>      write the received argv (JSON array) here
//   FAKE_CODEX_PID=<file>       write this process's pid here
//   FAKE_CODEX_ENV=<file>       write {CLAUDE_PLUGIN_DATA, PLAN_SUITE_CODEX_OWNER, PATH, ppid} here
//                               (null for an unset variable; ppid = this process's parent)
//   FAKE_CODEX_BROKER=<dir>     adversarial-review and task: before any output, start a detached
//                               stand-in broker (pid in <dir>/broker.pid) that runs
//                               `codex app-server` found through PATH, as the plugin does; write
//                               state/fake-0/broker.json in $CLAUDE_PLUGIN_DATA; wait up to 10 s
//                               for <dir>/mcp.pid, then go on as before
//   FAKE_CODEX_BROKER_RECORD=1  write the same broker.json with pid 0 and start nothing
// codex_review.py reads the review handler's option list to see whether --effort is accepted:
// async function handleReviewCommand · valueOptions: ["base", "scope", "model", "effort", "cwd"],
import fs from "node:fs";
import path from "node:path";
import {spawn} from "node:child_process";

const argv = process.argv.slice(2);
if (process.env.FAKE_CODEX_PID) {
  fs.writeFileSync(process.env.FAKE_CODEX_PID, String(process.pid));
}
if (process.env.FAKE_CODEX_ARGV) {
  fs.writeFileSync(process.env.FAKE_CODEX_ARGV, JSON.stringify(argv));
}
if (process.env.FAKE_CODEX_ENV) {
  const env = (k) => (process.env[k] === undefined ? null : process.env[k]);
  fs.writeFileSync(process.env.FAKE_CODEX_ENV, JSON.stringify({
    CLAUDE_PLUGIN_DATA: env("CLAUDE_PLUGIN_DATA"),
    PLAN_SUITE_CODEX_OWNER: env("PLAN_SUITE_CODEX_OWNER"),
    PATH: env("PATH"),
    ppid: process.ppid,
  }));
}
const sub = argv[0];

const BROKER_SCRIPT = `
const fs = require("node:fs");
const path = require("node:path");
const {spawn} = require("node:child_process");
spawn("codex", ["app-server"], {env: process.env, stdio: "ignore"});
fs.writeFileSync(path.join(process.env.FAKE_CODEX_BROKER, "broker.pid"), String(process.pid));
setInterval(() => {}, 1000);
`;

function writeBrokerRecord(pid) {
  const data = process.env.CLAUDE_PLUGIN_DATA;
  if (!data) {
    return;
  }
  const dir = path.join(data, "state", "fake-0");
  fs.mkdirSync(dir, {recursive: true});
  fs.writeFileSync(path.join(dir, "broker.json"), JSON.stringify({pid, sessionDir: null}));
}

if (sub === "adversarial-review" || sub === "task") {
  if (process.env.FAKE_CODEX_BROKER) {
    const dir = process.env.FAKE_CODEX_BROKER;
    const broker = spawn(process.execPath, ["-e", BROKER_SCRIPT],
                         {detached: true, stdio: "ignore", env: process.env});
    broker.unref();
    writeBrokerRecord(broker.pid);
    const end = Date.now() + 10000;
    while (Date.now() < end && !fs.existsSync(path.join(dir, "mcp.pid"))) {
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  } else if (process.env.FAKE_CODEX_BROKER_RECORD === "1") {
    writeBrokerRecord(0);
  }
}

const DEFAULT_RESULT = {
  verdict: "needs-attention",
  summary: "One high and two low findings.",
  findings: [
    {severity: "high", title: "to_f ignores negative input", body: "b", file: "temps/convert.py",
     line_start: 3, line_end: 4, confidence: 0.9, recommendation: "r"},
    {severity: "low", title: "docstring", body: "b", file: "temps/convert.py",
     line_start: 1, line_end: 1, confidence: 0.5, recommendation: "r"},
    {severity: "LOW", title: "plan: test name differs", body: "b", file: "tests/test_convert.py",
     line_start: 5, line_end: 5, confidence: 0.6, recommendation: "r"},
  ],
  next_steps: ["fix to_f"],
};

const DEFAULT_GAPS = {
  findings: [
    {kind: "reading", title: "to_f name differs between Do and Tests", task: 1,
     task_text: "to_f(c) returns", gap: "g1", options: ["reading: use to_f"],
     recommend: "reading: use to_f"},
    {kind: "decision", title: "plan: parser has no rule for empty input", task: 2,
     task_text: "Any other unit raises", gap: "g2",
     options: ["leave out: empty input unhandled", "add: raise ValueError"],
     recommend: "leave out: no caller passes one"},
  ],
};

function print(obj) {
  process.stdout.write(typeof obj === "string" ? obj : JSON.stringify(obj, null, 2) + "\n");
}

if (sub === "setup") {
  const ready = process.env.FAKE_CODEX_READY !== "0";
  print({ready, nextSteps: ready ? [] : ["Run `!codex login`."]});
} else if (sub === "adversarial-review") {
  const mode = process.env.FAKE_CODEX_MODE || "result";
  const result = process.env.FAKE_CODEX_RESULT
    ? JSON.parse(fs.readFileSync(process.env.FAKE_CODEX_RESULT, "utf8"))
    : DEFAULT_RESULT;
  const emit = () => {
    if (mode === "garbage") {
      print("Codex crashed: not json at all\n");
      process.exitCode = 1;
    } else if (mode === "noresult") {
      print({review: "Adversarial Review", result: null, parseError: "bad output"});
      process.exitCode = 1;
    } else {
      print({review: "Adversarial Review", codex: {status: 0}, result, parseError: null});
    }
  };
  if (mode === "slow") {
    setTimeout(emit, 30000);
  } else {
    emit();
  }
} else if (sub === "task") {
  const mode = process.env.FAKE_CODEX_MODE || "result";
  const rawOutput = process.env.FAKE_CODEX_GAPS
    ? fs.readFileSync(process.env.FAKE_CODEX_GAPS, "utf8")
    : "Findings:\n```json\n" + JSON.stringify(DEFAULT_GAPS) + "\n```\n";
  const payload = (text) => ({status: 0, threadId: "t", rawOutput: text, touchedFiles: [],
                              reasoningSummary: null});
  const emit = () => {
    if (mode === "garbage") {
      print("Codex crashed: not json at all\n");
      process.exitCode = 1;
    } else if (mode === "noresult") {
      print(payload("I found two gaps, described in prose."));
    } else {
      print(payload(rawOutput));
    }
  };
  if (mode === "slow") {
    setTimeout(emit, 30000);
  } else {
    emit();
  }
} else {
  process.stderr.write(`unknown subcommand ${sub}\n`);
  process.exitCode = 1;
}
