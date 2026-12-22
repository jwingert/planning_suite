export const meta = {
  name: 'execute-plan',
  description: 'Run an approved plan task by task: implement, review, fix, record; then review the whole branch',
  whenToUse: 'After prepare_run.py wrote run.json for a plan the user approved',
  phases: [
    { title: 'Tasks', detail: 'each task in plan order: implement, review, fix rounds, record' },
    { title: 'Final review', detail: 'whole-branch review from the run base, one fix round' },
  ],
}

// args = run.json + { skill_dir, max_fix_rounds (default 2), done: [task numbers already done] }
// Optional: python (default 'python3'), codex_model (passed to codex_review.py --model; unset = the
// model of ~/.codex/config.toml, which should name a model family, not a version).
// Models are family names, so a run takes the newest model of the family and never falls behind:
// executor_model (implementers and fixers, default 'opus'), reviewer_model (the Claude reviewer,
// default 'opus'). A full model id pins one version; 'session' = the session's own model.
// Efforts, each one of 'low', 'medium', 'high', 'xhigh', 'max': executor_effort (implementers and
// fixers, default 'medium'); review_effort (task reviews) and final_review_effort (the whole-branch
// review) go to Codex (`--effort`; Codex's top tier is 'xhigh', so 'max' becomes 'xhigh'; unset = the
// Codex config) and to the Claude reviewer; claude_review_effort sets the Claude reviewer alone.
// The Claude reviewer, which reviews when Codex gives no review or is not the reviewer, runs at
// claude_review_effort, else the review effort of its scope, else 'max'. The Codex relay agent and
// the record, suite and page agents stay at 'low' on the session's model.
// run.json's `attempt` (1 + the run's stops so far) keeps review files of earlier attempts.
// Optional: page = {cmd, file, url, publish}: cmd = the render command, file = the page it writes,
// url = the plan page, publish = also publish to url. With it, a low-effort agent re-renders (and
// publishes) the page after each step; a refused publish turns publishing off for the rest of the run.

const A = args || {}
for (const k of ['skill_dir', 'run_dir', 'repo', 'branch', 'plan', 'base', 'reviewer', 'tasks', 'test_command']) {
  if (A[k] === undefined || A[k] === null || A[k] === '') {
    throw new Error('execute-plan: args.' + k + ' is missing; pass the run.json object plus skill_dir')
  }
}
if (!Array.isArray(A.tasks) || A.tasks.length === 0) {
  throw new Error('execute-plan: args.tasks is empty')
}
const filled = (s) => typeof s === 'string' && /\S/.test(s)
if (A.page !== undefined && A.page !== null) {
  const P = A.page
  const ok = typeof P === 'object' && !Array.isArray(P) && filled(P.cmd) && filled(P.file) &&
    (P.publish === undefined || typeof P.publish === 'boolean') && (P.publish !== true || filled(P.url))
  if (!ok) throw new Error('execute-plan: args.page needs cmd, file and (to publish) url')
}

const SEV = ['critical', 'high', 'medium', 'low']
const VERDICTS = ['approve', 'needs-attention']
const PY = A.python || 'python3'
const MAX_FIX = Number.isInteger(A.max_fix_rounds) && A.max_fix_rounds >= 0 ? A.max_fix_rounds : 2
const DONE = new Set((A.done || []).map(Number))
const CODEX_FIRST = A.reviewer === 'codex'
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
function effortArg(name) {
  const v = A[name]
  if (v === undefined || v === null) return null
  if (!EFFORTS.includes(v)) throw new Error('execute-plan: args.' + name + ' must be one of ' + EFFORTS.join(', '))
  return v
}
function modelArg(name, fallback) {
  const v = A[name]
  if (v === undefined || v === null) return fallback
  if (!filled(v)) throw new Error('execute-plan: args.' + name + " must be a model family, a model id or 'session'")
  return v.trim() === 'session' ? null : v.trim()
}
const EXEC_MODEL = modelArg('executor_model', 'opus')
const REVIEWER_MODEL = modelArg('reviewer_model', 'opus')
const EXEC_EFFORT = effortArg('executor_effort') || 'medium'
const REVIEW_EFFORT = effortArg('review_effort')
const FINAL_REVIEW_EFFORT = effortArg('final_review_effort')
const CLAUDE_REVIEW_EFFORT = effortArg('claude_review_effort')
const withEffort = (opts, e) => (e ? { ...opts, effort: e } : opts)
const withModel = (opts, m) => (m ? { ...opts, model: m } : opts)
const asExecutor = (opts) => withModel(withEffort(opts, EXEC_EFFORT), EXEC_MODEL)
const codexEffort = (e) => (e === 'max' ? 'xhigh' : e)
const CODEX_TIMEOUT = 480 // seconds; codex_review.py gives up before the Bash tool's 600 s cap
const ATTEMPT = Number.isInteger(A.attempt) && A.attempt > 1 ? A.attempt : 1
const TAG = ATTEMPT > 1 ? '-a' + ATTEMPT : ''
const strip = (s) => String(s).replace(/\/+$/, '')
const SKILL = strip(A.skill_dir)
const RUN = strip(A.run_dir)
const REVIEWS = RUN + '/reviews'
const CONTEXT = RUN + '/briefs/context.md'
const BY_N = new Map(A.tasks.map((t) => [t.n, t]))

