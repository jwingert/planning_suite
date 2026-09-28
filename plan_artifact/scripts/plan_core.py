"""Plan parsing shared by render_plan.py and task_brief.py.

Provides:
  * ``task_brief(text, key)``: the text an executor receives for task ``key``: every line from
    a column-0 ``#... Task <key>`` heading up to (not including) the next task heading. A line
    starting with three backticks toggles a fence flag; headings inside a fence do not count.
  * ``parse_plan(text, ...)``: header fields, title, Plan View diagrams, tasks (Why, Depends on,
    Patches, Behavior changes, Files entries, git add / git mv paths, test functions, the Tests
    list, Done when, Interfaces lines), resolved file rows, the reduced dependency graph with its
    longest chain, body flags, and the placeholders the renderer's lint reports.
  * helpers the page renderer reuses: markdown inline rendering, fence detection, mermaid
    statement scanning, path and task-reference parsing, graph reduction.

Standard library only; Python 3.9+.
"""
from __future__ import annotations

import fnmatch
import hashlib
import html
import os
import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- constants

KIND_ORDER = "CMTDR"
TASK_FIELDS = {"why": "why", "depends on": "depends_on", "patches": "patches",
               "behavior changes": "behavior_changes", "behaviour changes": "behavior_changes"}
HEADER_FIELDS = {"goal", "architecture", "tech stack", "spec", "view", "decisions"}
KIND_WORDS = {"create": "C", "new": "C", "modify": "M", "edit": "M", "update": "M",
              "test": "T", "tests": "T", "delete": "D", "remove": "D",
              "move": "R", "rename": "R"}
# labels recognised only inside a Files block: files a task writes count as created,
# files it only reads are not files the task touches
OUTPUT_LABELS = {"output": "C", "outputs": "C", "write": "C", "writes": "C",
                 "produces": "C", "generates": "C"}
READ_LABELS = {"read", "reads", "input", "inputs", "uses", "consumes"}
BARE_FILES = {"Makefile", "Dockerfile", "LICENSE", "Procfile", "Justfile", "Rakefile"}
SHELL_LANGS = {"", "bash", "sh", "shell", "zsh", "console", "shell-session", "shellsession"}

# the task_brief patterns: a task starts at a column-0 heading '#... Task <digits>'
RE_TASK_HEADING = re.compile(r"^#+[ \t]+Task[ \t]+[0-9]+")
RE_TASK_KEY = re.compile(r"^#+[ \t]+Task[ \t]+([0-9]+)")
RE_TASK_PARTS = re.compile(
    r"^(#+)[ \t]+Task[ \t]+([0-9]+)(\S*?)"
    r"(?:[ \t]*:[ \t]*|[ \t]+[-\u2014\u2013][ \t]+|[ \t]+|$)(.*?)[ \t]*$")
# a task heading markdown renders but task_brief never sees (its pattern is anchored at column 0)
RE_INDENTED_TASK = re.compile(r"^ {1,3}#+[ \t]+Task[ \t]+[0-9]+")
RE_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")

RE_HEADING = re.compile(r"^(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
RE_HR = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
RE_TILDE = re.compile(r"^ {0,3}~{3,}")
RE_BOLD_FIELD = re.compile(r"^\*\*([A-Za-z][A-Za-z ]*?)(?::\*\*|\*\*:)[ \t]*(.*)$")
RE_FILES_LABEL = re.compile(r"^(?:[ \t]*[-*+][ \t]+)?\*\*Files:?\*\*:?[ \t]*(.*)$", re.I)
RE_KIND_LINE = re.compile(
    r"^[ \t]*[-*+][ \t]+(?:\*\*)?(Create|Modify|Tests?|Delete|Remove|Move|Rename)"
    r"(?:\*\*)?(?:[ \t]*\([^)]*\))?(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*(.*)$", re.I)
RE_LABEL_LINE = re.compile(
    r"^[ \t]*[-*+][ \t]+(?:\*\*)?(Outputs?|Writes?|Produces|Generates|Reads?|Inputs?|Uses|Consumes)"
    r"(?:\*\*)?(?:[ \t]*\([^)]*\))?(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*(.*)$", re.I)
# a Files entry that declares no file ("none (runtime only)", "No code changes.")
RE_NONE_ENTRY = re.compile(r"^[\s(*_]*(?:none|n/?a|nothing|no|not applicable|covered by|unchanged)\b", re.I)
RE_BRACE = re.compile(r"\{([^{}]*)\}")
RE_ANGLE = re.compile(r"<[^<>\s/]+>")
RE_LIST_ITEM = re.compile(r"^([ \t]*)(?:[-*+]|\d{1,9}[.)])[ \t]+(.*)$")
RE_PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_ ]+>")       # `<ID>`, `<KEY_V2>`; a one-letter `<N>` is fine
# words that stand in for text the plan should carry (outside code fences and code spans)
RE_PLACEHOLDER_WORD = re.compile(r"\b(?:TBD|TODO|FIXME)\b|(?i:\b(?:similar to|same as|as in)[ \t]+Tasks?\b|\bhandle[ \t]+edge[ \t]+cases\b|\bas[ \t]+needed\b|\betc\.)")
RE_COMMENT_MARK = re.compile(r"(?:^|\s)(?:#|//)")
RE_INTERFACE = re.compile(r"^[ \t]*[-*+][ \t]+(?:\*\*)?(Produces|Consumes)(?::\*\*|\*\*:|:)[ \t]*(.*?)[ \t]*$", re.I)
RE_CONSUMES_TASK = re.compile(r"^(.*?)[ \t]*\((?:from[ \t]+)?Task[ \t]+(\d+)\)[ \t]*\.?$", re.I)
RE_TEST_DEF = re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(test_\w+)")
# a **Tests:** item names its test first: `test_x`, `tests/test_a.py::test_x`, `test_x[case]`
RE_TEST_ITEM = re.compile(r"^(?:\*\*)?`(?:[^`\s]*::)?(test_\w+)(?:\[[^`]*\]|\([^`]*\))?`")
CODE_HEAVY_LINES = 40         # a task's fenced code over this many lines, or over half its lines
RE_PATH_SUFFIX = re.compile(r"^(.*?[^:]):(\d+(?:[-\u2013]\d+)?(?:,[ ]*\d+(?:[-\u2013]\d+)?)*|[A-Za-z_][\w.]*)$")
RE_PATH_COMMENT = re.compile(
    r"^[ \t]*(?:#|//|--|;+|/\*|<!--)[ \t]*([\w.~\-/]*[\w\-](?:\.[A-Za-z0-9_]+|/)|[\w.~\-/]+/[\w.\-]+)"
    r"[ \t]*(?:\*/|-->)?[ \t]*$")


# --------------------------------------------------------------------------- small helpers

def esc(s: str) -> str:
    return html.escape(s, quote=True)


def split_lines(text: str) -> List[str]:
    """The plan's lines: split on newline; a final newline ends the last line."""
    if not text:
        return []
    parts = text.split("\n")
    if parts[-1] == "":
        parts.pop()
    return parts


def plan_sha8(text: str) -> str:
    """Plan identity: drop **View:** lines, untick checkboxes, sha256, first 8 hex digits."""
    t = re.sub(r"(?m)^\*\*View:\*\*.*(?:\n|$)", "", text)
    t = re.sub(r"- \[[xX]\]", "- [ ]", t)
    return hashlib.sha256(t.encode("utf-8", "surrogateescape")).hexdigest()[:8]


def heading_text(m) -> str:
    txt = m.group(2) or ""
    return re.sub(r"(?:^|[ \t]+)#+$", "", txt).strip()


def split_outside_code(text: str, sep: str = ";") -> List[str]:
    """Split on ``sep`` except inside backtick code spans."""
    out, buf, in_code = [], "", False
    for ch in text:
        if ch == "`":
            in_code = not in_code
        if ch == sep and not in_code:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    out.append(buf)
    return [p.strip() for p in out if p.strip()]


