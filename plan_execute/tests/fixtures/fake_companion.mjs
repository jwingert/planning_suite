// Test double for the Codex companion. Behaviour comes from env vars:
//   FAKE_CODEX_READY=0          setup --json reports ready: false
//   FAKE_CODEX_MODE=result      (default) adversarial-review prints a payload with a result
//                   garbage     prints text that is not JSON
//                   noresult    prints a payload whose result is null
//                   slow        waits 30 s before printing (timeout tests)
//   FAKE_CODEX_RESULT=<file>    the result object to return (default: a built-in one)
//   FAKE_CODEX_ARGV=<file>      write the received argv (JSON array) here
//   FAKE_CODEX_PID=<file>       write this process's pid here
// codex_review.py reads the review handler's option list to see whether --effort is accepted:
// async function handleReviewCommand · valueOptions: ["base", "scope", "model", "effort", "cwd"],
import fs from "node:fs";

const argv = process.argv.slice(2);
if (process.env.FAKE_CODEX_PID) {
  fs.writeFileSync(process.env.FAKE_CODEX_PID, String(process.pid));
}
if (process.env.FAKE_CODEX_ARGV) {
  fs.writeFileSync(process.env.FAKE_CODEX_ARGV, JSON.stringify(argv));
}
const sub = argv[0];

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
} else {
  process.stderr.write(`unknown subcommand ${sub}\n`);
  process.exitCode = 1;
}