const q = (s) => "'" + String(s).replace(/'/g, "'\\''") + "'"
const code = (s) => '`' + s + '`'
const PROGRESS = PY + ' ' + q(SKILL + '/scripts/progress.py') + ' ' + q(RUN) + ' add'
const CODEX = PY + ' ' + q(SKILL + '/scripts/codex_review.py')
const RECORD_FIX = PY + ' ' + q(SKILL + '/scripts/record_fix.py')
// A test command can outlast one Bash call (10 min at most), and an agent's result returns the
// moment its turn ends, so every agent starts it detached and waits in bounded calls.
const RUN_TESTS = PY + ' ' + q(SKILL + '/scripts/run_tests.py') + ' ' + q(RUN)
function testLine(name) {
  const log = q(RUN + '/logs/' + name + '.log')
  return 'Test command (from the plan): ' + code(A.test_command) + ', run from ' + A.repo + '. ' +
    'Run it with ' + code(RUN_TESTS + ' start ' + log) + ', then ' + code(RUN_TESTS + ' wait ' + log) +
    ', which prints the result and exits with its code, or prints `still running` after 100 s: ' +
    'then run the same wait again. Never wait by ending your turn or with Monitor: ' +
    'your result returns the moment your turn ends.'
}
const CONTEXT_LINE = 'The plan context (its Goal, Global Constraints and task list; the constraints bind ' +
  'every task, a failure they list as pre-existing is not yours to fix, and the other tasks deliver the ' +
  'rest of the Goal): ' + CONTEXT

const RULES = [
  'Work only in ' + A.repo + ' on branch ' + A.branch + '. Use absolute paths; run git as `git -C ' + A.repo + ' ...`.',
  'Never merge, push, rebase, reset, stash, or check out or change any other branch.',
  'Stage files by path only: never `git add -A`, `git add .` or `git commit -a`; never stage images or secrets.',
  'Do not start subagents; do all the work yourself.',
].map((r) => '- ' + r).join('\n')

const QUESTION_SCHEMA = {
  type: 'object',
  properties: {
    title: { type: 'string', minLength: 1, pattern: '\\S', description: 'the gap in 12 words or fewer; never blank' },
    task_text: { type: 'string', description: 'the task line the gap is in, quoted' },
    gap: { type: 'string', description: 'what the task text does not settle' },
    options: { type: 'array', items: { type: 'string' }, description: 'each starting "reading:", "leave out:" or "add:"' },
    recommend: { type: 'string', description: 'the option you recommend, and why' },
  },
  required: ['title', 'task_text', 'gap', 'options', 'recommend'],
}
const QUESTIONS = { type: 'array', items: QUESTION_SCHEMA, description: 'gaps left for a ruling; [] when none' }

const IMPL_SCHEMA = {
  type: 'object',
  properties: {
    status: { type: 'string', enum: ['DONE', 'DONE_WITH_CONCERNS', 'BLOCKED'] },
    base: { type: 'string', description: 'full sha of the task base the start command printed' },
    head: { type: 'string', description: 'full sha of HEAD after your last commit' },
    commits: { type: 'array', items: { type: 'string' }, description: '"<short sha> <subject>" each' },
    tests: { type: 'string', description: 'the test command you ran and its result line' },
    deviations: { type: 'array', items: { type: 'string' }, description: '"<what> · reason: <why>" each' },
    concerns: { type: 'array', items: { type: 'string' } },
    questions: QUESTIONS,
  },
  required: ['status', 'base', 'head', 'commits', 'tests', 'deviations', 'concerns', 'questions'],
}

const COUNTS = {
  type: 'object',
  properties: {
    critical: { type: 'integer', minimum: 0 },
    high: { type: 'integer', minimum: 0 },
    medium: { type: 'integer', minimum: 0 },
    low: { type: 'integer', minimum: 0 },
  },
  required: SEV,
}

const CODEX_SCHEMA = {
  type: 'object',
  properties: {
    codex_ok: { type: 'boolean', description: 'true only when the Codex command exited 0' },
    verdict: { type: 'string', enum: VERDICTS },
    counts: COUNTS,
    path: { type: 'string', description: 'the review JSON file' },
    recorded: { type: 'boolean', description: 'true only when the record command exited 0' },
    summary: { type: 'string', description: 'the review JSON summary' },
  },
  required: ['codex_ok'],
}

const REVIEW_SCHEMA = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: VERDICTS },
    counts: COUNTS,
    path: { type: 'string', description: 'the review JSON file' },
    recorded: { type: 'boolean', description: 'true only when the record command exited 0' },
    summary: { type: 'string', description: 'the review JSON summary' },
  },
  required: ['verdict', 'counts', 'path', 'recorded'],
}