def scan_chunks(text: str) -> List[Tuple[str, str, int]]:
    """Split inline text into ('code'|'text', content, paren_depth) chunks.

    Parentheses inside code spans do not count toward the depth."""
    chunks: List[Tuple[str, str, int]] = []
    depth, i, n, buf = 0, 0, len(text), ""
    while i < n:
        c = text[i]
        if c == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            ticks = text[i:j]
            m = re.compile(r"(?<!`)" + ticks + r"(?!`)").search(text, j)
            if not m:
                buf += ticks
                i = j
                continue
            if buf:
                chunks.append(("text", buf, depth))
                buf = ""
            chunks.append(("code", text[j:m.start()], depth))
            i = m.end()
            continue
        if c in "()":
            if buf:
                chunks.append(("text", buf, depth))
                buf = ""
            depth = depth + 1 if c == "(" else max(0, depth - 1)
            i += 1
            continue
        buf += c
        i += 1
    if buf:
        chunks.append(("text", buf, depth))
    return chunks


def split_suffix(s: str) -> Tuple[str, str]:
    """'gui.py:2055-2070' -> ('gui.py', '2055-2070'); 'reg.py:_guard' -> ('reg.py', '_guard')."""
    if "::" in s:
        p, _, rest = s.partition("::")
        if _pathish(p):
            return p, rest
    m = RE_PATH_SUFFIX.match(s)
    if m and _pathish(_mask_templates(m.group(1))):
        return m.group(1), m.group(2)
    return s, ""


def _pathish(p: str) -> bool:
    if not p or any(c in p for c in " \t()[]{}<>\"'=,;|\\") or "://" in p:
        return False
    if p.startswith("$") or p.startswith("-"):
        return False
    if "/" in p:
        return bool(re.search(r"[A-Za-z0-9_]", p))
    return bool(re.search(r"\.[A-Za-z][A-Za-z0-9_\-]{0,9}$", p)) or p in BARE_FILES


def _mask_templates(p: str) -> str:
    """Stand-ins for the parts of a path that are not literal: globs, {a,b} / {name}, <name>."""
    p = RE_BRACE.sub("x", p)
    p = RE_ANGLE.sub("x", p)
    return p.replace("*", "x").replace("?", "x")


def looks_like_path(s: str) -> bool:
    s = s.strip()
    if not s:
        return False
    p, _ = split_suffix(s)
    return _pathish(_mask_templates(p))


def expand_braces(p: str, limit: int = 64) -> List[str]:
    """'figs/a.{png,pdf}' -> ['figs/a.png', 'figs/a.pdf']; a group with no comma ('{cellid}') stays."""
    for m in RE_BRACE.finditer(p):
        if "," in m.group(1):
            out: List[str] = []
            for alt in m.group(1).split(","):
                out.extend(expand_braces(p[:m.start()] + alt.strip() + p[m.end():], limit))
                if len(out) >= limit:
                    return out[:limit]
            return out
    return [p]


def has_glob(p: str) -> bool:
    return any(c in p for c in "*?[")


def is_outside(p: str) -> bool:
    return p.startswith("/") or p.startswith("~") or p == ".." or p.startswith("../")


def norm_path(p: str) -> str:
    p = p.strip()
    if is_outside(p):
        return p
    is_dir = p.endswith("/")
    q = posixpath.normpath(p) if p not in ("", ".") else p
    if q == ".":
        return q
    return q + ("/" if is_dir and not q.endswith("/") else "")


def comps(p: str) -> List[str]:
    return [c for c in p.strip("/").split("/") if c not in ("", ".")]


# --------------------------------------------------------------------------- task text

def brief_indices(lines: List[str], key: str) -> List[int]:
    """Indices of the lines that make up task ``key``'s text."""
    pat = re.compile(r"^#+[ \t]+Task[ \t]+" + re.escape(key) + r"(?:[^0-9]|$)")
    infence = intask = False
    out = []
    for i, line in enumerate(lines):
        if line.startswith("```"):
            infence = not infence
        if not infence and RE_TASK_HEADING.match(line):
            intask = bool(pat.match(line))
        if intask:
            out.append(i)
    return out


def task_brief(text: str, key: str) -> str:
    """Task ``key``'s text as newline-terminated lines; '' when the plan has no such task."""
    lines = split_lines(text)
    return "".join(lines[i] + "\n" for i in brief_indices(lines, key))


# --------------------------------------------------------------------------- data model

@dataclass
class Flag:
    rule: str
    label: str
    line: int                 # 1-based
    text: str
    task: Optional[int] = None
    task_name: str = ""
    scope: str = "plan"

    def where(self) -> str:
        if self.task is None:
            return self.scope
        return "Task %d: %s" % (self.task, self.task_name) if self.task_name else "Task %d" % self.task

    def message(self) -> str:
        return "L%d · %s · %s · %s" % (self.line, self.where(), self.label, self.text)

    def to_dict(self) -> dict:
        return {"rule": self.rule, "label": self.label, "line": self.line, "task": self.task,
                "text": self.text, "message": self.message()}


@dataclass
class FileEntry:
    raw: str
    path: str
    suffix: str
    kind: str
    line: int                 # 0-based index
    task: int
    group: int                # source-line id (sibling resolution)
    status: str = ""          # full | resolved | unresolved | outside
    final: str = ""


@dataclass
class GitPath:
    path: str
    cmd: str
    line: int
    task: int
    partner: str = ""         # git mv: the other end of the move
    role: str = ""            # git mv: 'src' | 'dst'


@dataclass
class Diagram:
    block: str                # architecture | workflow
    caption: str              # the line above the fence
    claim: str                # the caption minus a leading 'Before ·' / 'After ·'
    source: str
    line: int                 # 0-based fence line


@dataclass
class Task:
    key: str
    n: int
    name: str
    heading_line: int
    idxs: List[int]
    why: Optional[str] = None
    depends_raw: Optional[str] = None
    depends_on: List[int] = field(default_factory=list)
    patches_raw: Optional[str] = None
    patches: List[dict] = field(default_factory=list)
    behavior_changes: List[str] = field(default_factory=list)
    files: List[FileEntry] = field(default_factory=list)
    git: List[GitPath] = field(default_factory=list)
    tests: List[str] = field(default_factory=list)
    field_lines: Dict[str, int] = field(default_factory=dict)
    tests_field: Optional[str] = None          # the **Tests:** line's own text; None = no such line
    test_items: List[Tuple[str, int]] = field(default_factory=list)   # (item text, line index)
    test_names: List[str] = field(default_factory=list)   # backticked test_… names starting the items
    test_full: List[str] = field(default_factory=list)    # each item with its continuation lines
    interfaces: List[Tuple[str, str, Optional[int], int]] = field(default_factory=list)
    # ('produces' | 'consumes', signature text, the task a Consumes line names, line index)
    done_when: Optional[str] = None
    code_lines: int = 0                        # lines inside fenced code blocks

    @property
    def distinct_tests(self) -> List[str]:
        """Test names in code (`def test_…`) and in the **Tests:** list, each once."""
        return list(dict.fromkeys(self.tests + self.test_names))


@dataclass
class Row:
    path: str
    is_dir: bool
    status: str
    kinds: List[str] = field(default_factory=list)
    tasks: List[int] = field(default_factory=list)
    task_kinds: Dict[int, List[str]] = field(default_factory=dict)
    moves: List[Tuple[str, str]] = field(default_factory=list)   # ('→' | '←', other path)


@dataclass
class Plan:
    path: str
    display_path: str
    text: str
    lines: List[str]
    title: str = ""           # <title>: short, plain (platform rule: a name, no explainer)
    heading: str = ""         # the page H1: plan H1 minus a trailing '(Implementation) Plan', markdown
    h1: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    plan_view: bool = False
    diagrams: List[Diagram] = field(default_factory=list)
    tasks: List[Task] = field(default_factory=list)
    flags: List[Flag] = field(default_factory=list)
    placeholders: List[Flag] = field(default_factory=list)   # stand-in text: lint errors, not flags
    rows: List[Row] = field(default_factory=list)
    graph_edges: List[Tuple[int, int]] = field(default_factory=list)
    chain: List[int] = field(default_factory=list)
    sha8: str = ""
    counts: Dict[str, int] = field(default_factory=dict)

    @property
    def task_by_n(self) -> Dict[int, Task]:
        d: Dict[int, Task] = {}
        for t in self.tasks:
            d.setdefault(t.n, t)
        return d