const SUITE_SCHEMA = {
  type: 'object',
  properties: {
    exit: { type: 'integer' },
    line: { type: 'string' },
  },
  required: ['exit', 'line'],
}

const FIX_SCHEMA = {
  type: 'object',
  properties: {
    head: { type: 'string', description: 'full sha of HEAD after your last commit' },
    commits: { type: 'array', items: { type: 'string' }, description: '"<short sha> <subject>" each' },
    fixed: { type: 'array', items: { type: 'string' }, description: 'titles of the findings you fixed' },
    declined: {
      type: 'array',
      items: {
        type: 'object',
        properties: { title: { type: 'string' }, reason: { type: 'string' } },
        required: ['title', 'reason'],
      },
    },
    tests: { type: 'string', description: 'the test command you ran and its result line' },
    questions: QUESTIONS,
  },
  required: ['head', 'commits', 'fixed', 'declined', 'tests', 'questions'],
}

const RECORD_SCHEMA = {
  type: 'object',
  properties: {
    ok: { type: 'boolean', description: 'true when every command exited 0' },
    output: { type: 'string', description: 'the printed lines, or the error' },
  },
  required: ['ok', 'output'],
}

const PAGE_SCHEMA = {
  type: 'object',
  properties: {
    rendered: { type: 'boolean', description: 'true only when the render command exited 0' },
    published: { type: 'boolean', description: 'true only when the publish succeeded; false when skipped' },
    attempted: { type: 'boolean', description: 'true when a publish call was made' },
    error: { type: 'string', description: "the first error line, or ''" },
  },
  required: ['rendered', 'published', 'attempted', 'error'],
}

const isSha = (s) => typeof s === 'string' && /^[0-9a-f]{7,40}$/i.test(s.trim())
const short = (s) => (isSha(s) ? s.trim().slice(0, 7) : null)
const blocking = (c) => (c ? c.critical + c.high + c.medium : 0)
const fmt = (c) => (c ? SEV.map((s) => c[s]).join('/') : '-')
const words = (s, n) => String(s || '').split(/\s+/).filter(Boolean).slice(0, n).join(' ')
const validReview = (r) => !!r && r.recorded === true && VERDICTS.includes(r.verdict) && !!r.counts &&
  SEV.every((s) => Number.isInteger(r.counts[s]) && r.counts[s] >= 0)
// A test tool's own summary: from the first `N passed|failed|error(s)` to the end of that line.
function resultLine(s) {
  const str = String(s || '')
  const m = /\d+ (passed|failed|errors?)/.exec(str)
  return m ? str.slice(m.index).split('\n')[0].trim() : words(str, 12)
}
const RECORDED = 'Return recorded = true only when the record command exited 0; when it fails, ' +
  'return recorded = false and do not retry it.'


function lines(xs) {
  return xs.filter((x) => x !== null && x !== undefined).join('\n')
}

// ------------------------------------------------------------------ prompts

function implementPrompt(t) {
  const deps = (t.depends || []).map((d) => {
    const dt = BY_N.get(d)
    return dt ? '- Task ' + d + ': ' + dt.report : '- Task ' + d
  })
  return lines([
    'You are implementing Task ' + t.n + ' ("' + t.title + '") of the plan ' + A.plan + '.',
    '',
    '1. Record the start: ' + code(PROGRESS + ' --task ' + t.n + ' --state running --base-from ' + q(A.repo) +
      ' --note ' + q('implementing')),
    "   It prints `... · base <sha>`: that sha is this task's base (it stays the same when the task runs again).",
    '2. Read ' + SKILL + '/prompts/implementer.md and follow it.',
    '3. ' + CONTEXT_LINE,
    '4. Your brief (the task text): ' + t.brief,
    '5. ' + testLine('task-' + t.n + TAG + '-implement'),
    '6. Write your report to ' + t.report + ' in the format implementer.md gives.',
    deps.length ? '\nReports of the tasks this one depends on (their deviations bind you):\n' + deps.join('\n') : null,
    '',
    'Rules:',
    RULES,
    '',
    'Return: status, base, head, commits, tests, deviations, concerns, questions (as in your report; questions = [] when none).',
  ])
}

function reviewBits(scope, k, base, head) {
  const isTask = scope.kind === 'task'
  const t = scope.task
  const out = isTask ? REVIEWS + '/task-' + t.n + TAG + '-r' + k + '.json' : REVIEWS + '/final' + TAG + '-r' + k + '.json'
  const declined = isTask ? REVIEWS + '/task-' + t.n + '-declined.md' : REVIEWS + '/final-declined.md'
  const sha = short(head)
  const record = isTask
    ? PROGRESS + ' --task ' + t.n + ' --state review --findings-json ' + q(out) + ' --round ' + (k - 1) +
      (sha ? ' --commit ' + sha : '') + ' --note ' + q('review ' + k)
    : PROGRESS + ' --run --state final_review --findings-json ' + q(out) + ' --note ' + q('final review ' + k)
  const what = isTask
    ? 'Task ' + t.n + ' ("' + t.title + '"): the commits since ' + base + ' against the brief ' + t.brief
    : 'the whole branch: the commits since ' + base + ' against the plan ' + A.plan
  const effort = isTask ? REVIEW_EFFORT : FINAL_REVIEW_EFFORT
  return { isTask, t, out, declined, record, what, effort }
}

function codexPrompt(scope, k, base, head) {
  const b = reviewBits(scope, k, base, head)
  const cmd = CODEX + ' --repo ' + q(A.repo) + ' --base ' + q(base) + ' --out ' + q(b.out) +
    (b.isTask ? ' --brief ' + q(b.t.brief) + ' --context ' + q(CONTEXT) : ' --plan ' + q(A.plan)) +
    ' --declined ' + q(b.declined) + (A.codex_model ? ' --model ' + q(A.codex_model) : '') +
    (b.effort ? ' --effort ' + q(codexEffort(b.effort)) : '') +
    ' --timeout ' + CODEX_TIMEOUT
  return lines([
    'Codex review ' + k + ' of ' + b.what + ', in ' + A.repo + '.',
    '',
    '1. Run with the Bash tool in the foreground, timeout 600000 ms:',
    '   ' + code(cmd),
    '2. Exit 0: it printed `verdict · N findings (c/h/m/l)` and wrote ' + b.out + '. Record it: ' + code(b.record),
    '   ' + RECORDED,
    '   Return codex_ok = true, recorded, the verdict, counts {critical, high, medium, low} as printed, ' +
      'summary = the `summary` from ' + b.out + ', and path = ' + b.out + '.',
    '3. Exit 1 or 2: run it once more. Exit 3, a second failure, or the call cut off by the tool timeout:',
    '   Codex gave no review. Record nothing and return codex_ok = false.',
    '',
    'Do not review the code yourself. Change no file and make no commit.',
  ])
}

function claudePrompt(scope, k, base, head) {
  const b = reviewBits(scope, k, base, head)
  const spec = b.isTask
    ? 'the brief ' + b.t.brief + ', under the plan context ' + CONTEXT +
      ' (its Goal and Global Constraints bind every task)'
    : 'the plan ' + A.plan + ' (its Goal, Global Constraints and Review Focus; each task section for the code it touches)'
  return lines([
    'Review ' + k + ' of ' + b.what + ', in ' + A.repo + '.',
    '',
    '1. Read ' + SKILL + '/prompts/reviewer.md and follow it.',
    '2. The specification: ' + spec + '.',
    '3. Base: ' + base + '. Declined findings with reasons: ' + b.declined + ' (if it exists).',
    '4. ' + testLine((b.isTask ? 'task-' + b.t.n : 'final') + TAG + '-review-' + k),
    '5. Write the review JSON to ' + b.out + '.',
    '6. Record it: ' + code(b.record) + '. ' + RECORDED,
    '',
    'Change no file in the repository and make no commit; write only the review JSON.',
    'Return: recorded, verdict, counts {critical, high, medium, low} and summary as in ' + b.out +
      ', and path = ' + b.out + '.',
  ])
}