# --------------------------------------------------------------------------- graph helpers

def _topo(nodes: List[int], edges) -> List[int]:
    succ = {v: [] for v in nodes}
    indeg = {v: 0 for v in nodes}
    for u, v in edges:
        succ[u].append(v)
        indeg[v] += 1
    order, ready = [], [v for v in nodes if indeg[v] == 0]
    pos = {v: k for k, v in enumerate(nodes)}
    while ready:
        ready.sort(key=pos.get)
        u = ready.pop(0)
        order.append(u)
        for v in succ[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                ready.append(v)
    if len(order) != len(nodes):
        raise ValueError("dependency graph has a cycle")
    return order


def transitive_reduction(nodes: List[int], edges) -> List[Tuple[int, int]]:
    """Edges of a DAG minus every edge u->v that another path u ~> v already implies."""
    edges = sorted(set((u, v) for u, v in edges if u != v))
    order = _topo(nodes, edges)
    succ: Dict[int, List[int]] = {v: [] for v in nodes}
    for u, v in edges:
        succ[u].append(v)
    reach: Dict[int, set] = {}
    for u in reversed(order):
        r = set()
        for w in succ[u]:
            r.add(w)
            r |= reach[w]
        reach[u] = r
    kept = []
    for u, v in edges:
        if not any(w != v and v in reach[w] for w in succ[u]):
            kept.append((u, v))
    pos = {v: k for k, v in enumerate(nodes)}
    kept.sort(key=lambda e: (pos[e[1]], pos[e[0]]))
    return kept


def longest_chain(nodes: List[int], edges) -> List[int]:
    """Nodes of a longest path (by node count); ties go to the earliest node."""
    edges = sorted(set((u, v) for u, v in edges if u != v))
    if not nodes:
        return []
    order = _topo(nodes, edges)
    pos = {v: k for k, v in enumerate(nodes)}
    pred: Dict[int, List[int]] = {v: [] for v in nodes}
    for u, v in edges:
        pred[v].append(u)
    length: Dict[int, int] = {}
    back: Dict[int, Optional[int]] = {}
    for v in order:
        best, arg = 0, None
        for u in sorted(pred[v], key=pos.get):
            if length[u] > best:
                best, arg = length[u], u
        length[v], back[v] = best + 1, arg
    end = min(nodes, key=lambda v: (-length[v], pos[v]))
    chain = [end]
    while back[chain[-1]] is not None:
        chain.append(back[chain[-1]])
    return list(reversed(chain))


# --------------------------------------------------------------------------- mermaid id scan

RE_MM_LINK_TEXT = re.compile(
    r"<?(?:--|==|-\.)[ \t]+(?:(?!-->|---|==>|===|\.->|\.-).)*?[ \t]*"
    r"(?:-{2,}[>ox]|-{3,}|={2,}[>ox]|={3,}|\.-+[>ox]?)")
RE_MM_LINK = re.compile(r"<?(?:-{2,}[>ox]?|={2,}[>ox]?|-\.+-[>ox]?|~{3,})")
RE_MM_ID = re.compile(r"\w(?:[\w./]|-(?=\w))*")
MM_SKIP = {"classdef", "class", "style", "linkstyle", "click", "direction",
           "acctitle", "accdescr", "accdescr:", "acctitle:"}


def _mm_statements(line: str) -> List[str]:
    out, buf, q, depth = [], "", False, 0
    for ch in line:
        if ch == '"':
            q = not q
        elif not q and ch in "([{":
            depth += 1
        elif not q and ch in ")]}":
            depth = max(0, depth - 1)
        if ch == ";" and not q and depth == 0:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    out.append(buf)
    return [s.strip() for s in out if s.strip()]


def _mm_skip_shape(s: str, i: int) -> int:
    stack = []
    j, n = i, len(s)
    while j < n:
        ch = s[j]
        if ch == '"':
            k = s.find('"', j + 1)
            j = n if k < 0 else k + 1
            continue
        if j == i and ch == ">":
            stack.append("[")
        elif ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if stack:
                stack.pop()
            if not stack:
                return j + 1
        j += 1
    return n


def mermaid_label(s: str) -> str:
    s = s.replace("`", "")
    return re.sub(r'[#"<>&]', lambda m: {"#": "#35;", '"': "#quot;", "<": "#lt;",
                                         ">": "#gt;", "&": "#amp;"}[m.group(0)], s)


# --------------------------------------------------------------------------- path resolution

class PathResolver:
    """Short relative paths resolve by unique suffix match against the plan's full paths."""

    def __init__(self, file_paths, git_paths, mentioned=(), repo_root: Optional[str] = None):
        fp = [norm_path(p) for p in file_paths if p and not is_outside(p)]
        gp = [norm_path(p) for p in git_paths if p and not is_outside(p)]
        mp = [norm_path(p) for p in mentioned if p and not is_outside(p)]
        self.repo_root = repo_root
        nonfirst = set()
        for p in fp + gp + mp:
            cs = comps(p)
            nonfirst.update(cs[1:] if p.endswith("/") else cs[1:-1])
        top = set()
        for g in gp:
            cs = comps(g)
            if cs and (len(cs) > 1 or g.endswith("/")):
                top.add(cs[0])
        # a full path written only in prose (header file list, a step) also names a top folder
        for p in fp + mp:
            cs = comps(p)
            if cs and (len(cs) > 1 or p.endswith("/")) and cs[0] not in nonfirst:
                top.add(cs[0])
        self.top = top
        full = set(gp)
        for p in fp + mp:
            if self.is_full(p):
                full.add(p)
        self.full = {f.rstrip("/") for f in full if not has_glob(f) and f not in (".", "")}
        self.dirs = set()
        for f in self.full:
            cs = comps(f)
            for k in range(1, len(cs)):
                self.dirs.add("/".join(cs[:k]))

    def is_full(self, p: str) -> bool:
        if is_outside(p):
            return False
        cs = comps(p)
        if not cs or (len(cs) == 1 and not p.endswith("/")):
            return False
        return cs[0] in self.top

    def resolve(self, p: str, sibling_dirs=()) -> Tuple[str, str]:
        if is_outside(p):
            return "outside", p
        q = norm_path(p)
        if self.is_full(q):
            return "full", q
        slash = "/" if q.endswith("/") else ""
        key = q.rstrip("/")
        pool = (self.full | self.dirs) if slash else self.full
        cands = sorted(f for f in pool if f == key or f.endswith("/" + key))
        if len(cands) == 1:
            return "resolved", cands[0] + slash
        for d in sibling_dirs:
            s = (d.rstrip("/") + "/" + key) if d else key
            if not cands or s in cands:
                return "resolved", s + slash
        # last resort (no match, or an ambiguous one such as `CLAUDE.md` beside `pkg/CLAUDE.md`):
        # the path exists as written in the repository the plan lives in
        if len(cands) != 1 and self.repo_root and key and not has_glob(key) \
                and os.path.exists(os.path.join(self.repo_root, key)):
            return "full", q
        return "unresolved", q


# --------------------------------------------------------------------------- git commands

def git_paths_in(code: List[Tuple[int, str]]) -> List[Tuple[str, str, int, str, str]]:
    """(path, 'add'|'mv', line index, partner, role) for every git add / git mv in a shell fence.

    For ``git mv SRC DST`` the source gets partner DST and role 'src', the destination partner
    SRC and role 'dst' (several sources into a folder: each source's partner is DST/<name>)."""
    logical: List[Tuple[int, str]] = []
    buf, start = "", None
    for idx, line in code:
        s = line.rstrip()
        if s.startswith("$ "):
            s = s[2:]
        if start is None:
            start = idx
        if s.endswith("\\"):
            buf += s[:-1] + " "
            continue
        logical.append((start, buf + s))
        buf, start = "", None
    if buf:
        logical.append((start, buf))
    out = []
    for idx, text in logical:
        if "git" not in text:
            continue
        try:
            lex = shlex.shlex(text, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            toks = list(lex)
        except ValueError:
            toks = text.split()
        cmds, cur = [], []
        for t in toks:
            if t in (";", "&&", "||", "|", "&", "(", ")", "{", "}"):
                cmds.append(cur)
                cur = []
            else:
                cur.append(t)
        cmds.append(cur)
        for cmd in cmds:
            clean, skip = [], False
            for k, t in enumerate(cmd):
                if skip:
                    skip = False
                    continue
                if t in (">", ">>", "<", "<<", ">&", "&>", "<&", ">|"):
                    if clean and clean[-1].isdigit():
                        clean.pop()
                    skip = True
                    continue
                clean.append(t)
            while clean and re.match(r"^[A-Za-z_]\w*=", clean[0]):
                clean.pop(0)
            if not clean or clean[0] != "git":
                continue
            k = 1
            while k < len(clean) and clean[k].startswith("-"):
                k += 2 if clean[k] in ("-C", "-c") else 1
            if k >= len(clean) or clean[k] not in ("add", "mv"):
                continue
            sub = clean[k]
            args, opts_done = [], False
            for t in clean[k + 1:]:
                if not opts_done and t == "--":
                    opts_done = True
                    continue
                if not opts_done and t.startswith("-"):
                    continue
                args.append(t)
            args = [a[2:] if a.startswith("./") else a for a in args]
            for j, a in enumerate(args):
                partner, role = "", ""
                if sub == "mv" and len(args) >= 2:
                    if j == len(args) - 1:
                        role, partner = "dst", (args[0] if len(args) == 2 else "")
                    else:
                        role = "src"
                        partner = args[-1] if len(args) == 2 else \
                            args[-1].rstrip("/") + "/" + posixpath.basename(a.rstrip("/"))
                out.append((a, sub, idx, partner, role))
    return out


# --------------------------------------------------------------------------- parser

def _code_paths(text: str) -> List[str]:
    return [c.strip() for k, c, _ in scan_chunks(text) if k == "code" and looks_like_path(c)]


def parse_patch(part: str) -> dict:
    """'Task 9 · `a.py`, `b.py` · record `x`' -> task 9, paths [a.py, b.py], note 'record `x`'."""
    m = re.search(r"(?:\bTasks?[ \t]+|#)(\d+)", part) or re.search(r"\b(\d+)\b", re.sub(r"`[^`]*`", " ", part))
    bits = [b.strip() for b in split_outside_code(part, "·")]
    rest = bits[1:]
    note, path_bits = "", []
    if len(rest) >= 2:
        path_bits, note = rest[:-1], rest[-1]
    elif len(rest) == 1:
        leftover = re.sub(r"(?:\s|,|;|&|\band\b)+", "", re.sub(r"`[^`]*`", "", rest[0]))
        if _code_paths(rest[0]) and not leftover:
            path_bits = rest
        else:
            note = rest[0]
    paths = [p for b in path_bits for p in _code_paths(b)] or _code_paths(part)[:1]
    return {"task": int(m.group(1)) if m else None, "path": paths[0] if paths else "",
            "paths": paths, "note": note, "text": part}


def task_refs(text: str) -> List[int]:
    """Task numbers a fragment names outside code spans: 'Task 1', 'Tasks 5–6', 'Tasks 2, 3 and 7'."""
    plain = re.sub(r"`[^`]*`", " ", text)
    out: List[int] = []
    for m in re.finditer(r"\bTasks?[ \t]+(\d+(?:[ \t]*(?:,|and|&|or|to|[-–—])[ \t]*(?:Tasks?[ \t]+)?\d+)*)",
                         plain):
        seq = m.group(1)
        nums = [int(x) for x in re.findall(r"\d+", seq)]
        for rng in re.finditer(r"(\d+)[ \t]*(?:to|[-–—])[ \t]*(?:Tasks?[ \t]+)?(\d+)", seq):
            a, b = int(rng.group(1)), int(rng.group(2))
            if a < b <= a + 50:
                nums += list(range(a + 1, b))
        for x in sorted(set(nums)):
            if x not in out:
                out.append(x)
    return out


def _default_display_path(path: str) -> str:
    ap = os.path.abspath(path)
    d = os.path.dirname(ap)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return os.path.relpath(ap, d)
        parent = os.path.dirname(d)
        if parent == d:
            return path
        d = parent


def git_root(path: str) -> Optional[str]:
    """The folder holding the .git of the repository ``path`` sits in, or None."""
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


RE_PLAN_SUFFIX = re.compile(r"[\s:\-\u2014\u2013]*(?:\bImplementation\s+)?\bPlan\s*$", re.I)


def plain_text(s: str) -> str:
    """Markdown inline text as plain text: links keep their label; code ticks and bold marks go."""
    s = re.sub(r"\[([^\]\n]+)\]\([^)\s]+\)", r"\1", s)
    return re.sub(r"\s+", " ", s.replace("`", "").replace("**", "")).strip()


def short_title(h1: str) -> str:
    """The <title>: a name, not a summary. Plain text, cut at the first ' — ' / ' – ' / ': '
    (what follows is an explainer), minus a trailing '(Implementation) Plan'."""
    t = plain_text(h1)
    t = re.split(r"[ \t]+[\u2014\u2013][ \t]+|:[ \t]+", t, maxsplit=1)[0]
    return RE_PLAN_SUFFIX.sub("", t).strip() or plain_text(h1)


LEAK_LABEL = "heading after the first task is sent with this task's text (task_brief)"


def _paragraph_line(s: str) -> bool:
    """Could this line be the text of a setext heading (a plain paragraph line)?"""
    if not s.strip() or _indent(s.expandtabs(4)) >= 4:
        return False
    return not (RE_HEADING.match(s) or RE_LIST_ITEM.match(s) or RE_HR.match(s) or RE_MD_QUOTE.match(s)
                or s.lstrip().startswith("|") or s.lstrip().startswith("```") or s.lstrip().startswith("~~~"))


def md_code_mask(lines: List[str]) -> List[bool]:
    """True for every line inside a markdown fenced code block (fence lines included).

    Unlike task_brief's toggle, a ```` block holding ``` blocks is one block."""
    mask = [False] * len(lines)
    cur = None
    for i, line in enumerate(lines):
        if cur is None:
            fo = _fence_open(line)
            if fo:
                cur = fo
                mask[i] = True
        else:
            mask[i] = True
            if _fence_close(line, cur[1], cur[2]):
                cur = None
    return mask


def parse_plan(text: str, path: str = "PLAN.md", display_path: Optional[str] = None,
               repo_root: Optional[str] = None) -> Plan:
    """Parse and lint a plan. ``repo_root`` lets bare names such as ``CLAUDE.md`` resolve
    to files that exist at the root of the repository the plan belongs to."""
    lines = split_lines(text)
    clean = [l[:-1] if l.endswith("\r") else l for l in lines]
    if clean and clean[0].startswith("\ufeff"):
        clean[0] = clean[0][1:]
    n = len(lines)
    plan = Plan(path=path, display_path=display_path or path, text=text, lines=lines)
    plan.sha8 = plan_sha8(text)
    flags: List[Flag] = []

    # --- fence state exactly as task_brief sees it
    infence, st = [], False
    for l in lines:
        if l.startswith("```"):
            st = not st
        infence.append(st)
    fence_line = [l.startswith("```") for l in lines]
    outside = [not infence[i] and not fence_line[i] for i in range(n)]
    tilde_in, tst = [False] * n, False
    for i in range(n):
        if outside[i] and RE_TILDE.match(clean[i]):
            if not tst:
                flags.append(Flag("tilde-fence", "tilde fence", i + 1, clean[i].strip()))
            tst = not tst
            tilde_in[i] = True
            continue
        tilde_in[i] = tst

    heads = [i for i in range(n) if not infence[i] and RE_TASK_HEADING.match(lines[i])]
    first_task = heads[0] if heads else n

    # --- tasks: one per distinct number, text = task_brief's output for that number
    keys: List[str] = []
    for i in heads:
        k = RE_TASK_KEY.match(lines[i]).group(1)
        if k not in keys:
            keys.append(k)
    owner: List[Optional[Task]] = [None] * n
    for k in keys:
        idxs = brief_indices(lines, k)
        m = RE_TASK_PARTS.match(clean[idxs[0]])
        name = re.sub(r"[ \t]+#+$", "", m.group(4)).strip() if m else ""
        # 'Task 3 (OPTIONAL): add x' -> 'add x (OPTIONAL)', so 'Task 3: …' reads as a name
        qm = re.match(r"^(\([^()]*\))[ \t]*(?::|[-—–][ \t])[ \t]*(\S.*)$", name)
        if qm:
            name = "%s %s" % (qm.group(2), qm.group(1))
        t = Task(key=k, n=int(k), name=name, heading_line=idxs[0], idxs=idxs)
        plan.tasks.append(t)
        for i in idxs:
            owner[i] = t

    # --- header region
    hdr_heads: List[Tuple[int, int, str]] = []
    for i in range(first_task):
        if not outside[i] or tilde_in[i]:
            continue
        m = RE_HEADING.match(clean[i])
        if m:
            lvl, txt = len(m.group(1)), heading_text(m)
            if lvl == 1 and not plan.h1:
                plan.h1 = txt
            hdr_heads.append((i, lvl, txt))
            continue
        if RE_HR.match(clean[i]):
            hdr_heads.append((i, 0, ""))
            continue
        m = RE_BOLD_FIELD.match(clean[i])
        if m and m.group(1).strip().lower() in HEADER_FIELDS:
            plan.fields.setdefault(m.group(1).strip().lower(), m.group(2).strip())
    sec_ranges: Dict[str, Tuple[int, int, int]] = {}
    for k, (i, lvl, txt) in enumerate(hdr_heads):
        if lvl != 2:
            continue
        j = first_task
        for (i2, lvl2, _) in hdr_heads[k + 1:]:
            if lvl2 <= 2:
                j = i2
                break
        sec_ranges.setdefault(txt.strip().lower(), (i, i + 1, j))
    t0 = plan.h1 or os.path.splitext(os.path.basename(path))[0]
    plan.heading = RE_PLAN_SUFFIX.sub("", t0).strip() or t0
    plan.title = short_title(t0)

    # --- Plan View
    if "plan view" in sec_ranges:
        plan.plan_view = True
        _, a, b = sec_ranges["plan view"]
        subs: List[Tuple[str, int, int]] = []
        sub_heads = [(i, lvl, txt) for (i, lvl, txt) in hdr_heads if a <= i < b and lvl >= 3]
        for k, (i, lvl, txt) in enumerate(sub_heads):
            j = b
            for (i2, lvl2, _) in sub_heads[k + 1:]:
                if lvl2 <= lvl:
                    j = i2
                    break
            subs.append((txt.strip().lower(), i + 1, j))
        for name, sa, sb in subs:
            if name in ("architecture", "workflow"):
                found: List[Diagram] = []
                i = sa
                while i < sb:
                    if fence_line[i] and infence[i] and lines[i][3:].strip().lower().startswith("mermaid"):
                        j = i + 1
                        while j < n and not lines[j].startswith("```"):
                            j += 1
                        if j == n or clean[j][3:].strip().strip("`"):
                            # no bare ``` before the end or before the next ```lang block: the text below
                            # (Decisions, tasks) becomes diagram source, and task_brief's fence toggle
                            # runs one step out of phase for the rest of the file
                            flags.append(Flag("unclosed-fence", "mermaid fence never closed",
                                              i + 1, clean[i].strip(), scope="plan view"))
                            break
                        cap = ""
                        c = i - 1
                        while c >= sa and not clean[c].strip():
                            c -= 1
                        if c >= sa and outside[c] and not RE_HEADING.match(clean[c]) \
                                and not RE_LIST_ITEM.match(clean[c]):
                            cap = clean[c].strip()
                        found.append(Diagram(name, cap, cap, "\n".join(clean[i + 1:j]), i))
                        i = j + 1
                        continue
                    i += 1
                for d in found:
                    if name == "architecture":
                        m = re.match(r"^(before|after)\b\s*(?:·|:|-|\u2014|\u2013)?\s*(.*)$", d.caption, re.I)
                        if m:
                            d.claim = m.group(2).strip()
                plan.diagrams.extend(found)

    # --- per-task parse
    group_id = 0
    for t in plan.tasks:
        in_block = block_seen = False
        shell_code: List[Tuple[int, str]] = []
        cur_lang: Optional[str] = None
        for i in t.idxs:
            line = clean[i]
            if fence_line[i]:
                if infence[i]:
                    cur_lang = line[3:].lstrip("`").strip().split(" ")[0].lower() if line[3:].strip() else ""
                    shell_code = []
                else:
                    if cur_lang is not None and cur_lang in SHELL_LANGS:
                        for p, sub, li, partner, role in git_paths_in(shell_code):
                            t.git.append(GitPath(p, sub, li, t.n, partner, role))
                    cur_lang = None
                in_block = False
                continue
            if infence[i]:
                shell_code.append((i, line))
                m = RE_TEST_DEF.match(line)
                if m:
                    t.tests.append(m.group(1))
                continue
            if i == t.heading_line:
                continue
            m = RE_BOLD_FIELD.match(line)
            if m and m.group(1).strip().lower() in TASK_FIELDS:
                key = TASK_FIELDS[m.group(1).strip().lower()]
                if key not in t.field_lines:
                    t.field_lines[key] = i
                    val = m.group(2).strip()
                    if key == "why":
                        t.why = val
                    elif key == "depends_on":
                        t.depends_raw = val
                    elif key == "patches":
                        t.patches_raw = val
                    else:
                        t.behavior_changes = [b for b in split_outside_code(val)
                                              if not re.fullmatch(r"(?:none|n/?a|-)\.?", b, re.I)]
                in_block = False
                continue
            m = RE_FILES_LABEL.match(line)
            if m:
                in_block = True
                rest = m.group(1).strip()
                block_seen = bool(rest)
                if rest:
                    group_id += 1
                    _parse_inline_files(t, rest, i, group_id, flags, clean[i])
                continue
            mk = RE_KIND_LINE.match(line)
            if mk:
                group_id += 1
                block_seen = True
                _parse_kind_line(t, mk.group(1), mk.group(2), i, group_id, flags, clean[i])
                continue
            if in_block:
                if not line.strip():
                    # a blank line after the first entry ends the block
                    in_block = not block_seen
                    continue
                ml = RE_LABEL_LINE.match(line)
                if ml:
                    # '- Output: `cache/x.json`' is created by the task; '- Reads: ...' is not touched
                    block_seen = True
                    if ml.group(1).lower() not in READ_LABELS:
                        group_id += 1
                        _parse_kind_line(t, ml.group(1), ml.group(2), i, group_id, flags, clean[i])
                    continue
                ml = RE_LIST_ITEM.match(line)
                if ml and not RE_CHECKBOX.match(ml.group(2)):
                    block_seen = True
                    group_id += 1
                    _parse_inline_files(t, ml.group(2), i, group_id, flags, clean[i])
                    continue
                in_block = False
        if cur_lang is not None and cur_lang in SHELL_LANGS and shell_code:
            for p, sub, li, partner, role in git_paths_in(shell_code):
                t.git.append(GitPath(p, sub, li, t.n, partner, role))

        # Depends on / Patches
        if t.depends_raw is not None:
            v = re.sub(r"`[^`]*`|\([^)]*\)", " ", t.depends_raw)
            if not re.fullmatch(r"\s*(?:none|n/?a|nothing|-|\u2014|\u2013)?\s*\.?\s*", v, re.I):
                t.depends_on = list(dict.fromkeys(int(x) for x in re.findall(r"\b(\d+)\b", v)))
        if t.patches_raw is not None:
            for part in split_outside_code(t.patches_raw):
                if re.fullmatch(r"(?:none|n/?a|-)\.?", part.strip(), re.I):
                    continue
                t.patches.append(parse_patch(part))

    # --- **Tests:** list and **Done when:** line (the first of each per task); **Interfaces:** lines
    for t in plan.tasks:
        _parse_tests_and_done(t, clean, outside)
        _parse_interfaces(t, clean, outside)

    # --- lint: task numbering and leaked headings
    seen_plain: set = set()
    prev: Optional[int] = None
    for i in heads:
        m = RE_TASK_PARTS.match(clean[i])
        key, suffix = m.group(2), m.group(3)
        tnum = int(key)
        if suffix not in ("", ".") or (len(key) > 1 and key.startswith("0")):
            flags.append(Flag("task-number",
                              "task number not a plain integer (task_brief extracts it as part of Task %s)" % key,
                              i + 1, clean[i].strip(), tnum))
            continue
        if tnum in seen_plain:
            flags.append(Flag("task-number", "duplicate task number", i + 1, clean[i].strip(), tnum))
            continue
        if prev is not None and tnum < prev:
            flags.append(Flag("task-number", "task number out of order (after Task %d)" % prev,
                              i + 1, clean[i].strip(), tnum))
        elif prev is not None and tnum > prev + 1:
            flags.append(Flag("task-number", "task number skips (after Task %d)" % prev,
                              i + 1, clean[i].strip(), tnum))
        seen_plain.add(tnum)
        # an out-of-order number does not reset the sequence (1, 2, 3, 0, 4: only 0 is flagged)
        prev = tnum if prev is None else max(prev, tnum)
    # a heading is a heading only outside every markdown code block, including the
    # nested ```` blocks whose inner ``` lines toggle task_brief's fence flag
    md_code = md_code_mask(clean)
    head_set = set(heads)
    cur_level = 0
    for i in range(first_task, n):
        if i in head_set:
            cur_level = len(RE_TASK_PARTS.match(clean[i]).group(1))
            continue
        if not outside[i] or tilde_in[i] or md_code[i]:
            continue
        m = RE_HEADING.match(clean[i])
        if m and len(m.group(1)) <= cur_level:
            flags.append(Flag("leaked-heading", LEAK_LABEL, i + 1, clean[i].strip(), owner[i].n if owner[i] else None))
        elif not m and i + 1 < n and outside[i + 1] and not md_code[i + 1] and not tilde_in[i + 1] \
                and RE_SETEXT.match(clean[i + 1]) and _paragraph_line(clean[i]):
            # 'Self-review' over a line of '===' (level 1) or '---' (level 2) is a heading too
            if (1 if "=" in clean[i + 1] else 2) <= cur_level:
                flags.append(Flag("leaked-heading", LEAK_LABEL, i + 1, clean[i].strip(),
                                  owner[i].n if owner[i] else None))

    # --- lint: task headings task_brief never sees
    opened = -1
    for i in range(n):
        if fence_line[i]:
            if infence[i]:
                opened = i
            continue
        if infence[i] and RE_TASK_HEADING.match(lines[i]):
            # a fence left open (or a ``` line inside code flipping the toggle) hides the task
            flags.append(Flag("hidden-task", "task heading inside a code fence opened at L%d (task_brief skips it)"
                              % (opened + 1), i + 1, clean[i].strip(), owner[i].n if owner[i] else None))
        elif outside[i] and not tilde_in[i] and not md_code[i] and RE_INDENTED_TASK.match(clean[i]):
            flags.append(Flag("hidden-task", "indented task heading (task_brief skips it)", i + 1,
                              clean[i].strip(), owner[i].n if owner[i] else None))

    # --- placeholders (the renderer reports them as errors): `<ALL_CAPS>` anywhere except in code
    # comments ('# .../<Animal>/<SITE>/'), in a fence or an inline code span; stand-in words outside
    # code fences and code spans
    holders: List[Flag] = []
    for i in range(n):
        hits = []
        spans = [] if (infence[i] or md_code[i]) else list(RE_CODE_SPAN.finditer(clean[i]))
        for m in RE_PLACEHOLDER.finditer(clean[i]):
            if (infence[i] or md_code[i]) and RE_COMMENT_MARK.search(clean[i][:m.start()]):
                continue
            sp = next((s for s in spans if s.start(2) <= m.start() < s.end(2)), None)
            if sp is not None and RE_COMMENT_MARK.search(clean[i][sp.start(2):m.start()]):
                continue
            hits.append((m.start(), m.group(0)))
        if outside[i] and not tilde_in[i] and not md_code[i]:
            prose = RE_CODE_SPAN.sub(lambda mm: " " * len(mm.group(0)), clean[i])
            hits += [(m.start(), m.group(0)) for m in RE_PLACEHOLDER_WORD.finditer(prose)]
        for _, txt in sorted(hits):
            holders.append(Flag("placeholder", "placeholder", i + 1, txt, owner[i].n if owner[i] else None))
    plan.placeholders = holders

    # plan order of each task number (diagram, Why, Depends on and Patches rules live in the renderer)
    pos = {t.n: k for k, t in enumerate(plan.tasks)}

    # --- paths: resolve, check git coverage, build rows
    file_paths = [f.path for t in plan.tasks for f in t.files]
    git_all = [g.path for t in plan.tasks for g in t.git]
    mentioned = []
    for i in range(n):
        if outside[i]:
            for kind, content, _ in scan_chunks(clean[i]):
                if kind == "code" and "/" in content and looks_like_path(content):
                    mentioned.extend(q for q in expand_braces(split_suffix(content.strip())[0])
                                     if not re.search(r"[<>{}]", q))
        elif fence_line[i] and infence[i] and i + 1 < n and not fence_line[i + 1]:
            m = RE_PATH_COMMENT.match(clean[i + 1])
            if m and "/" in m.group(1):
                mentioned.append(m.group(1))
    resolver = PathResolver(file_paths, git_all, mentioned, repo_root)
    for t in plan.tasks:
        last_group, sib = None, []
        for f in t.files:
            if f.group != last_group:
                last_group, sib = f.group, []
            f.status, f.final = resolver.resolve(f.path, list(reversed(sib)))
            if f.status in ("full", "resolved"):
                sib.append(posixpath.dirname(f.final.rstrip("/")))
            if f.status == "unresolved":
                flags.append(Flag("unresolved-path", "unresolved path", f.line + 1, f.raw, t.n))
    all_finals = {f.final.rstrip("/") for t in plan.tasks for f in t.files if f.status in ("full", "resolved")}
    for t in plan.tasks:
        finals = {f.final.rstrip("/") for f in t.files}
        dirs = {f.final.rstrip("/") for f in t.files if f.final.endswith("/")}
        for g in t.git:
            gp = norm_path(g.path).rstrip("/")
            if g.cmd == "add" and not has_glob(gp) and not is_outside(gp) and (
                    gp in (".", "") or g.path.endswith("/") or any(f.startswith(gp + "/") for f in all_finals)
                    or bool(repo_root and os.path.isdir(os.path.join(repo_root, gp)))):
                # a folder stages every file in it, including unrelated uncommitted work
                flags.append(Flag("git-folder", "git add stages a whole folder, not explicit paths",
                                  g.line + 1, g.path, t.n))
                continue            # one flag per path: the folder flag says more than 'not in Files'
            if not _covered(g.path, finals, dirs):
                flags.append(Flag("git-path", "git %s path not in this task's Files" % g.cmd,
                                  g.line + 1, g.path, t.n))
    if plan.plan_view:
        # a task that lists a file an earlier task listed names that task in Patches
        listed: Dict[str, List[int]] = {}
        for t in plan.tasks:
            named = {p["task"] for p in t.patches}
            missing: Dict[int, List[str]] = {}
            keys = []
            for f in t.files:
                key = f.final.rstrip("/")
                if not key or f.status == "unresolved" or key in keys:
                    continue
                keys.append(key)
                # only the latest earlier task that listed the file: it holds the text this task edits
                earlier = [u for u in listed.get(key, []) if u != t.n]
                if earlier and earlier[-1] not in named and key not in missing.setdefault(earlier[-1], []):
                    missing[earlier[-1]].append(key)
            for key in keys:
                if t.n not in listed.setdefault(key, []):
                    listed[key].append(t.n)
            pl = t.field_lines.get("patches", t.field_lines.get("depends_on", t.heading_line)) + 1
            for u in sorted(missing, key=lambda x: pos.get(x, 0)):
                if missing[u]:
                    flags.append(Flag("patches-missing", "Patches does not name Task %d, which also lists this file" % u,
                                      pl, ", ".join(missing[u]), t.n))
    plan.rows = _build_rows(plan)

    # --- lint: code-heavy tasks (code lines = lines inside markdown code blocks, fences excluded)
    body = code_body_mask(clean)
    for t in plan.tasks:
        t.code_lines = sum(1 for i in t.idxs if body[i])
        total = len(t.idxs)
        if t.code_lines > CODE_HEAVY_LINES or 2 * t.code_lines > total:
            flags.append(Flag("code-heavy", "fenced code over %d lines or half the task" % CODE_HEAVY_LINES,
                              t.heading_line + 1, "%d of %d lines are code" % (t.code_lines, total), t.n))

    # --- task graph
    nodes = [t.n for t in plan.tasks]
    dep_edges = set()
    for t in plan.tasks:
        for d in t.depends_on:
            if d in pos and pos[d] < pos[t.n]:
                dep_edges.add((d, t.n))
    uniq_nodes = list(dict.fromkeys(nodes))
    plan.graph_edges = transitive_reduction(uniq_nodes, dep_edges)
    plan.chain = longest_chain(uniq_nodes, plan.graph_edges)

    # --- finish flags: tie each to the task whose text holds its line
    by_n = plan.task_by_n
    for f in flags:
        if f.task is None and f.scope != "plan view" and 0 <= f.line - 1 < n and owner[f.line - 1] is not None:
            f.task = owner[f.line - 1].n
        if f.task is not None:
            f.task_name = by_n[f.task].name if f.task in by_n else ""
        elif f.scope != "plan view":
            f.scope = "header" if f.line - 1 < first_task else "plan"
    flags.sort(key=lambda f: (f.line, f.rule, f.text))
    plan.flags = flags
    plan.counts = {"tasks": len(plan.tasks), "files": len(plan.rows),
                   "tests": sum(len(t.distinct_tests) for t in plan.tasks), "flags": len(flags)}
    return plan


def _parse_tests_and_done(t: Task, clean: List[str], outside: List[bool]) -> None:
    """The task's first ``**Tests:**`` line with the list items under it, and its first
    ``**Done when:**`` line. The list runs over blank lines and indented continuations and ends
    at a fence, a heading, another bold field or any other unindented text."""
    idxs = [i for i in t.idxs if i != t.heading_line]
    k = 0
    while k < len(idxs):
        i = idxs[k]
        k += 1
        if not outside[i]:
            continue
        m = RE_BOLD_FIELD.match(clean[i])
        if not m:
            continue
        name, val = m.group(1).strip().lower(), m.group(2).strip()
        if name == "done when" and t.done_when is None:
            t.done_when = val
            t.field_lines["done_when"] = i
        elif name == "tests" and t.tests_field is None:
            t.tests_field = val
            t.field_lines["tests"] = i
            items: List[List] = [[val, i, val]] if val else []
            while k < len(idxs):
                j = idxs[k]
                line = clean[j]
                if not outside[j]:
                    break
                if not line.strip():
                    k += 1
                    continue
                li = RE_LIST_ITEM.match(line)
                if li and len(li.group(1).expandtabs(4)) < 2:
                    items.append([li.group(2).strip(), j, li.group(2).strip()])
                elif items and line[:1] in " \t":
                    items[-1][2] += " " + line.strip()     # a sub-bullet or continuation of the item above
                else:
                    break
                k += 1
            t.test_items = [(x[0], x[1]) for x in items]
            t.test_full = [x[2] for x in items]
            for x, _ in t.test_items:
                mt = RE_TEST_ITEM.match(x)
                if mt and mt.group(1) not in t.test_names:
                    t.test_names.append(mt.group(1))


def _parse_interfaces(t: Task, clean: List[str], outside: List[bool]) -> None:
    """The ``- Produces: sig`` and ``- Consumes: sig (Task N)`` lines under the task's first
    ``**Interfaces:**`` line, up to the next bold field, heading or fence."""
    idxs = [i for i in t.idxs if i != t.heading_line]
    k = 0
    while k < len(idxs) and not (outside[idxs[k]] and re.match(r"^\*\*Interfaces:?\*\*:?", clean[idxs[k]])):
        k += 1
    for i in idxs[k + 1:]:
        line = clean[i]
        if not outside[i] or RE_BOLD_FIELD.match(line) or RE_HEADING.match(line):
            break
        m = RE_INTERFACE.match(line)
        if not m:
            continue
        kind, sig = m.group(1).lower(), m.group(2)
        n = None
        if kind == "consumes":
            mt = RE_CONSUMES_TASK.match(sig)
            if mt:
                sig, n = mt.group(1), int(mt.group(2))
        t.interfaces.append((kind, sig.strip(), n, i))


def code_body_mask(lines: List[str]) -> List[bool]:
    """True for every line inside a markdown fenced code block, the fence lines excluded."""
    mask = [False] * len(lines)
    cur = None
    for i, line in enumerate(lines):
        if cur is None:
            cur = _fence_open(line)
        elif _fence_close(line, cur[1], cur[2]):
            cur = None
        else:
            mask[i] = True
    return mask


def _add_files(t: Task, spans: List[Tuple[str, str]], i: int, group: int) -> int:
    for raw, kind in spans:
        p, suffix = split_suffix(raw.strip())
        for q in expand_braces(p):
            t.files.append(FileEntry(raw=raw.strip(), path=norm_path(q), suffix=suffix, kind=kind,
                                     line=i, task=t.n, group=group))
    return len(spans)


def _declares_none(text: str) -> bool:
    """'none (runtime only)', 'No code changes.', 'covered by `test_x` (Task 1)': no file named."""
    if not RE_NONE_ENTRY.match(text):
        return False
    return not any(k == "code" and d == 0 and looks_like_path(c) for k, c, d in scan_chunks(text))


def _parse_kind_line(t: Task, label: str, rest: str, i: int, group: int, flags, line: str) -> None:
    kind = KIND_WORDS.get(label.lower()) or OUTPUT_LABELS.get(label.lower(), "?")
    chunks = scan_chunks(rest)
    spans = [(c, kind) for (k, c, d) in chunks if k == "code" and d == 0 and looks_like_path(c)]
    if not spans:
        # 'Modify: memory (`~/.claude/.../memory/`)': the only path is in parentheses
        spans = [(c, kind) for (k, c, d) in chunks if k == "code" and looks_like_path(c)]
    if not any(k == "code" for k, _, _ in chunks):
        bare = re.sub(r"\([^)]*\)", " ", rest)
        spans = [(tok.rstrip(".,;:"), kind) for tok in re.split(r"[\s,;]+", bare)
                 if looks_like_path(tok.rstrip(".,;:"))]
    if not spans:
        if _declares_none(rest):
            return
        flags.append(Flag("files-entry", "Files entry without a path", i + 1, line.strip(), t.n))
        return
    _add_files(t, spans, i, group)


def _parse_inline_files(t: Task, text: str, i: int, group: int, flags: List[Flag], line: str) -> int:
    """'**Files:** Create `a.py`, modify `b.py`' and '- `a.py` (new)' forms."""
    if re.fullmatch(r"[\s(]*(?:none|n/?a|nothing|-|—)[\s).]*", text, re.I) or _declares_none(text):
        return 0
    chunks = scan_chunks(text)
    cur: Optional[str] = None
    spans: List[Tuple[str, str]] = []
    unknown = []
    for idx, (k, c, d) in enumerate(chunks):
        if k == "text" and d == 0:
            for w in re.findall(r"[A-Za-z]+", c):
                if w.lower() in KIND_WORDS:
                    cur = KIND_WORDS[w.lower()]
        elif k == "code" and d == 0 and looks_like_path(c):
            kind = cur
            if kind is None:
                for k2, c2, d2 in chunks[idx + 1:]:
                    if d2 == 0 and k2 == "code":
                        break
                    if d2 > 0 and k2 == "text":
                        ws = [KIND_WORDS[w.lower()] for w in re.findall(r"[A-Za-z]+", c2)
                              if w.lower() in KIND_WORDS]
                        if ws:
                            kind = ws[0]
                            break
            if kind is None:
                unknown.append(c)
            spans.append((c, kind or "?"))
    if not spans:
        flags.append(Flag("files-entry", "unparsed Files entry", i + 1, line.strip(), t.n))
    for c in unknown:
        flags.append(Flag("files-entry", "Files entry without a kind", i + 1, c, t.n))
    return _add_files(t, spans, i, group)


def _covered(g: str, finals: set, dirs: set) -> bool:
    """Is git path ``g`` one of this task's Files entries (or under / over one of them)?

    A relative git path also counts when it is the tail of an entry, as when the fence
    first changes into another folder (``cd ~/.claude && git add skills/x/SKILL.md``)."""
    gp = g.rstrip("/")
    if gp in ("", "."):
        return False
    if has_glob(gp):
        pat = gp if is_outside(gp) else "*/" + gp
        return any(fnmatch.fnmatchcase(f, gp) or fnmatch.fnmatchcase(f, pat) for f in finals)
    if gp in finals or any(f.startswith(gp + "/") for f in finals):
        return True
    if any(gp.startswith(d + "/") for d in dirs):
        return True
    # a template entry ('<figpath>/METHODS.md', 'figs/{cellid}.png') covers the paths it stands for
    for f in finals:
        if RE_BRACE.search(f) or RE_ANGLE.search(f):
            pat = RE_ANGLE.sub("*", RE_BRACE.sub("*", f))
            if fnmatch.fnmatchcase(gp, pat) or fnmatch.fnmatchcase(gp, "*/" + pat):
                return True
    if is_outside(gp):
        return False
    return any(("/" + f).endswith("/" + gp) or ("/" + gp + "/") in ("/" + f) for f in finals)


def _build_rows(plan: Plan) -> List[Row]:
    rows: Dict[Tuple[str, str], Row] = {}
    known = set()
    for t in plan.tasks:
        for f in t.files:
            known.add(f.final.rstrip("/"))

    def get(path: str, status: str, is_dir: bool) -> Row:
        status = "tree" if status in ("full", "resolved") else status
        key = (status, path.rstrip("/") if path != "/" else path)
        if key not in rows:
            rows[key] = Row(path=key[1], is_dir=is_dir, status=status)
        r = rows[key]
        r.is_dir = r.is_dir or is_dir
        return r

    for t in plan.tasks:
        for f in t.files:
            r = get(f.final, f.status, f.final.endswith("/"))
            if f.kind in KIND_ORDER and f.kind not in r.kinds:
                r.kinds.append(f.kind)
            if t.n not in r.tasks:
                r.tasks.append(t.n)
            tk = r.task_kinds.setdefault(t.n, [])
            if f.kind not in tk:
                tk.append(f.kind)
        for g in t.git:
            p = norm_path(g.path)
            if has_glob(p) or p in (".", ""):
                continue
            bare = p.rstrip("/")
            if p.endswith("/") or any(k.startswith(bare + "/") for k in known):
                continue
            status = "outside" if is_outside(p) else "full"
            if bare not in known and status == "full":
                # git add run from another folder: the tail of this task's own entry
                tails = [f for f in t.files if ("/" + f.final.rstrip("/")).endswith("/" + bare)
                         or ("/" + bare + "/") in ("/" + f.final.rstrip("/"))]
                if tails:
                    f0 = tails[0]
                    if ("/" + f0.final.rstrip("/")).endswith("/" + bare):
                        p, status = f0.final.rstrip("/"), f0.status
                    else:
                        continue
            r = get(p, status, False)
            if g.cmd == "mv" and "R" not in r.kinds:
                r.kinds.append("R")
            if g.cmd == "mv" and g.partner:
                mv = ("→" if g.role == "src" else "←", norm_path(g.partner))
                if mv not in r.moves:
                    r.moves.append(mv)
            if t.n not in r.tasks:
                r.tasks.append(t.n)
            tk = r.task_kinds.setdefault(t.n, [])
            if ("R" if g.cmd == "mv" else "git add") not in tk:
                tk.append("R" if g.cmd == "mv" else "git add")
    for r in rows.values():
        r.kinds.sort(key=KIND_ORDER.index)
    return list(rows.values())


# --------------------------------------------------------------------------- markdown

RE_MD_FENCE = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
RE_MD_QUOTE = re.compile(r"^[ \t]{0,3}>[ ]?(.*)$")
RE_CHECKBOX = re.compile(r"^\[([ xX])\](?:[ \t]+|$)(.*)$", re.S)
RE_CODE_SPAN = re.compile(r"(`+)(.+?)(?<!`)\1(?!`)", re.S)
RE_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
RE_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
RE_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
RE_EM = re.compile(r"(?<![*\w])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![*\w])")


def md_inline(text: str) -> str:
    text = text.replace("\x00", "")
    stash: List[str] = []

    def keep(s: str) -> str:
        stash.append(s)
        return "\x00%d\x00" % (len(stash) - 1)

    t = RE_CODE_SPAN.sub(lambda m: keep("<code>%s</code>" % esc(m.group(2))), text)
    t = RE_ESCAPED.sub(lambda m: keep(esc(m.group(1))), t)
    t = esc(t)

    def link(m):
        label, url = m.group(1), html.unescape(m.group(2))
        if re.match(r"^(https?://|#)", url):
            ext = ' target="_blank" rel="noopener"' if url.startswith("http") else ""
            return '<a href="%s"%s>%s</a>' % (esc(url), ext, label)
        return '<span class="link" title="%s">%s</span>' % (esc(url), label)

    t = RE_LINK.sub(link, t)
    t = RE_BOLD.sub(r"<strong>\1</strong>", t)
    t = RE_EM.sub(r"<em>\1</em>", t)
    for _ in range(3):
        t = re.sub("\x00(\\d+)\x00", lambda m: stash[int(m.group(1))], t)
    return t


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _fence_open(line: str):
    m = RE_MD_FENCE.match(line)
    if not m:
        return None
    fence, info = m.group(2), m.group(3)
    if fence[0] == "`" and "`" in info:
        return None
    return len(m.group(1)), fence[0], len(fence), info.strip()


def _fence_close(line: str, ch: str, flen: int) -> bool:
    s = line.strip()
    return len(s) >= flen and set(s) == {ch}


# --------------------------------------------------------------------------- plan summary

RE_TRAILING_TASKS = re.compile(r"[ \t]*·[ \t]*Tasks?[ \t]+\d+(?:[ \t]*(?:,|and|&|or|to|[-–—])[ \t]*(?:Tasks?[ \t]+)?\d+)*[ \t]*$")


def plan_description(plan: Plan) -> str:
    """One sentence for the gallery card: the Goal's first sentence, plain text, at most 1000 chars."""
    goal = plain_text(plan.fields.get("goal", ""))
    m = re.search(r"(?<=[.!?])\s+(?=[A-Z`\"'(])", goal)
    s = goal[:m.start()] if m else goal
    return s if len(s) <= 1000 else s[:999].rstrip() + "…"