function fixPaths(scope) {
  const isTask = scope.kind === 'task'
  const t = scope.task
  return {
    declined: isTask ? REVIEWS + '/task-' + t.n + '-declined.md' : REVIEWS + '/final-declined.md',
    report: isTask ? t.report : RUN + '/reports/final.md',
  }
}

// The command that writes a fix round's records (report section, question blocks, declined
// lines) from the fixer's result. Backticks in the JSON become \u0060 so the command stays
// one code span in the record prompt; record_fix.py decodes them back.
// questions = the round's questions as asked() and planDefects() build them, so a plan-defect
// decline also gets its `### Question:` block (resume_run.py rule looks for it).
function fixRecord(scope, round, reviewPath, fx, questions) {
  const { declined, report } = fixPaths(scope)
  const data = JSON.stringify({
    head: fx.head, commits: fx.commits, fixed: fx.fixed, declined: fx.declined,
    tests: fx.tests, questions,
  }).replace(/`/g, '\\u0060')
  return RECORD_FIX + ' --report ' + q(report) + ' --declined ' + q(declined) + ' --review ' + q(reviewPath) +
    ' --round ' + round + ' --fix ' + q(data)
}

function fixPrompt(scope, round, reviewPath, base) {
  const isTask = scope.kind === 'task'
  const t = scope.task
  const spec = isTask
    ? 'The task text (the brief): ' + t.brief + '. ' + CONTEXT_LINE + '. The implementer\'s report: ' + t.report + '.'
    : 'The plan: ' + A.plan + ' (Goal, Global Constraints, Review Focus, and the task a finding touches; ' +
      'task reports are in ' + RUN + '/reports/).'
  return lines([
    'Fix round ' + round + ' for ' + (isTask ? 'Task ' + t.n + ' ("' + t.title + '")' : 'the final whole-branch review') +
      ' of the plan ' + A.plan + '.',
    '',
    isTask
      ? '1. Record the start: ' + code(PROGRESS + ' --task ' + t.n + ' --state fixing --round ' + round + ' --note ' + q('fix round ' + round))
      : '1. Nothing to record for this round.',
    '2. Read ' + SKILL + '/prompts/fixer.md and follow it.',
    '3. Findings to address: ' + reviewPath,
    '4. ' + spec + ' The changes under review: ' + code('git -C ' + A.repo + ' diff ' + base + '..HEAD') + '.',
    isTask
      ? '5. Run only the tests that cover your fixes: the test command\'s interpreter and options with its ' +
        'collection targets replaced by the Test files the task text lists and any test file you added ' +
        '(for `python -m pytest tests -q`: `python -m pytest <files> -q`). A command you cannot restrict ' +
        'that way: run it whole. The full test command runs once after the fix rounds. ' +
        'Test command (from the plan): ' + code(A.test_command) + ', run from ' + A.repo + '.'
      : '5. ' + testLine('final' + TAG + '-fix-' + round),
    '',
    'Rules:',
    RULES,
    '',
    'Return: head, commits, fixed (finding titles), declined ({title, reason} each), tests, questions ([] when none).',
  ])
}

function suitePrompt(t) {
  return testLine('task-' + t.n + TAG + '-suite') + ' Return exit = the code in the `run_tests exit N` line, ' +
    'and line = the test tool\'s own summary line above it (for pytest, the `N passed …` line). Change no file.'
}

function pagePrompt(publish) {
  const P = A.page
  return '1. Run with the Bash tool: ' + code(P.cmd) + '; it writes ' + code(P.file) + ' and its sidecar. 2. ' +
    (publish
      ? 'Only when step 1 exited 0: use the Artifact tool, `read` ' + code(P.url) + ', then publish `file_path` ' +
        code(P.file) + ' with `url` ' + code(P.url) + '; no `icon`.'
      : 'Do not publish.') +
    ' Return rendered = the command exited 0, published = the publish succeeded (false when skipped), ' +
    "attempted = a publish call was made, error = the first error line or ''. Change no other file."
}

function recordPrompt(cmds) {
  return lines([
    'Run exactly these commands with the Bash tool, in order, and nothing else:',
    ...cmds.map((c, i) => (i + 1) + '. ' + code(c)),
    '',
    'Return ok = true when every command exited 0, and output = their printed lines (or the error).',
  ])
}

// ------------------------------------------------------------------ steps

// The page refresh chain: one refresh at a time, and at most one waiting; a waiting refresh
// renders whatever the run has recorded by the time it starts.
let PHASE = 'Tasks'
let PUBLISH = !!(A.page && A.page.publish)
let pageChain = Promise.resolve()
let pageQueued = false
function refresh() {
  if (!A.page || pageQueued) return
  pageQueued = true
  pageChain = pageChain.then(async () => {
    pageQueued = false
    const r = await agent(pagePrompt(PUBLISH), { label: 'Page · refresh', phase: PHASE, schema: PAGE_SCHEMA, effort: 'low' })
    if (!r || r.rendered !== true) log('Page · refresh: render failed (' + words(r && r.error, 12) + ')')
    if (r && PUBLISH && r.attempted === true && r.published !== true) {
      PUBLISH = false
      log('Page · publishing off: ' + words(r.error, 12))
    }
  }).catch((e) => log('Page · refresh failed: ' + words(String(e), 12)))
}

async function record(cmds, label, ph) {
  const opts = { label, phase: ph, schema: RECORD_SCHEMA, effort: 'low' }
  let r = await agent(recordPrompt(cmds), opts)
  if (!r) r = await agent(recordPrompt(cmds), { ...opts, label: label + ' (retry)' })
  if (!r || !r.ok) log(label + ': progress not recorded (' + (r ? words(r.output, 20) : 'no result') + ')')
  refresh()
  return r
}

// Keeps every question an agent returns, whatever its shape. QUESTION_SCHEMA refuses a blank title,
// so the 'untitled question' fallback only covers output that bypassed the schema.
function asked(list, from, n) {
  const items = Array.isArray(list) ? list : (list === undefined || list === null ? [] : [list])
  return items.map((x) => {
    const o = x && typeof x === 'object' && !Array.isArray(x) ? x : { title: String(x) }
    const opts = Array.isArray(o.options) ? o.options : (o.options ? [o.options] : [])
    return {
      task: n, from, title: o.title ? String(o.title) : 'untitled question',
      task_text: String(o.task_text || ''), gap: String(o.gap || ''),
      options: opts.map(String), recommend: String(o.recommend || ''),
    }
  })
}

// A question with the same title as an earlier one is dropped.
function addNew(qs, more) {
  for (const x of more) {
    if (!qs.some((y) => y.title === x.title)) qs.push(x)
  }
}

// A `plan defect` decline the fixer returned without a question becomes one.
function planDefects(fx, qs, n) {
  for (const d of Array.isArray(fx.declined) ? fx.declined : []) {
    if (!d || !String(d.reason || '').trim().startsWith('plan defect')) continue
    if (qs.some((x) => x.title === String(d.title))) continue
    qs.push({ task: n, from: 'fixer', title: String(d.title), task_text: '', gap: String(d.reason), options: [], recommend: '' })
  }
}

// Codex (a low-effort relay) first when it is the reviewer; the Claude reviewer (reviewer_model, at
// claude_review_effort, else the scope's review effort, else 'max') when Codex gives no review or is
// not the reviewer. null = no review after one retry.
async function runReview(scope, k, base, head, ph, label) {
  const out = reviewBits(scope, k, base, head).out
  let name = label
  if (CODEX_FIRST) {
    const cx = await agent(codexPrompt(scope, k, base, head), { label, phase: ph, schema: CODEX_SCHEMA, effort: 'low' })
    if (cx && cx.codex_ok === true && validReview(cx)) {
      refresh()
      return { verdict: cx.verdict, counts: cx.counts, path: out, reviewer: 'codex', summary: words(cx.summary, 25) }
    }
    log(label + ': Codex gave no review; the Claude reviewer takes over')
    name = label + ' (claude)'
  }
  const opts = withModel(withEffort({ label: name, phase: ph, schema: REVIEW_SCHEMA },
    CLAUDE_REVIEW_EFFORT || reviewBits(scope, k, base, head).effort || 'max'), REVIEWER_MODEL)
  let rv = await agent(claudePrompt(scope, k, base, head), opts)
  if (!validReview(rv)) rv = await agent(claudePrompt(scope, k, base, head), { ...opts, label: name + ' (retry)' })
  refresh()
  return validReview(rv)
    ? { verdict: rv.verdict, counts: rv.counts, path: out, reviewer: 'claude', summary: words(rv.summary, 25) }
    : null
}

function outcome(rv) {
  if (!rv) return { state: 'failed', note: 'no review result' }
  const c = rv.counts
  const open = SEV.filter((s) => c[s] > 0).map((s) => c[s] + ' ' + s).join(', ')
  if (rv.verdict === 'approve') return { state: 'done', note: open ? 'approve · open: ' + open : 'approve' }
  if (c.critical + c.high > 0) return { state: 'failed', note: 'open: ' + open }
  if (c.medium > 0) return { state: 'done', note: 'open: ' + c.medium + ' medium' }
  return { state: 'done', note: c.low > 0 ? 'open: ' + c.low + ' low' : 'no findings left' }
}

// ------------------------------------------------------------------ tasks

phase('Tasks')
const results = []
const questions = []
let stoppedAt = null
let lastHead = null

// A relaunch shows the run's recorded state before its first task starts.
refresh()
await pageChain

for (const t of A.tasks) {
  if (DONE.has(t.n)) {
    results.push({ n: t.n, state: 'done', commits: [], verdict: null, counts: null, rounds: 0, earlier: true })
    continue
  }
  const late = (t.depends || []).filter((d) => !DONE.has(d) && !results.some((r) => r.n === d && r.state === 'done'))
  if (late.length) log('Task ' + t.n + ' depends on Task ' + late.join(', Task ') + ', which is not done')

  const impl = await agent(implementPrompt(t), asExecutor({ label: 'Task ' + t.n + ' · implement', phase: 'Tasks', schema: IMPL_SCHEMA }))
  refresh()
  const qs = []
  qs.push(...asked(impl && impl.questions, 'implementer', t.n))
  if (!impl || impl.status === 'BLOCKED') {
    const why = impl ? words((impl.concerns || [])[0] || (impl.deviations || [])[0] || 'see report', 10) : 'implementer returned no result'
    await record([
      PROGRESS + ' --task ' + t.n + ' --state blocked --note ' + q(why),
      PROGRESS + ' --run --state run_stopped --note ' + q('Task ' + t.n + ' blocked'),
    ], 'Task ' + t.n + ' · record', 'Tasks')
    results.push({ n: t.n, state: 'blocked', commits: impl ? impl.commits : [], verdict: null, counts: null, rounds: 0, note: why })
    questions.push(...qs)
    stoppedAt = t.n
    log('Task ' + t.n + ' blocked: ' + why + ' · run stopped')
    break
  }

  const base = isSha(impl.base) ? impl.base.trim() : (lastHead || A.base)
  let head = isSha(impl.head) ? impl.head.trim() : base
  const commits = [...(impl.commits || [])]
  let round = 0
  let failNote = null
  let fixTests = null
  let rv = await runReview({ kind: 'task', task: t }, 1, base, head, 'Tasks', 'Task ' + t.n + ' · review 1')

  while (rv && rv.verdict === 'needs-attention' && blocking(rv.counts) > 0 && round < MAX_FIX) {
    round += 1
    const fx = await agent(fixPrompt({ kind: 'task', task: t }, round, rv.path, base), asExecutor({
      label: 'Task ' + t.n + ' · fix ' + round, phase: 'Tasks', schema: FIX_SCHEMA,
    }))
    refresh()
    if (!fx) {
      // The fixer may have committed before it failed: nothing after the last review is trusted.
      failNote = 'fixer gave no result in round ' + round
      break
    }
    const fq = asked(fx.questions, 'fixer', t.n)
    planDefects(fx, fq, t.n)
    const fr = await record([fixRecord({ kind: 'task', task: t }, round, rv.path, fx, fq)], 'Task ' + t.n + ' · fix ' + round + ' · record', 'Tasks')
    if (!fr || !fr.ok) {
      failNote = 'fix round ' + round + ' records not written'
      break
    }
    fixTests = fx.tests
    addNew(qs, fq)
    if ((fx.commits || []).length === 0) {
      log('Task ' + t.n + ' · fix ' + round + ' made no commits; review ' + round + ' stands')
      break
    }
    if (isSha(fx.head)) head = fx.head.trim()
    commits.push(...(fx.commits || []))
    const next = await runReview({ kind: 'task', task: t }, round + 1, base, head, 'Tasks', 'Task ' + t.n + ' · review ' + (round + 1))
    if (!next) {
      failNote = 'no review result after fix round ' + round
      rv = null
      break
    }
    rv = next
  }

  // Fixers run only the tests that cover their fixes; the full test command runs once here.
  let suiteLine = null
  if (round > 0 && failNote === null && outcome(rv).state === 'done') {
    const st = await agent(suitePrompt(t), { label: 'Task ' + t.n + ' · suite', phase: 'Tasks', schema: SUITE_SCHEMA, effort: 'low' })
    refresh()
    suiteLine = st && typeof st.line === 'string' && st.line.trim() ? st.line.trim() : null
    if (!st || st.exit !== 0) failNote = 'suite failed after fix rounds: ' + words(st ? st.line : '', 8)
  }
  const testsLine = suiteLine || (fixTests !== null ? resultLine(fixTests) : '') || resultLine(impl.tests)

  const end = failNote ? { state: 'failed', note: failNote } : outcome(rv)
  let state = end.state
  let note = end.note
  if (state === 'done' && qs.length > 0) {
    state = 'question'
    note = qs.length + ' question' + (qs.length === 1 ? '' : 's') + ' · ' + end.note
  }
  const sha = short(head)
  const cmds = [
    PROGRESS + ' --task ' + t.n + ' --state ' + state + (sha ? ' --commit ' + sha : '') +
      (rv ? ' --findings-json ' + q(rv.path) : '') + ' --round ' + round +
      (testsLine ? ' --tests ' + q(testsLine) : '') + ' --note ' + q(note),
  ]
  if (state === 'failed') cmds.push(PROGRESS + ' --run --state run_stopped --note ' + q('Task ' + t.n + ' failed review'))
  if (state === 'question') cmds.push(PROGRESS + ' --run --state run_stopped --note ' + q('Task ' + t.n + ' questions'))
  await record(cmds, 'Task ' + t.n + ' · record', 'Tasks')
  results.push({
    n: t.n, state, commits, verdict: rv ? rv.verdict : null, counts: rv ? rv.counts : null,
    rounds: round, note,
  })
  questions.push(...qs)
  lastHead = head
  log('Task ' + t.n + ' ' + state + ' · ' + (rv ? rv.verdict + ' ' + fmt(rv.counts) : 'no review') +
    ' · ' + round + ' fix round' + (round === 1 ? '' : 's') + (failNote ? ' · ' + failNote : '') +
    (rv && rv.summary ? ' · ' + rv.summary : ''))
  if (state === 'failed' || state === 'question') {
    stoppedAt = t.n
    log('Run stopped at Task ' + t.n)
    break
  }
}

if (stoppedAt !== null) {
  await pageChain
  return { tasks: results, final: null, stopped_at: stoppedAt, questions }
}

// ------------------------------------------------------------------ final review

phase('Final review')
PHASE = 'Final review'
const FINAL = { kind: 'final' }
let head = lastHead || A.base
let finalRv = await runReview(FINAL, 1, A.base, head, 'Final review', 'Final review 1')
let finalRounds = 0
let stale = null
if (finalRv && finalRv.verdict === 'needs-attention' && blocking(finalRv.counts) > 0) {
  finalRounds = 1
  const fx = await agent(fixPrompt(FINAL, 1, finalRv.path, A.base), asExecutor({ label: 'Final fix', phase: 'Final review', schema: FIX_SCHEMA }))
  refresh()
  if (fx) {
    const fq = asked(fx.questions, 'fixer', null)
    planDefects(fx, fq, null)
    const fr = await record([fixRecord(FINAL, 1, finalRv.path, fx, fq)], 'Final fix · record', 'Final review')
    questions.push(...fq)
    if (isSha(fx.head)) head = fx.head.trim()
    if (!fr || !fr.ok) {
      stale = 'counts from before the fix; the fix records were not written'
    } else {
      const again = await runReview(FINAL, 2, A.base, head, 'Final review', 'Final review 2')
      if (again) finalRv = again
      else stale = 'counts from before the fix; the re-review gave no result'
    }
  } else {
    stale = 'counts from before the fix; the fixer gave no result'
  }
  if (stale) log('Final review: ' + stale)
}

const finalNote = finalRv
  ? 'final: ' + finalRv.verdict + ' · open ' + fmt(finalRv.counts) + (stale ? ' · before the fix' : '')
  : 'final review gave no result'
await record([PROGRESS + ' --run --state run_done --note ' + q(finalNote)], 'Run · record', 'Final review')
log(finalNote)

const final = finalRv ? { verdict: finalRv.verdict, counts: finalRv.counts, rounds: finalRounds } : null
if (final && stale) final.note = stale
await pageChain
return { tasks: results, final, stopped_at: null, questions }
