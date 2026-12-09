#!/usr/bin/env python3
"""Render an implementation plan (.md with a ``## Plan View`` block) as a visual-first review
page (a claude.ai Artifact HTML fragment) plus a JSON sidecar, and lint the Plan View against the
hard text limits.

Usage:
    render_plan.py PLAN [--lint] [--out PAGE.html] [--json SIDE.json] [--display-path P] [--repo-root DIR]
                   [--base REV] [--progress FILE]

``--base REV`` reads the repository as it stood at REV (the commit the plan starts from), so a
file the plan commits is counted and drawn as new or changed by fact, not by its Files kind.

``--progress FILE`` reads a run's progress JSONL (one event per line; a task's latest event sets
its state, and a key it leaves out keeps its earlier value) and overlays it: a progress line and
bar under the tiles, ``k/n done`` per phase, a state row per task, and ``progress`` / ``run`` in
the sidecar. Unknown keys are ignored; a malformed line is skipped with one warning on stderr.
Without it, page and sidecar are unchanged.

``--lint`` prints ERRORS (Plan View format rules, every hard text limit, the plan's own checks:
test command, placeholders, interfaces, test expectations, done commands, pinned Review Focus
lines, scope, and agreement with the decisions file the header names; with line numbers, the
offending text and its word count) and, separately, BODY FLAGS (plan_core's plan-body content
flags, informational); every line starts ``L<line> · <rule> · ``. Exit code 1 when any ERROR.

Contracts: SKILL.md (rules, limits, counting), references/plan_format.md (what the author
writes), references/page_design.md (what the page emits). Tasks, files and body flags come from
plan_core.py. Standard library only; Python 3.9+.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, HERE)
import plan_core as core  # noqa: E402

# --------------------------------------------------------------------------- constants

FONT_HREF = ("https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500"
             "&family=IBM+Plex+Sans:wght@400;500;600&display=swap")
MERMAID_SRC = "https://cdn.jsdelivr.net/npm/mermaid@11.17.2/dist/mermaid.min.js"
# ELK lays out subgraph-heavy diagrams far narrower than dagre; loaded by dynamic import() from the
# page script, and the page falls back to dagre if it does not arrive.
ELK_SRC = "https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@0.2.0/dist/mermaid-layout-elk.esm.min.mjs"
ALLOWED_EXTERNAL = (FONT_HREF, MERMAID_SRC, ELK_SRC)

# Token values the page CSS defines (page_design.md). The two literals below appear in emitted
# mermaid classDef / linkStyle lines so the fallback <pre> is valid mermaid; the page script
# swaps them for the live token values before every render (light/dark).
LIGHT_ACCENT = "#0E6A87"
LIGHT_MUTED = "#5A6573"
LIGHT_ACCENT_SOFT = "#DDEEF3"

# Lucide icons (https://lucide.dev), lucide-static@0.460.0, inner SVG markup.
# ISC License. Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part
# of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.
# Permission to use, copy, modify, and/or distribute this software for any purpose with or
# without fee is hereby granted, provided that the above copyright notice and this permission
# notice appear in all copies. THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL
# WARRANTIES WITH REGARD TO THIS SOFTWARE.
ICONS = {
    "git-branch": '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/>'
                  '<circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
    "hand": '<path d="M18 11V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v2"/>'
            '<path d="M10 10.5V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2v8"/>'
            '<path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>',
    "arrow-right-left": '<path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/>',
    "flag": '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/>'
            '<line x1="4" x2="4" y1="22" y2="15"/>',
    "file-plus": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
                 '<path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M9 15h6"/><path d="M12 18v-6"/>',
    "file-pen": '<path d="M12.5 22H18a2 2 0 0 0 2-2V7l-5-5H6a2 2 0 0 0-2 2v9.5"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
                '<path d="M13.378 15.626a1 1 0 1 0-3.004-3.004l-5.01 5.012a2 2 0 0 0-.506.854l-.837 2.87'
                'a.5.5 0 0 0 .62.62l2.87-.837a2 2 0 0 0 .854-.506z"/>',
    "file-x": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
              '<path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="m14.5 12.5-5 5"/><path d="m9.5 12.5 5 5"/>',
    "flask-conical": '<path d="M10 2v7.527a2 2 0 0 1-.211.896L4.72 20.55a1 1 0 0 0 .9 1.45h12.76a1 1 0 0 0 .9-1.45'
                     'l-5.069-10.127A2 2 0 0 1 14 9.527V2"/><path d="M8.5 2h7"/><path d="M7 16h10"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/>'
                '<path d="M3 12A9 3 0 0 0 21 12"/>',
    "layers": '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0'
              'l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/>'
              '<path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
    "list-checks": '<path d="m3 17 2 2 4-4"/><path d="m3 7 2 2 4-4"/><path d="M13 6h8"/><path d="M13 12h8"/>'
                   '<path d="M13 18h8"/>',
    "files": '<path d="M20 7h-3a2 2 0 0 1-2-2V2"/><path d="M9 18a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h7l4 4v10a2 2 0 0 1-2 2Z"/>'
             '<path d="M3 7.6v12.8A1.6 1.6 0 0 0 4.6 22h9.8"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    "circle-help": '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/>'
                   '<path d="M12 17h.01"/>',
    "ban": '<circle cx="12" cy="12" r="10"/><path d="m4.9 4.9 14.2 14.2"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "shield-alert": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1'
                    'c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>'
                    '<path d="M12 8v4"/><path d="M12 16h.01"/>',
}

# Hard text limits (SKILL.md / plan_format.md)
LIM_HEADLINE = 8
LIM_ASKED = 25
LIM_CAPTION = 8
LIM_TITLE = 8
LIM_PHASE = 4
LIM_NODE = 4
LIM_EDGE = 3
LIM_LABEL = 10
LIM_WHY = 10
LIM_BC_SIDE = 6
LIM_INFO = 40
LIM_SENTENCES = 3
LIM_TERM_DEF = 20
PHASES_MIN, PHASES_MAX = 2, 7

VIEW_SECTIONS = {"asked", "phases", "architecture", "workflow", "decisions", "assumptions", "not in this plan",
                 "risks", "operator steps", "terms"}
RULE_TEXT = {
    "tilde-fence": "tilde code fence; only backtick fences",
    "unclosed-fence": "mermaid fence never closed",
    "task-number": "task number not plain, unique and in order",
    "leaked-heading": "heading leaks into a task's brief",
    "hidden-task": "task heading task_brief never sees",
    "unresolved-path": "path matches no file the plan names",
    "git-folder": "git add stages a whole folder",
    "git-path": "committed path missing from the task's Files",
    "patches-missing": "edits an earlier task's file, Patches omits it",
    "files-entry": "Files entry without a path or kind",
    "code-heavy": "fenced code over 40 lines or half the task",
}

RE_CODE_SPAN = core.RE_CODE_SPAN
RE_FIELD = re.compile(r"^\*\*([A-Za-z][A-Za-z ]*?)(?::\*\*|\*\*:)[ \t]*(.*)$")
RE_INFO_LINE = re.compile(r"^\s*%%\s*ⓘ\s*([^:\s]+)\s*:\s*(.*?)\s*$")
RE_INFO_ANY = re.compile(r"^\s*%%\s*ⓘ")
RE_FILE_LINE = re.compile(r"^\s*%%\s*file\s+([^:\s]+)\s*:\s*(.*?)\s*$")
RE_FILE_ANY = re.compile(r"^\s*%%\s*file\b")
RE_FLOW_HEAD = re.compile(r"^\s*(flowchart|graph)\b\s*([A-Za-z]{2})?\s*;?\s*$", re.I)
RE_TASK_TAIL = core.RE_TRAILING_TASKS
# the plan's own checks
# a repo-relative file in a command: at least one folder, an extension; not part of an absolute,
# home or variable path
RE_CMD_FILE = re.compile(r"(?<![\w./$~{}-])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z]\w*)")
RE_TEST_CMD = re.compile(r"\bTest command\b\s*:?\s*(?:\*\*)?\s*:?\s*`([^`\n]+)`", re.I)   # as plan_execute reads it
RE_ITEM_ID = re.compile(r"^([DAN]\d+)[ \t]+(?=\S)")
RE_PIN = re.compile(r"Pinned by `(test_\w+)` in Task (\d+)\.?\s*$")
RE_ONLY = re.compile(r"^[ \t]*[-*+][ \t]+Only[ \t]+(.*?)[ \t]+changes?\.[ \t]*$")
RE_DEFERRED = re.compile(r"·[ \t]*deferred:", re.I)
RE_NO_CHOICE = re.compile(r"\brejected:[ \t]*none\b", re.I)
RE_CMD_HEAD = re.compile(r"^[A-Za-z0-9_./~-]+$")
RE_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
NOT_ARGS = {"==", "!=", "=", "<", ">", "<=", ">=", "is", "in", "and", "or", "not", "+", "-", "*", "/"}
GREP_HEADS = {"grep", "egrep", "fgrep", "rg", "ag", "ack"}
SOURCE_READERS = {"cat", "head", "tail", "sed", "less"}          # piped into a grep: a code-shape check
# options that take the next word as their value (so it is not read as a pattern or a path)
GREP_VALUE_OPTS = {"-A", "-B", "-C", "-m", "-d", "-D", "--max-count", "--context", "--after-context",
                   "--before-context", "--exclude", "--exclude-dir", "--exclude-from", "--label", "--binary-files",
                   "--devices", "--directories"}
RG_VALUE_OPTS = {"-A", "-B", "-C", "-m", "-M", "-j", "-E", "-r", "-T", "--max-count", "--context", "--after-context",
                 "--before-context", "--max-depth", "--maxdepth", "--threads", "--encoding", "--replace", "--type-not",
                 "--iglob", "--ignore-file", "--pre", "--pre-glob", "--type-add", "--max-filesize", "--max-columns",
                 "--sort", "--sortr", "--colors", "--color", "--engine", "--path-separator", "--context-separator"}
AG_VALUE_OPTS = {"-A", "-B", "-C", "-m", "-G", "--after", "--before", "--context", "--max-count", "--ignore",
                 "--ignore-dir", "--depth", "--workers", "--file-search-regex"}
GIT_GREP_VALUE_OPTS = {"-A", "-B", "-C", "-m", "--max-count", "--max-depth", "--threads", "--context",
                       "--after-context", "--before-context"}
RE_REDIRECT = re.compile(r"\d*(?:>>?|<)&?|&>>?")
# after a Done-when command (code spans masked to \x01): its output clause
RE_OUTPUT_CLAUSE = re.compile(r"\b(?:prints|outputs|returns|shows|exits)\b.*?(?:\x01|(?<![A-Za-z_])\d)"
                              r"|\bno output\b|\bprints nothing\b", re.I | re.S)
SOURCE_EXTS = ("py", "pyi", "pyx", "ipynb", "js", "mjs", "cjs", "jsx", "ts", "tsx", "java", "kt", "scala", "c", "h",
               "cc", "cpp", "cxx", "hpp", "go", "rs", "rb", "php", "swift", "cs", "m", "mm", "lua", "jl", "r", "sh",
               "bash", "zsh", "pl", "sql")
RE_SOURCE_FILE = re.compile(r"\.(?:%s)$" % "|".join(SOURCE_EXTS), re.I)
SOURCE_TYPES = set(SOURCE_EXTS) | {"python", "js", "ts", "rust", "ruby", "cpp", "java", "go", "kotlin", "swift",
                                   "csharp", "lua", "julia", "perl", "php", "shell"}
# a decision's state beyond agreed: (top-line marker, the decisions-file phrase, lint rule when hidden)
MARKERS = (("overruled", "overruled by user", "overrule-hidden"),
           ("added", "added by user", "added-hidden"),
           ("default", "default on proceed", "default-hidden"),
           ("inherited", "inherited from repo", "inherited-hidden"))
MARK_PHRASE = {k: p for k, p, _ in MARKERS}
RE_MARKER = re.compile(r"[ \t]*·[ \t]*(%s)(?=[ \t]*(?:·|$))" % "|".join(k for k, _, _ in MARKERS))
ID_SECTIONS = (("decisions", "D", "Decisions"), ("assumptions", "A", "Assumptions"),
               ("not in this plan", "N", "Not in this plan"))
DEC_SECTIONS = {"decided": "D", "decisions": "D", "assumptions": "A", "not in this plan": "N"}
RE_OUTSIDE_PATH = re.compile(r"(?:^|[\s`(\"'])(/(?:auto|home|tmp|data|mnt|scratch|net|srv|var|opt|Users)\b[^\s`]*|~/[^\s`]*)")


# --------------------------------------------------------------------------- counting

def count_words(s: str) -> int:
    """SKILL.md counting, identical to measure_page: whitespace tokens; a backticked
    identifier is 1 word; tokens with no letter or digit (`·` `→` `|` `—`) and `#n` chips are 0."""
    t = RE_CODE_SPAN.sub(" \x01 ", s or "")
    n = 0
    for tok in t.split():
        if "\x01" in tok:
            n += 1
        elif re.fullmatch(r"#\d+", tok):
            continue
        elif any(ch.isalnum() for ch in tok):
            n += 1
    return n


RE_SENTENCE_END = re.compile("([.?!][\"'”’)\\]]*)\\s+(?=[\"'“‘(\\[]?(.))")


def count_sentences(s: str) -> int:
    """Sentences as measure_page splits them: at . ? ! (plus closing quotes/brackets), then
    whitespace, then a capital letter, a digit or a code span."""
    t = re.sub(r"\s+", " ", RE_CODE_SPAN.sub("\x01", s or "")).strip()

    def cut(m):
        c = m.group(2)
        return m.group(1) + "\x02" if (c.isupper() or c.isdigit() or c == "\x01") else m.group(0)

    parts = RE_SENTENCE_END.sub(cut, t).split("\x02")
    return sum(1 for p in parts if any(ch.isalnum() or ch == "\x01" for ch in p))


def esc(s: str) -> str:
    return html.escape(s or "", quote=True)


def vesc(s: str) -> str:
    """Verbatim text for an HTML text node: escaped, CR kept as a character reference
    (a raw CR would be normalised away by the HTML parser)."""
    return html.escape(s, quote=False).replace("\r", "&#13;")


def plain(s: str) -> str:
    return core.plain_text(s or "")


def plural(n: int, one: str, many: str = "") -> str:
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


# --------------------------------------------------------------------------- data model

@dataclass
class Err:
    line: int                  # 1-based
    rule: str
    message: str
    text: str = ""
    words: Optional[int] = None

    def format(self) -> str:
        w = " (%d words)" % self.words if self.words is not None else ""
        return "L%d · %s · %s%s · %s" % (self.line, self.rule, self.message, w, self.text)

    def to_dict(self) -> dict:
        return {"line": self.line, "rule": self.rule, "message": self.message, "text": self.text,
                "words": self.words}


@dataclass
class Item:
    text: str
    line: int                  # 0-based
    subs: List[List] = field(default_factory=list)     # [text, line]
    label: str = ""
    tasks: List[int] = field(default_factory=list)
    id: str = ""              # the decisions-file id written before the label (`D1`, `A1`, `N1`)
    choice: bool = True        # a decision with a real rejected alternative
    markers: List[str] = field(default_factory=list)   # a decision's MARKERS keys (` · overruled`, ` · added`, …)

    @property
    def detail(self) -> str:
        return " ".join(s[0] for s in self.subs)


@dataclass
class Phase:
    name: str
    tasks: List[int]
    line: int
    on_chain: bool = False


@dataclass
class Term:
    term: str
    definition: str
    line: int
    ok: bool = True


@dataclass
class MNode:
    id: str
    label: Optional[str]
    quoted: bool
    line: int                  # 0-based absolute


@dataclass
class MEdge:
    src: str
    dst: str
    label: Optional[str]
    dashed: bool
    invisible: bool
    line: int


@dataclass
class MDiagram:
    d: "core.Diagram"
    block: str                 # architecture | workflow
    side: str                  # before | after | ''
    caption: str               # full caption line
    claim: str                 # caption minus the Before · / After · prefix
    header_ok: bool = True
    parsed: bool = False
    nodes: Dict[str, MNode] = field(default_factory=dict)
    edges: List[MEdge] = field(default_factory=list)
    subgraphs: Dict[str, Tuple[str, int, int]] = field(default_factory=dict)   # id -> (label, line, depth)
    info: Dict[str, Tuple[str, int]] = field(default_factory=dict)       # written `%% ⓘ id: text`
    pointers: Dict[str, Tuple[str, int]] = field(default_factory=dict)   # `%% file id: repo path`
    parent: Dict[str, str] = field(default_factory=dict)                 # node id -> its subgraph id
    problems: List[Err] = field(default_factory=list)
    new: List[str] = field(default_factory=list)       # After node ids the plan creates
    changed: List[str] = field(default_factory=list)   # After node ids the plan edits
    gone: List[str] = field(default_factory=list)      # Before node ids the plan deletes or moves away
    files: Dict[str, str] = field(default_factory=dict)                  # node id -> the one repo path it is
    symbols: Dict[str, str] = field(default_factory=dict)                # node id -> the name `path::name` points at
    file_rows: Dict[str, Optional["core.Row"]] = field(default_factory=dict)   # ... and its Files row, if any
    unresolved: Dict[str, Tuple[str, List[str]]] = field(default_factory=dict)  # id -> (why, candidates)
    tasks: List[int] = field(default_factory=list)     # workflow: the caption's ` · Task N`

    @property
    def node_ids(self) -> List[str]:
        return [k for k in self.nodes if k not in self.subgraphs]

    def label_of(self, nid: str) -> str:
        n = self.nodes.get(nid)
        return (n.label if n and n.label is not None else nid).strip()


@dataclass
class BChange:
    task: int
    text: str
    subject: str
    old: str
    new: str
    line: int
    ok: bool
    breaking: bool = False     # subject written `!subject`: existing callers break


@dataclass
class View:
    present: bool = False
    line: int = 0
    headline: Optional[str] = None
    headline_line: int = 0
    asked: Optional[str] = None            # the `### Asked` text, its lines joined by a space
    asked_line: int = 0
    asked_lines: int = 0
    sections: Dict[str, Tuple[int, int, int]] = field(default_factory=dict)
    phases: List[Phase] = field(default_factory=list)
    diagrams: List[MDiagram] = field(default_factory=list)
    decisions: List[Item] = field(default_factory=list)
    assumptions: List[Item] = field(default_factory=list)
    out_of_scope: List[Item] = field(default_factory=list)     # `### Not in this plan`
    risks: List[Item] = field(default_factory=list)
    steps: List[Item] = field(default_factory=list)
    terms: List[Term] = field(default_factory=list)
    stray: List[Tuple[str, int]] = field(default_factory=list)
    unknown_sections: List[Tuple[str, int]] = field(default_factory=list)


@dataclass
class DecisionsFile:
    """The decisions file the plan header names on its `**Decisions:**` line, as the lint reads it."""
    ref: str                          # the path as written
    header_line: int                  # 0-based line of the `**Decisions:**` field in the plan
    path: Optional[str] = None        # the file found (repo root first, then the plan folder), or None
    asked: Optional[str] = None       # its `**Asked:**` text
    items: Dict[str, List[Tuple[str, str]]] = field(default_factory=dict)   # section -> [(id, text)]
    open: List[str] = field(default_factory=list)                         # `## Open` items


@dataclass
class Model:
    plan: "core.Plan"
    view: View
    review_focus: List[Tuple[str, int]]
    global_constraints: Tuple[int, int]
    labels: Dict[int, Tuple[str, bool, int]]         # task n -> (label, from **Label:**, line)
    bchanges: List[BChange]
    errors: List[Err]
    flags: List["core.Flag"]
    counts: Dict[str, int]
    areas: List[dict]
    phase_edges: List[Tuple[int, int]]
    phase_chain: List[int]
    title: str
    headline: str
    base: Optional[set] = None       # repo paths at --base REV; None when no base was given
    decisions: Optional[DecisionsFile] = None
    roadmap: Optional["Roadmap"] = None    # the roadmap in the plan's folder that names this plan
    roadmap_warned: set = field(default_factory=set)   # progress files already given a `roadmap:` warning


# --------------------------------------------------------------------------- scanning

def _masks(lines: List[str]):
    """task_brief's fence state: (in fence, fence line, outside any fence)."""
    infence, st = [], False
    for l in lines:
        if l.startswith("```"):
            st = not st
        infence.append(st)
    fence_line = [l.startswith("```") for l in lines]
    outside = [not infence[i] and not fence_line[i] for i in range(len(lines))]
    return infence, fence_line, outside


def _header_sections(clean: List[str], outside: List[bool], first_task: int):
    heads = []
    for i in range(first_task):
        if not outside[i]:
            continue
        m = core.RE_HEADING.match(clean[i])
        if m:
            heads.append((i, len(m.group(1)), core.heading_text(m)))
        elif core.RE_HR.match(clean[i]):
            heads.append((i, 0, ""))
    secs: Dict[str, Tuple[int, int, int]] = {}
    for k, (i, lvl, txt) in enumerate(heads):
        if lvl != 2:
            continue
        j = first_task
        for (i2, lvl2, _) in heads[k + 1:]:
            if lvl2 <= 2:
                j = i2
                break
        secs.setdefault(txt.strip().lower(), (i, i + 1, j))
    return heads, secs


def _items(clean: List[str], outside: List[bool], a: int, b: int, stray: List) -> List[Item]:
    """Top-level list items with their sub-bullets (indented list items) and continuations."""
    items: List[Item] = []
    cur: Optional[Item] = None
    sub: Optional[List] = None
    for i in range(a, b):
        if not outside[i]:
            continue
        line = clean[i]
        if not line.strip():
            continue
        m = core.RE_LIST_ITEM.match(line)
        if m:
            ind = len(m.group(1).expandtabs(4))
            if ind < 2:
                cur = Item(m.group(2).strip(), i)
                items.append(cur)
                sub = None
                continue
            if cur is not None:
                sub = [m.group(2).strip(), i]
                cur.subs.append(sub)
                continue
        if cur is not None and line[:1] in " \t":
            if sub is not None:
                sub[0] += " " + line.strip()
            else:
                cur.text += " " + line.strip()
            continue
        stray.append((line.strip(), i))
    for it in items:
        it.label, it.tasks = split_task_tail(it.text)
    return items


def strip_markers(text: str) -> Tuple[str, List[str]]:
    """'label · overruled · Task 2' -> ('label · Task 2', ['overruled']); markers in MARKERS order."""
    found: List[str] = []

    def cut(m):
        found.append(m.group(1))
        return ""

    out = RE_MARKER.sub(cut, text)
    return out.strip(), [k for k, _, _ in MARKERS if k in found]


def split_task_tail(text: str) -> Tuple[str, List[int]]:
    """'label · Task 5, Task 6' -> ('label', [5, 6]); no trailing task list -> (text, [])."""
    m = RE_TASK_TAIL.search(text)
    if m and m.start() > 0:
        return text[:m.start()].rstrip(), core.task_refs(m.group(0))
    return text.strip(), []


# --------------------------------------------------------------------------- mermaid

def _shape_label(shape: str) -> Tuple[str, bool]:
    if shape.startswith("@{"):
        m = re.search(r'label:\s*"([^"]*)"', shape)
        return (m.group(1), True) if m else ("", False)
    inner = re.sub(r'^[\[\(\{>]+[/\\]?', "", shape)
    inner = re.sub(r'[/\\]?[\]\)\}]+$', "", inner).strip()
    if len(inner) >= 2 and inner[0] == '"' and inner[-1] == '"':
        return inner[1:-1], True
    return inner, False


def _parse_statement(stmt: str, line: int, md: MDiagram, sg: Optional[str] = None) -> None:
    groups: List[List[str]] = [[]]
    links: List[Tuple[Optional[str], bool, bool]] = []
    i, n = 0, len(stmt)
    while i < n:
        c = stmt[i]
        if c.isspace() or c == "&":
            i += 1
            continue
        m = core.RE_MM_LINK_TEXT.match(stmt, i)
        if m:
            lab = re.sub(r"^<?(?:--|==|-\.)[ \t]*|[ \t]*(?:-{2,}[>ox]|-{3,}|={2,}[>ox]|={3,}|\.-+[>ox]?)$",
                         "", m.group(0)).strip()
            links.append((lab, "." in m.group(0), False))
            groups.append([])
            i = m.end()
            continue
        m = core.RE_MM_LINK.match(stmt, i)
        if m:
            tok, i = m.group(0), m.end()
            j = i
            while j < n and stmt[j] in " \t":
                j += 1
            lab = None
            if j < n and stmt[j] == "|":
                e = stmt.find("|", j + 1)
                lab = stmt[j + 1:e] if e >= 0 else stmt[j + 1:]
                i = n if e < 0 else e + 1
                lab = lab.strip()
                if len(lab) >= 2 and lab[0] == '"' and lab[-1] == '"':
                    lab = lab[1:-1]
            links.append((lab, "." in tok, tok.startswith("~")))
            groups.append([])
            continue
        m = core.RE_MM_ID.match(stmt, i)
        if m:
            nid = m.group(0)
            i = start = m.end()
            if stmt.startswith("@{", i):
                i = core._mm_skip_shape(stmt, i + 1)
            elif i < n and stmt[i] in "([{>":
                i = core._mm_skip_shape(stmt, i)
            if stmt.startswith(":::", i):
                m2 = re.compile(r":::[\w\-]+").match(stmt, i)
                i = m2.end() if m2 else i + 3
            groups[-1].append(nid)
            node = md.nodes.get(nid)
            if i > start and stmt[start:i].strip(":"):
                shape = stmt[start:i]
                shape = re.sub(r":::[\w\-]+$", "", shape)
                if shape:
                    lab, quoted = _shape_label(shape)
                    if node is None or node.label is None:
                        md.nodes[nid] = MNode(nid, lab, quoted, line)
                        if sg and nid != sg:
                            md.parent[nid] = sg        # labelled inside a subgraph: it lives there
                    continue
            if node is None:
                md.nodes[nid] = MNode(nid, None, False, line)
            if sg and nid != sg and nid not in md.parent:
                md.parent[nid] = sg
            continue
        if c == '"':
            e = stmt.find('"', i + 1)
            i = n if e < 0 else e + 1
            continue
        i += 1
    for k, (lab, dashed, invisible) in enumerate(links):
        if k + 1 >= len(groups):
            break
        for a in groups[k]:
            for b in groups[k + 1]:
                md.edges.append(MEdge(a, b, lab, dashed, invisible, line))


def parse_mermaid(md: MDiagram) -> None:
    src_lines = md.d.source.split("\n")
    base = md.d.line + 1
    k = 0
    while k < len(src_lines) and (not src_lines[k].strip() or src_lines[k].strip().startswith("%%")):
        if RE_INFO_LINE.match(src_lines[k]):
            break
        k += 1
    head = src_lines[k] if k < len(src_lines) else ""
    hm = RE_FLOW_HEAD.match(head)
    if not hm or hm.group(1).lower() != "flowchart" or (hm.group(2) or "").upper() not in ("LR", "TB"):
        md.header_ok = False
        md.problems.append(Err(base + k + 1, "flowchart-header", "diagram must start `flowchart LR` or `flowchart TB`",
                               head.strip()))
    if not hm:
        return
    md.parsed = True
    stack: List[str] = []
    for j in range(k + 1, len(src_lines)):
        raw = src_lines[j]
        line = base + j
        s = raw.strip()
        if not s:
            continue
        mi = RE_INFO_LINE.match(raw)
        if mi:
            nid, txt = mi.group(1), mi.group(2)
            if nid in md.info:
                md.problems.append(Err(line + 1, "info-duplicate", "second ⓘ line for the same id", s))
            else:
                md.info[nid] = (txt, line)
            continue
        if RE_INFO_ANY.match(raw):
            md.problems.append(Err(line + 1, "info-format", "ⓘ line must read `%% ⓘ <id>: <text>`", s))
            continue
        mf = RE_FILE_LINE.match(raw)
        if mf and mf.group(2).strip("` "):
            nid, p = mf.group(1), mf.group(2).strip("` ")
            if nid in md.pointers:
                md.problems.append(Err(line + 1, "file-duplicate", "second `%% file` line for the same id", s))
            else:
                md.pointers[nid] = (p, line)
            continue
        if RE_FILE_ANY.match(raw):
            md.problems.append(Err(line + 1, "file-format", "file line must read `%% file <id>: <repo path>`", s))
            continue
        if s.startswith("%%"):
            continue
        for stmt in core._mm_statements(raw):
            if stmt.startswith("%%"):
                continue
            low = stmt.split(None, 1)[0].lower()
            if low == "subgraph":
                rest = stmt[len("subgraph"):].strip()
                mm = re.match(r'^([^\s\["]+)\s*\[\s*(.*?)\s*\]\s*$', rest)
                if mm:
                    sid, title = mm.group(1), mm.group(2)
                    if len(title) >= 2 and title[0] == '"' and title[-1] == '"':
                        title = title[1:-1]
                else:
                    sid = title = rest.strip('"')
                if stack:
                    md.problems.append(Err(line + 1, "subgraph-nesting",
                                           "subgraph inside subgraph `%s`; one level only" % stack[-1], stmt))
                md.subgraphs.setdefault(sid, (title, line, len(stack)))
                stack.append(sid)
                continue
            if low == "end":
                if stack:
                    stack.pop()
                continue
            if low in core.MM_SKIP:
                continue
            _parse_statement(stmt, line, md, stack[-1] if stack else None)


def staged(row: "core.Row") -> bool:
    return any("git add" in ks for ks in row.task_kinds.values())


def row_fact(path: str, row: Optional["core.Row"], base: Optional[set]) -> Optional[str]:
    """What the plan does to one file: `gone` (deleted, or moved away and not written again), `new`
    (created, or absent at --base), `changed` (edited, moved in, rewritten after a move, or
    committed), None (untouched, or a test only run)."""
    if row is None:
        return None
    moved_away = any(arr == "→" for arr, _ in row.moves)
    if "D" in row.kinds or (moved_away and not {"C", "M"} & set(row.kinds)):
        return "gone"
    if "C" in row.kinds or (base is not None and path not in base):
        return "new"
    if "M" in row.kinds or "R" in row.kinds or staged(row):
        return "changed"
    return None


def symbol_fact(symbol: str, source: Optional[str], file_fact: Optional[str]) -> Optional[str]:
    """What the plan does to one top-level name in a file: `new` when ``source`` (the file at --base,
    else in the working tree) has no `def name`, `class name`, `name =` or `name:` at the start of a
    line; `changed` otherwise. No source to read: the file's own mark. A file the plan leaves alone
    or deletes gives its mark to every name in it."""
    if file_fact in (None, "gone") or source is None:
        return file_fact
    n = re.escape(symbol)
    rx = re.compile(r"^(?:(?:async[ \t]+)?def|class)[ \t]+%s\b|^%s[ \t]*[=:]" % (n, n), re.M)
    return "changed" if rx.search(source) else "new"


def info_files(text: str, rows: Dict[str, "core.Row"]) -> List[str]:
    """The plan files a node's written ⓘ names: each code span that is a path or file name,
    matched against the Files lists; a bare name matching several goes to the folder the spans
    before it named (`backends/local/`: `evidence.py` = backends/local/evidence.py)."""
    out: List[str] = []
    ctx = ""
    for mm in RE_CODE_SPAN.finditer(text or ""):
        span = mm.group(2).strip().lstrip("./")
        if not span or " " in span:
            continue
        if span.endswith("/"):
            ctx = span
            continue
        if not is_file_label(span):
            continue
        cands = _by_name(rows, span)
        if len(cands) > 1 and ctx:
            cands = [p for p in cands if ("/" + ctx) in ("/" + p)] or cands
        if len(cands) == 1:
            out.append(cands[0])
            if "/" in span:
                ctx = span.rsplit("/", 1)[0] + "/"
    return out


def diff_parts(diagrams: List[MDiagram], rows: List["core.Row"], base: Optional[set],
               repo: Optional["RepoFiles"] = None) -> None:
    """Mark what the plan does to each Architecture part, by file fact where the node names files:
    a symbol node (`%% file id: path::name`) by that name in the file at --base (else the working
    tree, else the file's mark); a one-file node by its Files row (and --base); an After ⓘ node whose
    label no Before figure has is new; any other ⓘ node by the files its ⓘ names (new when all are
    created, changed when any is created or edited); any other node, including one outside the
    repository (installed packages, temp files), by label (After labels no Before figure has are
    new, Before labels no After figure has are gone)."""
    arch = [m for m in diagrams if m.block == "architecture" and m.parsed]
    before = [m for m in arch if m.side == "before"]
    after = [m for m in arch if m.side == "after"]
    files = {r.path: r for r in rows if not r.is_dir and r.status == "tree"}

    def norm(s: str) -> str:
        return re.sub(r"\s+", " ", s).strip()

    blabels = {norm(m.label_of(n)) for m in before for n in m.node_ids}
    alabels = {norm(m.label_of(n)) for m in after for n in m.node_ids}

    def fact(m: MDiagram, nid: str, other: set) -> Optional[str]:
        if nid in m.symbols:
            ff = row_fact(m.files[nid], m.file_rows.get(nid), base)
            if m.side == "before":
                return "gone" if ff == "gone" else None
            return symbol_fact(m.symbols[nid], repo.source(m.files[nid]) if repo else None, ff)
        if nid in m.files:
            return row_fact(m.files[nid], m.file_rows.get(nid), base)
        if nid in m.info:
            if m.side == "after" and before and norm(m.label_of(nid)) not in other:
                return "new"
            facts = [row_fact(p, files[p], base) for p in info_files(m.info[nid][0], files)]
            if facts:
                if all(f == "new" for f in facts):
                    return "new"
                if all(f == "gone" for f in facts):
                    return "gone"
                return "changed" if any(f in ("new", "changed") for f in facts) else None
        if before and after and norm(m.label_of(nid)) not in other:
            return "new" if m.side == "after" else "gone"
        return None

    for m in after:
        fs = {n: fact(m, n, blabels) for n in m.node_ids}
        m.new = [n for n in m.node_ids if fs[n] == "new"]
        m.changed = [n for n in m.node_ids if fs[n] == "changed"]
    for m in before:
        m.gone = [n for n in m.node_ids if fact(m, n, alabels) == "gone"]


RE_FILE_LABEL = re.compile(r"^[\w.\-~/]*[\w\-]\.[A-Za-z0-9_]+$")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".claude", ".venv", "venv", ".tox", ".mypy_cache",
             ".pytest_cache", ".ipynb_checkpoints"}


class RepoFiles:
    """Relative paths of the files under a repository root (walked once, on first use), or of the
    files git holds at ``rev`` when one is given. Used when a node label or `%% file` path is not
    in the plan's Files lists, and (with ``rev``) to tell files the plan creates from files it edits."""

    def __init__(self, root: Optional[str], cap: int = 300000, rev: Optional[str] = None):
        self.root, self.cap, self.rev, self._paths = root, cap, rev, None
        self._src: Dict[str, Optional[str]] = {}

    def source(self, path: str) -> Optional[str]:
        """The text of one repo file at ``rev`` (else in the working tree); None when absent."""
        if self.root is None:
            return None
        if path not in self._src:
            txt = None
            if self.rev:
                r = subprocess.run(["git", "-C", self.root, "show", "%s:%s" % (self.rev, path)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if r.returncode == 0:
                    txt = r.stdout.decode("utf-8", "replace")
            else:
                try:
                    with open(os.path.join(self.root, path), encoding="utf-8", errors="replace") as fh:
                        txt = fh.read()
                except OSError:
                    txt = None
            self._src[path] = txt
        return self._src[path]

    @property
    def paths(self) -> Optional[set]:
        if self.root is None:
            return None
        if self._paths is None and self.rev:
            r = subprocess.run(["git", "-C", self.root, "ls-tree", "-r", "--name-only", self.rev],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if r.returncode != 0:
                raise SystemExit("--base %s: %s" % (self.rev, r.stderr.decode("utf-8", "replace").strip()))
            self._paths = {p for p in r.stdout.decode("utf-8", "surrogateescape").split("\n") if p}
        if self._paths is None:
            out: set = set()
            for d, dirs, files in os.walk(self.root):
                dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
                rel = os.path.relpath(d, self.root)
                for f in files:
                    out.add(f if rel == "." else rel.replace(os.sep, "/") + "/" + f)
                if len(out) > self.cap:
                    break
            self._paths = out
        return self._paths


def is_file_label(label: str) -> bool:
    s = plain(label).strip()
    return bool(s) and " " not in s and bool(RE_FILE_LABEL.match(s) or s in core.BARE_FILES)


def _by_name(paths, name: str) -> List[str]:
    name = name.lstrip("./")
    return sorted(p for p in paths if p == name or p.endswith("/" + name))


def _by_folder(cands: List[str], folder: str, name: str) -> List[str]:
    """Tie-break: keep candidates sitting in the node's folder subgraph (title ending `/`)."""
    f = folder.strip().strip("/")
    tail = f + "/" + name.lstrip("./")
    return [p for p in cands if p == tail or p.endswith("/" + tail)]


def resolve_nodes(md: MDiagram, rows: List["core.Row"], repo: RepoFiles) -> None:
    """Architecture nodes without a written ⓘ: find the one repo path each stands for, from its
    `%% file` pointer, else its label (a file name) matched against the plan's Files lists, then
    the repository; the node's folder subgraph breaks ties."""
    files = {r.path: r for r in rows if not r.is_dir}
    for nid in md.node_ids:
        if nid in md.info:
            continue
        if nid in md.pointers:
            p, sep, sym = md.pointers[nid][0].partition("::")
            p = p.strip().lstrip("./")
            if sep:                      # `path::name`: one name in one file this plan lists
                if p in files and sym.strip():
                    md.files[nid], md.file_rows[nid] = p, files.get(p)
                    md.symbols[nid] = sym.strip()
                else:
                    md.unresolved[nid] = ("symbol-file", [p])
                continue
            known = repo.paths
            if p in files or known is None or p in known:
                md.files[nid], md.file_rows[nid] = p, files.get(p)
            else:
                md.unresolved[nid] = ("pointer", [p])
            continue
        label = plain(md.label_of(nid)).strip()
        if not is_file_label(label):
            md.unresolved[nid] = ("not-a-file", [])
            continue
        folder = md.subgraphs.get(md.parent.get(nid, ""), ("", 0, 0))[0]
        for pool in (list(files), repo.paths):
            if pool is None:
                continue
            cands = _by_name(pool, label)
            if len(cands) > 1 and plain(folder).strip().endswith("/"):
                cands = _by_folder(cands, plain(folder), label) or cands
            if len(cands) == 1:
                md.files[nid], md.file_rows[nid] = cands[0], files.get(cands[0])
                break
            if len(cands) > 1:
                md.unresolved[nid] = ("ambiguous", cands[:6])
                break
        else:
            md.unresolved[nid] = ("no-file", [])


def node_trace_error(md: MDiagram, nid: str) -> Optional[Tuple[str, str]]:
    """The one rule for what an Architecture node must carry (the popup it opens): a node that
    is exactly one repo file (label = file name, or a `%% file` pointer, `path::name` for one name
    in it) needs nothing else; any other node (an external actor, a stream, a folder, a package,
    several files) carries a written `%% ⓘ id: <what it is>`."""
    if nid in md.info:
        if nid in md.pointers:
            return "info-and-file", "node has both `%% ⓘ` (not one file) and `%% file` (one file)"
        return None
    if nid in md.files:
        return None
    why, cands = md.unresolved.get(nid, ("no-file", []))
    if why == "ambiguous":
        return "file-ambiguous", "ambiguous: add `%% file " + nid + ": <repo path>` (" + ", ".join(cands) + ")"
    if why == "pointer":
        return "file-unknown", "`%% file` path is in no Files list and not in the repository"
    if why == "symbol-file":
        return "file-unknown", "`%% file " + nid + ": path::name` needs `path` in this plan's Files"
    return ("node-unresolved", "node is not exactly one repo file: add `%% file " + nid + ": <repo path>` "
            "(or `<path>::<name>`), or `%% ⓘ " + nid + ": <what it is>` for an external actor, stream, "
            "folder, package or several files")


VERB = {"C": "created", "M": "modified", "D": "deleted", "R": "moved", "T": "test"}


def computed_info(path: str, row: Optional["core.Row"], base: Optional[set] = None) -> str:
    """Popup HTML for a single-file node: the repo path, then which tasks create / modify /
    delete it (from the Files lists; a task that only commits it is `created` or `modified` by
    --base, else `committed`), or `not changed by this plan`."""
    bits = ["<code>%s</code>" % esc(path)]
    by_kind: Dict[str, List[int]] = {}
    if row is not None:
        for n in sorted(row.task_kinds):
            ks = row.task_kinds[n] or ["M"]
            if ks == ["git add"]:
                ks = ["git add C" if (base is not None and path not in base) else
                      "git add M" if base is not None else "git add only"]
            for k in ks:
                if k == "git add":
                    continue
                by_kind.setdefault(k, [])
                if n not in by_kind[k]:
                    by_kind[k].append(n)
    # in task order: the kind whose first task comes first is listed first
    kinds = [k for k in list(core.KIND_ORDER) + ["git add C", "git add M", "git add only"] if k in by_kind]
    for k in sorted(kinds, key=lambda k: min(by_kind[k])):
        verb = {"git add C": "created", "git add M": "modified", "git add only": "committed"}.get(k) or VERB[k]
        tail = " (git add only)" if k.startswith("git add") else ""
        bits.append("%s %s%s" % (verb, ", ".join("#%d" % n for n in by_kind[k]), tail))
    if len(bits) == 1:
        bits.append("not changed by this plan")
    return " · ".join(bits)


def mermaid_page_source(md: MDiagram) -> str:
    """The source the page embeds: ⓘ lines removed, diff classes appended (never the .md)."""
    lines = [l for l in md.d.source.split("\n") if not RE_INFO_ANY.match(l) and not RE_FILE_ANY.match(l)]
    while lines and not lines[-1].strip():
        lines.pop()
    if md.new:
        lines.append("  classDef pvnew stroke:%s,stroke-width:2px" % LIGHT_ACCENT)
        lines.append("  class %s pvnew" % ",".join(md.new))
    if md.changed:
        lines.append("  classDef pvmod fill:%s" % LIGHT_ACCENT_SOFT)
        lines.append("  class %s pvmod" % ",".join(md.changed))
    if md.gone:
        lines.append("  classDef pvgone stroke-dasharray:5 4,color:%s" % LIGHT_MUTED)
        lines.append("  class %s pvgone" % ",".join(md.gone))
    return "\n".join(lines)


# --------------------------------------------------------------------------- the Plan View

def parse_view(plan: "core.Plan", clean: List[str], outside: List[bool], first_task: int,
               repo: Optional[RepoFiles] = None) -> View:
    repo = repo or RepoFiles(None)
    v = View()
    heads, secs = _header_sections(clean, outside, first_task)
    if "plan view" not in secs:
        return v
    v.present = True
    hl, a, b = secs["plan view"]
    v.line = hl
    subs = [(i, lvl, txt) for (i, lvl, txt) in heads if a <= i < b and lvl >= 3]
    for k, (i, lvl, txt) in enumerate(subs):
        j = b
        for (i2, lvl2, _) in subs[k + 1:]:
            if lvl2 <= lvl:
                j = i2
                break
        name = txt.strip().lower()
        if lvl == 3:
            if name not in VIEW_SECTIONS:
                v.unknown_sections.append((txt, i))
            v.sections.setdefault(name, (i, i + 1, j))
    for i in range(a, b):
        if not outside[i]:
            continue
        m = RE_FIELD.match(clean[i])
        if m and m.group(1).strip().lower() == "headline" and v.headline is None:
            v.headline, v.headline_line = m.group(2).strip(), i
    stray: List[Tuple[str, int]] = []
    if "phases" in v.sections:
        _, sa, sb = v.sections["phases"]
        for it in _items(clean, outside, sa, sb, stray):
            v.phases.append(Phase(it.label, it.tasks, it.line))
    for key, attr in (("decisions", "decisions"), ("assumptions", "assumptions"), ("risks", "risks"),
                      ("operator steps", "steps")):
        if key in v.sections:
            _, sa, sb = v.sections[key]
            setattr(v, attr, _items(clean, outside, sa, sb, stray))
    if "not in this plan" in v.sections:
        _, sa, sb = v.sections["not in this plan"]
        v.out_of_scope = _items(clean, outside, sa, sb, stray)
        for it in v.out_of_scope:          # no task chips: the whole line is the label
            it.label, it.tasks = it.text.strip(), []
    for key, _, _ in ID_SECTIONS:        # `D1 label`: the id is not part of the label
        for it in {"decisions": v.decisions, "assumptions": v.assumptions,
                   "not in this plan": v.out_of_scope}[key]:
            mi = RE_ITEM_ID.match(it.text)
            if mi:
                it.id, it.text = mi.group(1), it.text[mi.end():]
                if key == "not in this plan":
                    it.label = it.text.strip()
                else:
                    it.label, it.tasks = split_task_tail(it.text)
    for it in v.decisions:               # a MARKERS key (`· overruled`, …): a chip, not label words
        text, marks = strip_markers(it.text)
        if marks:
            it.text, it.markers = text, marks
            it.label, it.tasks = split_task_tail(text)
    if "asked" in v.sections:
        hl_, sa, sb = v.sections["asked"]
        got = [(clean[i].strip(), i) for i in range(sa, sb) if outside[i] and clean[i].strip()]
        v.asked_line = got[0][1] if got else hl_
        v.asked_lines = len(got)
        v.asked = " ".join(t for t, _ in got) if got else None
    if "terms" in v.sections:
        _, sa, sb = v.sections["terms"]
        for it in _items(clean, outside, sa, sb, stray):
            txt = it.text + ("".join(" " + s[0] for s in it.subs))
            term, sep, definition = txt.partition(" · ")
            v.terms.append(Term(term.strip(), definition.strip(), it.line, bool(sep)))
    v.stray = stray
    for d in plan.diagrams:
        claim = d.claim if d.block == "architecture" else d.caption
        m = re.match(r"^(before|after)\s*·\s*(.*)$", d.caption, re.I)
        side = m.group(1).lower() if (d.block == "architecture" and m) else ""
        if d.block == "architecture" and m:
            claim = m.group(2).strip()
        if d.block == "workflow":
            claim, md_tasks = split_task_tail(d.caption)
        md = MDiagram(d, d.block, side, d.caption, claim)
        if d.block == "workflow":
            md.tasks = md_tasks
        parse_mermaid(md)
        if d.block == "architecture" and md.parsed:
            resolve_nodes(md, plan.rows, repo)
        v.diagrams.append(md)
    diff_parts(v.diagrams, plan.rows, repo.paths if repo.rev else None, repo)
    return v


def read_decisions(plan_path: str, repo_root: Optional[str], clean: List[str], outside: List[bool],
                   first_task: int) -> Optional[DecisionsFile]:
    """The header's `**Decisions:**` file: found relative to the repository root, else to the root of
    the repository the plan sits in (a run renders against its worktree while the plan stays in the
    main checkout), else to the plan's folder, and read (Asked line, ids per section, Open items).
    None when the header has no such line."""
    ref, hline = None, 0
    for i in range(first_task):
        m = RE_FIELD.match(clean[i]) if outside[i] else None
        if m and m.group(1).strip().lower() == "decisions":
            v = m.group(2).strip()
            cm = RE_CODE_SPAN.search(v)
            ref, hline = (cm.group(2).strip() if cm else (v.split() or [""])[0]), i
            break
    if ref is None:
        return None
    d = DecisionsFile(ref, hline)
    if not ref:
        return d
    rel = os.path.expanduser(ref)
    roots = [r for r in (repo_root, core.git_root(plan_path)) if r]
    cands = [rel] if os.path.isabs(rel) else (
        [os.path.join(r, rel) for r in roots] + [os.path.join(os.path.dirname(os.path.abspath(plan_path)), rel)])
    d.path = next((c for c in cands if os.path.isfile(c)), None)
    if d.path is None:
        return d
    with open(d.path, "rb") as fh:
        text = fh.read().decode("utf-8", "replace")
    sec = None
    for line in core.split_lines(text):
        line = line.rstrip("\r")
        m = RE_FIELD.match(line)
        if m and m.group(1).strip().lower() == "asked" and d.asked is None:
            d.asked = m.group(2).strip()
            continue
        h = core.RE_HEADING.match(line)
        if h:
            sec = core.heading_text(h).strip().lower() if len(h.group(1)) == 2 else None
            continue
        li = core.RE_LIST_ITEM.match(line)
        if sec and li and len(li.group(1).expandtabs(4)) < 2:
            txt = li.group(2).strip()
            if sec == "open":
                d.open.append(txt)
            elif sec in DEC_SECTIONS:
                mi = re.match(r"^([DAN]\d+)\b[ \t]*(.*)$", txt)
                d.items.setdefault(sec, []).append((mi.group(1), mi.group(2)) if mi else ("", txt))
    return d


def no_choice(it: Item, dec: Optional[DecisionsFile]) -> bool:
    """A decision whose Plan View line or decisions-file line reads `rejected: none`."""
    if RE_NO_CHOICE.search(it.text) or RE_NO_CHOICE.search(it.detail):
        return True
    if dec is not None and it.id:
        return any(fid == it.id and RE_NO_CHOICE.search(txt)
                   for sec in ("decided", "decisions") for fid, txt in dec.items.get(sec, []))
    return False


def _cmd_tokens(span: str) -> List[str]:
    """A command's words, shell-quoted words kept whole, leading `NAME=value` assignments dropped."""
    try:
        toks = shlex.split(span)
    except ValueError:
        toks = span.split()
    while toks and RE_ENV_ASSIGN.match(toks[0]):
        toks.pop(0)
    return toks


def is_command(span: str) -> bool:
    """A code span that reads as a program and its arguments (`make test`, `FOO=1 python x.py`)."""
    toks = span.split()
    while toks and RE_ENV_ASSIGN.match(toks[0]):
        toks.pop(0)
    return len(toks) >= 2 and bool(RE_CMD_HEAD.match(toks[0])) and toks[1] not in NOT_ARGS


def _no_redirects(toks: List[str]) -> List[str]:
    """A command's words without shell redirections (`2>/dev/null`, `> out.txt`, `2>&1`)."""
    out, k = [], 0
    while k < len(toks):
        tok = toks[k]
        if RE_REDIRECT.match(tok):
            k += 2 if RE_REDIRECT.fullmatch(tok) else 1      # a bare operator takes the next word
            continue
        out.append(tok)
        k += 1
    return out


def _is_folder(op: str) -> bool:
    """A search operand that names a folder: it ends in `/` or has no extension (`.`, `src`)."""
    return op != "-" and (op.endswith("/") or not os.path.splitext(op.rstrip("/"))[1])


def code_shape_grep(span: str) -> bool:
    """A grep (`grep`, `rg`, `git grep` …) that searches source files: it checks how the code is written,
    not what it does. Source = a file operand, `--include` / `--glob` / `-g` pattern or `-t` / `--type`
    name of a programming language; a recursive search (`grep -r` / `-R` / `--recursive`, `rg`, `ag`,
    `ack`, `git grep`) over a folder operand unless `--include` / `-t` / `-g` limits it to other files;
    or a pipe that reads a source file (`cat`, `head`, `tail`, `sed`, `less`) into a grep."""
    for cmd in re.split(r"&&|\|\||;", span):
        read_source = False                 # an earlier stage of this pipe read a source file
        for stage in cmd.split("|"):
            toks = _no_redirects(_cmd_tokens(stage))
            if not toks:
                continue
            head, rest = toks[0].rsplit("/", 1)[-1], toks[1:]
            if head in SOURCE_READERS:
                read_source = read_source or any(not t.startswith("-") and RE_SOURCE_FILE.search(t) for t in rest)
                continue
            if head == "git" and rest[:1] == ["grep"]:
                rest, recursive, takes = rest[1:], True, GIT_GREP_VALUE_OPTS
            elif head in GREP_HEADS:
                recursive = head in ("rg", "ag", "ack")
                takes = {"rg": RG_VALUE_OPTS, "ag": AG_VALUE_OPTS, "ack": AG_VALUE_OPTS}.get(head, GREP_VALUE_OPTS)
            else:
                continue
            if read_source:
                return True
            plain_grep = not recursive               # grep / egrep / fgrep: recursive only with -r / -R
            operands, pattern_given, limited, k, dd = [], False, False, 0, False
            while k < len(rest):
                tok = rest[k]
                cluster = bool(re.match(r"^-[a-zA-Z]+$", tok))     # short options, `-rn`
                if dd or tok == "-" or not tok.startswith("-"):
                    operands.append(tok)
                elif tok == "--":
                    dd = True
                elif tok in ("-e", "-f", "--regexp", "--file") or (cluster and tok[-1] in "ef"):
                    recursive = recursive or (plain_grep and cluster and bool(re.search(r"[rR]", tok[1:-1])))
                    pattern_given, k = True, k + 1
                elif tok.startswith(("--regexp=", "--file=")) or re.match(r"^-[a-zA-Z]*e.", tok):
                    pattern_given = True                          # `-rnePATTERN`: the pattern is attached
                    lead = tok[1:tok.index("e")] if not tok.startswith("--") else ""
                    recursive = recursive or (plain_grep and bool(re.search(r"[rR]", lead)))
                elif tok in ("--include", "--glob", "-g", "-t", "--type"):
                    k += 1
                    if k < len(rest):
                        if RE_SOURCE_FILE.search(rest[k]) or rest[k] in SOURCE_TYPES:
                            return True
                        limited = limited or not rest[k].startswith("!")      # `!*.md` excludes
                elif tok in takes:
                    k += 1
                elif tok in ("--recursive", "--dereference-recursive") or (
                        plain_grep and cluster and re.search(r"[rR]", tok)):
                    recursive = True
                else:
                    val = tok.split("=", 1)[1] if tok.startswith(("--include=", "--glob=", "--type=")) else (
                        tok[2:] if re.match(r"^-[gt].", tok) else "")
                    if val and (RE_SOURCE_FILE.search(val) or val in SOURCE_TYPES):
                        return True
                    limited = limited or bool(val and not val.startswith("!"))
                k += 1
            files = operands if pattern_given else operands[1:]
            if any(RE_SOURCE_FILE.search(f) for f in files):
                return True
            if recursive and not limited and any(_is_folder(f) for f in files):
                return True
    return False


def done_fault(text: str, test_cmd: Optional[str] = None) -> Optional[str]:
    """Why `**Done when:**` falls short, or None. It needs a command that must pass (the words `the test
    command`, the Test command in a code span, or any command) plus one more runnable command followed
    by an output clause (up to the next `;`): `prints` / `outputs` / `returns` / `shows` / `exits`
    then a code span or a number, or the words `no output` / `prints nothing`. No command in it may
    grep source files."""
    words = bool(re.search(r"\bthe test command\b", text, re.I))
    cmds = []                           # (match, is the Test command)
    for m in RE_CODE_SPAN.finditer(text):
        span = m.group(2).strip()
        if test_cmd and span == test_cmd.strip():
            cmds.append((m, True))
        elif is_command(span):
            cmds.append((m, False))
    if not words and not cmds:
        return "Done when names no command: a backticked command or `the test command`"
    for m, is_test in cmds:
        if not is_test and code_shape_grep(m.group(2)):
            return ("`%s` greps source files, which checks code shape, not behaviour: run the code and "
                    "name its output" % m.group(2).strip())
    others = [m for m, is_test in cmds if not is_test]
    if not words and not any(is_test for _, is_test in cmds):
        others = others[1:]             # the first command is the one that must pass
    if not others:
        return ("Done when needs a second check after the command that must pass: a runnable command in "
                "backticks and its expected output (`python cli.py x` prints `y`)")
    masked = RE_CODE_SPAN.sub(lambda mm: "\x01" * len(mm.group(0)), text)
    for m in others:
        if RE_OUTPUT_CLAUSE.search(masked[m.end():].split(";", 1)[0]):
            return None
    return ("the second check states no expected output: `%s` then prints / outputs / returns / shows / exits "
            "and a code span or a number (prints `<value>`, exits `<code>`), or prints nothing"
            % others[-1].group(2).strip())


def expectation_has_value(item: str) -> bool:
    """A Tests item's text after its `→` holds a code span or a number (an arrow only inside code: yes)."""
    masked = RE_CODE_SPAN.sub(" \x01 ", item)
    if "→" not in masked:
        return True
    return bool(re.search(r"[\x01\d]", masked.split("→", 1)[1]))


def in_scope(path: str, scope: List[str]) -> bool:
    p = path[2:] if path.startswith("./") else path
    for sc in scope:
        if (sc.endswith("/") and (p.startswith(sc) or p == sc.rstrip("/"))) or p == sc or p.startswith(sc + "/"):
            return True
    return False


def _review_focus(clean, outside, secs) -> List[Tuple[str, int]]:
    if "review focus" not in secs:
        return []
    _, a, b = secs["review focus"]
    out: List[List] = []
    for i in range(a, b):
        if not outside[i]:
            continue
        line = clean[i]
        m = core.RE_LIST_ITEM.match(line)
        if m and len(m.group(1).expandtabs(4)) < 2:
            out.append([m.group(2).strip(), i])
        elif out and line.strip() and line[:1] in " \t":
            out[-1][0] += " " + line.strip()
    return [(t, i) for t, i in out]


def parse_bchange(t: "core.Task", text: str, line: int) -> BChange:
    """`subject: old → new`: split at the first ':' and the only '→' outside code spans."""
    idx = _find_outside_code(text, ":")
    if idx < 0:
        return BChange(t.n, text, text.strip(), "", "", line, False)
    subject, rest = text[:idx].strip(), text[idx + 1:].strip()
    breaking = subject.startswith("!")
    if breaking:
        subject = subject[1:].strip()
    arrows = _all_outside_code(rest, "→")
    if len(arrows) != 1:
        return BChange(t.n, text, subject, rest, "", line, False, breaking)
    k = arrows[0]
    return BChange(t.n, text, subject, rest[:k].strip(), rest[k + 1:].strip(), line, True, breaking)


def merged_bchanges(bchanges: List[BChange]) -> List[Tuple[BChange, List[int]]]:
    """One row per distinct change: the same `subject: old → new` written under several tasks
    becomes one row carrying every task."""
    rows: Dict[tuple, Tuple[BChange, List[int]]] = {}
    for bc in bchanges:
        key = (bc.breaking, plain(bc.subject), plain(bc.old), plain(bc.new)) if bc.ok else ("text", bc.text)
        if key not in rows:
            rows[key] = (bc, [])
        if bc.task not in rows[key][1]:
            rows[key][1].append(bc.task)
    return list(rows.values())


def _all_outside_code(text: str, ch: str) -> List[int]:
    out, in_code = [], False
    for k, c in enumerate(text):
        if c == "`":
            in_code = not in_code
        elif c == ch and not in_code:
            out.append(k)
    return out


def _find_outside_code(text: str, ch: str) -> int:
    xs = _all_outside_code(text, ch)
    return xs[0] if xs else -1


def term_regex(term: str) -> Optional["re.Pattern"]:
    """A term's uses: any of its comma-separated forms, whole words, plural `s`/`es` allowed."""
    alts = [a.strip() for a in re.split(r",\s*", plain(term)) if a.strip()]
    pats = []
    for a in alts:
        body = r"\s+".join(re.escape(w) for w in a.split())
        pats.append(r"(?<![\w/.\-])%s(?:s|es)?(?![\w/\-])" % body)
    return re.compile("|".join(pats), re.I) if pats else None


# --------------------------------------------------------------------------- lint

def lint(plan: "core.Plan", view: View, clean: List[str], outside: List[bool],
         review_focus: List[Tuple[str, int]], labels: Dict[int, Tuple[str, bool, int]],
         bchanges: List[BChange], secs: Optional[Dict[str, Tuple[int, int, int]]] = None,
         dec: Optional[DecisionsFile] = None, repo: Optional[RepoFiles] = None) -> List[Err]:
    E: List[Err] = []

    def err(line0: int, rule: str, msg: str, text: str = "", words: Optional[int] = None):
        E.append(Err(line0 + 1, rule, msg, text, words))

    if not view.present:
        E.append(Err(1, "no-plan-view", "no `## Plan View` block before the first task", plan.h1 or plan.path))
        return E
    tasks = [t.n for t in plan.tasks]
    tset = set(tasks)
    pos = {t.n: k for k, t in enumerate(plan.tasks)}

    for txt, i in view.unknown_sections:
        err(i, "unknown-section", "Plan View section not in plan_format.md", txt)
    for txt, i in view.stray:
        err(i, "stray-text", "text outside a list item in a Plan View list section", txt)

    # headline
    if view.headline is None or not view.headline.strip():
        err(view.line, "headline-missing", "no `**Headline:**` line in the Plan View", "")
    else:
        w = count_words(view.headline)
        if w > LIM_HEADLINE:
            err(view.headline_line, "headline-length", "headline over %d words" % LIM_HEADLINE, view.headline, w)

    # asked: one line, the decisions file's Asked line
    if not (view.asked or "").strip():
        err(view.sections.get("asked", (view.line,))[0], "asked-missing", "no `### Asked` line in the Plan View", "")
    else:
        w = count_words(view.asked)
        over = []
        if w > LIM_ASKED:
            over.append("over %d words" % LIM_ASKED)
        if view.asked_lines > 1:
            over.append("%d lines, not 1" % view.asked_lines)
        if over:
            err(view.asked_line, "asked-length", "Asked %s" % " and ".join(over), view.asked, w)

    # phases
    if "phases" not in view.sections:
        err(view.line, "phases-missing", "no `### Phases` section", "")
    else:
        ph_line = view.sections["phases"][0]
        ph_min = max(1, min(PHASES_MIN, len(tasks)))      # a one-task plan has one phase
        if not (ph_min <= len(view.phases) <= PHASES_MAX):
            err(ph_line, "phases-count", "%d phases; need %d to %d" % (len(view.phases), ph_min, PHASES_MAX),
                "", None)
        seen: Dict[int, int] = {}
        for p in view.phases:
            w = count_words(p.name)
            if not p.tasks:
                err(p.line, "phase-format", "phase line must end `· Task a, Task b`", p.name)
            if w > LIM_PHASE:
                err(p.line, "phase-name-length", "phase name over %d words" % LIM_PHASE, p.name, w)
            for n in p.tasks:
                if n not in tset:
                    err(p.line, "phase-unknown-task", "phase names Task %d, which does not exist" % n, p.name)
                elif n in seen:
                    err(p.line, "phase-duplicate", "Task %d is in two phases" % n, p.name)
                else:
                    seen[n] = p.line
        missing = [n for n in tasks if n not in seen]
        if missing:
            err(ph_line, "phase-coverage", "tasks in no phase: %s" % ", ".join("Task %d" % n for n in missing), "")
        # contiguous runs in task order
        k = 0
        for p in view.phases:
            ns = sorted((n for n in p.tasks if n in pos), key=pos.get)
            for n in ns:
                if pos[n] != k:
                    err(p.line, "phase-order", "phases must be contiguous runs of tasks in plan order", p.name)
                    k = None
                    break
                k += 1
            if k is None:
                break

    # diagrams
    arch = [m for m in view.diagrams if m.block == "architecture"]
    work = [m for m in view.diagrams if m.block == "workflow"]
    if "architecture" not in view.sections or not any(m.side == "after" for m in arch):
        err(view.sections.get("architecture", (view.line,))[0], "diagram-missing",
            "`### Architecture` needs an `After · ` diagram", "")
    if "workflow" not in view.sections or not work:
        err(view.sections.get("workflow", (view.line,))[0], "diagram-missing", "`### Workflow` needs a diagram", "")
    seen_ids: Dict[str, str] = {}
    for md in view.diagrams:
        d = md.d
        cap_line = d.line - 1
        while cap_line > 0 and not clean[cap_line].strip():
            cap_line -= 1
        if not md.caption:
            err(d.line, "caption-missing", "no caption line directly above the fence", "")
        else:
            if md.block == "architecture" and not md.side:
                err(cap_line, "caption-side", "Architecture caption must start `Before · ` or `After · `", md.caption)
            if md.block == "workflow":
                if not md.tasks:
                    err(cap_line, "caption-task", "Workflow caption must end ` · Task N`", md.caption)
                for n in md.tasks:
                    if n not in tset:
                        err(cap_line, "caption-unknown-task", "caption names Task %d, which does not exist" % n,
                            md.caption)
            w = count_words(md.claim)
            if w > LIM_CAPTION:
                err(cap_line, "caption-length", "diagram caption over %d words" % LIM_CAPTION, md.claim, w)
        E.extend(md.problems)
        if not md.parsed:
            continue
        prefix = {"before": "b_", "after": "a_"}.get(md.side, "w_" if md.block == "workflow" else "")
        name = "%s %s" % (md.block, md.side) if md.side else md.block
        for sid, (title, line, depth) in md.subgraphs.items():
            w = count_words(title)
            if w > LIM_NODE:
                err(line, "subgraph-label-length", "subgraph title over %d words" % LIM_NODE, title, w)
        ids = list(md.nodes) + [s for s in md.subgraphs if s not in md.nodes]
        for nid in ids:
            line = md.nodes[nid].line if nid in md.nodes else md.subgraphs[nid][1]
            if prefix and not nid.startswith(prefix):
                err(line, "id-prefix", "id must start `%s` in the %s diagram" % (prefix, name), nid)
            if nid in seen_ids and seen_ids[nid] != name + str(id(md)):
                err(line, "id-duplicate", "id already used in another diagram", nid)
            seen_ids.setdefault(nid, name + str(id(md)))
        for nid in md.node_ids:
            node = md.nodes[nid]
            if node.label is None:
                err(node.line, "node-label-missing", "node never given a quoted label", nid)
                continue
            if not node.quoted:
                err(node.line, "node-label-quote", "node label must be quoted `id[\"label\"]`", node.label)
            w = count_words(node.label)
            if w > LIM_NODE:
                err(node.line, "node-label-length", "node label over %d words" % LIM_NODE, node.label, w)
            if md.block == "architecture":
                problem = node_trace_error(md, nid)
                if problem:
                    err(node.line, problem[0], problem[1], node.label)
        for e in md.edges:
            if e.invisible:
                continue
            if not (e.label or "").strip():
                err(e.line, "edge-label-missing", "edge without a label", "%s → %s" % (e.src, e.dst))
                continue
            w = count_words(e.label)
            if w > LIM_EDGE:
                err(e.line, "edge-label-length", "edge label over %d words" % LIM_EDGE, e.label, w)
        for nid, (p, line) in md.pointers.items():
            if md.block == "workflow":
                err(line, "file-on-workflow", "workflow steps carry no `%% file`; the caption's task traces them", nid)
            elif nid not in md.nodes or nid in md.subgraphs:
                err(line, "file-unknown-id", "`%% file` names an id that is no node in this diagram", nid)
        for nid, (txt, line) in md.info.items():
            if md.block == "workflow":
                err(line, "info-on-workflow", "workflow steps carry no ⓘ; the caption's task traces them", nid)
                continue
            if nid not in md.nodes and nid not in md.subgraphs:
                err(line, "info-unknown", "ⓘ names an id not in this diagram", nid)
            w, s = count_words(txt), count_sentences(txt)
            if w > LIM_INFO:
                err(line, "info-length", "ⓘ over %d words" % LIM_INFO, txt, w)
            if s > LIM_SENTENCES:
                err(line, "info-sentences", "ⓘ over %d sentences (%d)" % (LIM_SENTENCES, s), txt, w)

    # decisions / operator steps / risks
    for sec, items in (("decision", view.decisions), ("operator step", view.steps), ("risk", view.risks)):
        for it in items:
            w = count_words(it.label)
            if w > LIM_LABEL:
                err(it.line, "item-label-length", "%s label over %d words" % (sec, LIM_LABEL), it.label, w)
            for n in it.tasks:
                if n not in tset:
                    err(it.line, "item-unknown-task", "%s names Task %d, which does not exist" % (sec, n), it.label)
            if it.subs:
                det = it.detail
                w, s = count_words(det), count_sentences(det)
                if w > LIM_INFO:
                    err(it.subs[0][1], "item-detail-length", "%s sub-bullets over %d words" % (sec, LIM_INFO), det, w)
                if s > LIM_SENTENCES:
                    err(it.subs[0][1], "item-detail-sentences",
                        "%s sub-bullets over %d sentences (%d)" % (sec, LIM_SENTENCES, s), det, w)
    # assumptions / not in this plan: label ≤ 10 words, the sub-bullets are the row's ⓘ
    for sec, rule, items in (("assumption", "assumption-label", view.assumptions),
                             ("not-in-plan", "scope-label", view.out_of_scope)):
        for it in items:
            w = count_words(it.label)
            if w > LIM_LABEL:
                err(it.line, rule, "%s label over %d words" % (sec, LIM_LABEL), it.label, w)
            for n in it.tasks:
                if n not in tset:
                    err(it.line, "item-unknown-task", "%s names Task %d, which does not exist" % (sec, n), it.label)
            if it.subs:
                det = it.detail
                w, s = count_words(det), count_sentences(det)
                if w > LIM_INFO:
                    err(it.subs[0][1], "info-length", "%s ⓘ over %d words" % (sec, LIM_INFO), det, w)
                if s > LIM_SENTENCES:
                    err(it.subs[0][1], "info-length", "%s ⓘ over %d sentences (%d)" % (sec, LIM_SENTENCES, s), det, w)
    if len(view.risks) != len(review_focus) and (view.risks or review_focus):
        err(view.sections.get("risks", (view.line,))[0], "risks-count",
            "%d Risks lines for %d Review Focus items" % (len(view.risks), len(review_focus)), "")

    # terms
    for tm in view.terms:
        if not tm.ok or not tm.term or not tm.definition:
            err(tm.line, "term-format", "term line must read `term · definition`", tm.term)
            continue
        w, s = count_words(tm.definition), count_sentences(tm.definition)
        if w > LIM_TERM_DEF:
            err(tm.line, "term-length", "term definition over %d words" % LIM_TERM_DEF, tm.definition, w)
        if s > LIM_SENTENCES:
            err(tm.line, "term-sentences", "term definition over %d sentences (%d)" % (LIM_SENTENCES, s),
                tm.definition, w)

    # per task
    for t in plan.tasks:
        hl = t.heading_line
        if not (t.why or "").strip():
            err(hl, "why-missing", "no `**Why:**` line", clean[hl].strip())
        else:
            w = count_words(t.why)
            if w > LIM_WHY:
                err(t.field_lines["why"], "why-length", "**Why:** over %d words" % LIM_WHY, t.why, w)
        if not (t.depends_raw or "").strip():
            err(hl, "depends-missing", "no `**Depends on:**` line", clean[hl].strip())
        dl = t.field_lines.get("depends_on", hl)
        for d in t.depends_on:
            if d not in pos:
                err(dl, "depends-unknown", "Depends on names Task %d, which does not exist" % d, t.depends_raw or "")
            elif d == t.n:
                err(dl, "depends-order", "Task %d depends on itself" % d, t.depends_raw or "")
            elif pos[d] > pos[t.n]:
                err(dl, "depends-order", "depends on a later task (Task %d)" % d, t.depends_raw or "")
        pl = t.field_lines.get("patches", hl)
        for p in t.patches:
            if p["task"] is None or p["task"] not in pos:
                err(pl, "patches-unknown", "Patches names a task that does not exist", p["text"])
            elif p["task"] == t.n or pos[p["task"]] > pos[t.n]:
                err(pl, "patches-order", "Patches must name an earlier task", p["text"])
        label, from_field, lline = labels[t.n]
        w = count_words(label)
        if from_field and not label.strip():
            err(lline, "label-empty", "empty `**Label:**` line", "")
        elif w > LIM_LABEL:
            err(lline, "task-label-length",
                ("**Label:** over %d words" if from_field else "task heading over %d words; add `**Label:**`")
                % LIM_LABEL, label, w)
        if not (t.done_when or "").strip():
            err(hl, "done-missing", "no `**Done when:**` line", clean[hl].strip())
        test_files = sorted({f.final or f.path for f in t.files if f.kind == "T"})
        if test_files and not t.test_items:
            err(t.field_lines.get("tests", hl), "tests-missing",
                "Files has a `Test:` entry but no `**Tests:**` list", ", ".join(test_files))
    for bc in bchanges:
        if not bc.ok:
            err(bc.line, "bc-format", "behavior change must read `subject: old → new`", bc.text)
            continue
        for side, txt in (("old", bc.old), ("new", bc.new)):
            w = count_words(txt)
            if w > LIM_BC_SIDE:
                err(bc.line, "bc-length", "behavior change %s side over %d words" % (side, LIM_BC_SIDE), txt, w)
            if not txt.strip():
                err(bc.line, "bc-format", "behavior change %s side is empty" % side, bc.text)
        w = count_words(bc.subject)
        if w > LIM_LABEL:
            err(bc.line, "bc-subject-length", "behavior change subject over %d words" % LIM_LABEL, bc.subject, w)

    # every term is used somewhere a reader meets it
    corpus = [view.headline or "", view.asked or ""] + [p.name for p in view.phases]
    for md in view.diagrams:
        corpus.append(md.caption)
        corpus += [md.label_of(n) for n in md.node_ids] + [s[0] for s in md.subgraphs.values()]
        corpus += [e.label or "" for e in md.edges] + [x[0] for x in md.info.values()]
    for it in view.decisions + view.assumptions + view.out_of_scope + view.risks + view.steps:
        corpus += [it.text, it.detail]
    corpus += [bc.text for bc in bchanges] + [t.why or "" for t in plan.tasks] + [lab[0] for lab in labels.values()]
    corpus_text = "\n".join(plain(x) for x in corpus)
    for tm in view.terms:
        rx = term_regex(tm.term) if tm.ok else None
        if rx is not None and not rx.search(corpus_text):
            err(tm.line, "term-unused", "term appears nowhere in the Plan View, Why, Label or behavior change lines",
                tm.term)

    # every source file the plan changes is drawn: a node label, `%% file`, or a path in a node's ⓘ
    if arch:
        files = {r.path: r for r in plan.rows if not r.is_dir and r.status == "tree"}
        drawn = set()
        for md in arch:
            drawn |= set(md.files.values())
            for nid, (txt, _) in md.info.items():
                drawn |= set(info_files(txt, files))
        a_line = view.sections.get("architecture", (view.line,))[0]
        for p in sorted(files):
            name = p.rsplit("/", 1)[-1]
            if not p.endswith(".py") or "tests" in p.split("/")[:-1] or name.startswith("test_") \
                    or name in ("__init__.py", "conftest.py") or p in drawn:
                continue
            err(a_line, "file-undrawn", "source file the plan changes is in no Architecture node", p)

    lint_plan_checks(plan, view, clean, outside, review_focus, secs or {}, dec, err, repo)

    # Plan View fences that never close (plan_core detects them)
    for f in plan.flags:
        if f.rule == "unclosed-fence":
            E.append(Err(f.line, "fence-unclosed", f.label, f.text))
    E.sort(key=lambda e: (e.line, e.rule, e.text))
    return E


def lint_plan_checks(plan: "core.Plan", view: View, clean: List[str], outside: List[bool],
                     review_focus: List[Tuple[str, int]], secs: Dict[str, Tuple[int, int, int]],
                     dec: Optional[DecisionsFile], err, repo: Optional[RepoFiles] = None) -> None:
    """The plan checks itself (test command, placeholders, interfaces, test expectations, done
    commands, pinned Review Focus lines, the `Only … change.` scope) and agrees with its decisions
    file (Asked line, ids, Open items, the overruled / added / default / inherited markers)."""
    by_n = plan.task_by_n
    gc = secs.get("global constraints")
    gc_lines = [i for i in range(gc[1], gc[2]) if outside[i]] if gc else []
    cmds = [m.group(1) for m in (RE_TEST_CMD.search(clean[i]) for i in gc_lines) if m]
    if not cmds:
        err(gc[0] if gc else 0, "test-command-missing",
            "no ``- Test command: `…` `` line in `## Global Constraints`", "")
    for f in plan.placeholders:
        err(f.line - 1, "placeholder", "placeholder: write the real text", f.text)
    for t in plan.tasks:
        for kind, sig, n, i in t.interfaces:
            if kind != "consumes":
                continue
            if n is None:
                err(i, "interface-mismatch", "Consumes line must end `(Task N)`", sig)
            elif n not in by_n:
                err(i, "interface-mismatch", "Consumes names Task %d, which does not exist" % n, sig)
            elif sig not in [x for k, x, _, _ in by_n[n].interfaces if k == "produces"]:
                err(i, "interface-mismatch", "no `Produces:` line of Task %d reads exactly this" % n, sig)
        for (txt, i), full in zip(t.test_items, t.test_full):
            if "→" not in full:
                err(i, "tests-expectation", "Tests item has no `→`: write `input → expected`", txt)
            elif not expectation_has_value(full):
                err(i, "tests-expectation", "Tests item names no value after `→`: put the expected value in "
                    "a code span or give a number", txt)
        fault = done_fault(t.done_when, cmds[0] if cmds else None) if (t.done_when or "").strip() else None
        if fault:
            err(t.field_lines.get("done_when", t.heading_line), "done-command", fault, t.done_when)
    for txt, i in review_focus:
        mp = RE_PIN.search(txt)
        if not mp:
            err(i, "focus-unpinned", "Review Focus line must end ``Pinned by `test_x` in Task N.``", txt)
            continue
        name, n = mp.group(1), int(mp.group(2))
        if "→" not in txt[:mp.start()]:
            err(i, "focus-unpinned", "Review Focus line must read `<input> → <expected>` before its pin", txt)
        if n not in by_n:
            err(i, "focus-unpinned", "pin names Task %d, which does not exist" % n, txt)
        elif name not in by_n[n].test_names:
            err(i, "focus-unpinned", "Task %d's Tests do not name `%s`" % (n, name), txt)
    for i in gc_lines:
        mo = RE_ONLY.match(clean[i])
        scope = [x.group(2).strip() for x in RE_CODE_SPAN.finditer(mo.group(1))] if mo else []
        if scope:
            for t in plan.tasks:
                for f in t.files:
                    pth = (f.final or f.path).strip()
                    if not in_scope(pth, scope):
                        err(f.line, "outside-scope", "Files path outside the `Only … change.` line", pth)
            break
    # Modify / Delete: the file is in the repository or an earlier task creates it
    known = repo.paths if repo is not None else None
    if known is not None:
        made: set = set()
        for t in plan.tasks:
            for f in t.files:
                pth = (f.final or f.path).strip()
                if f.kind in ("M", "D") and f.status in ("full", "resolved") and pth not in known \
                        and pth not in made:
                    err(f.line, "modify-missing", "Modify / Delete names a file that is not in the "
                        "repository and no earlier task creates", pth)
            made.update((f.final or f.path).strip() for f in t.files)
    # the test command: each repo-relative file it names is in the repository, or the first task
    # creates it, or a later task creates it and the command guards it (the suite runs after
    # every task, so also before that one)
    if known is not None and cmds:
        creators: Dict[str, int] = {}
        for t in plan.tasks:
            for f in t.files:
                creators.setdefault(posixpath.normpath((f.final or f.path).strip()), t.n)
        cmd_line = next((i for i in gc_lines if RE_TEST_CMD.search(clean[i])), gc[0] if gc else 0)
        seen: set = set()
        for raw in RE_CMD_FILE.findall(cmds[0]):
            pth = posixpath.normpath(raw)
            if pth in seen or pth in known or pth.startswith(".."):
                continue
            seen.add(pth)
            if plan.tasks and creators.get(pth) == plan.tasks[0].n:
                continue
            if pth not in creators:
                err(cmd_line, "test-command-file", "the test command names a file that is not in "
                    "the repository and no task creates", pth)
            elif not re.search(r"-[ef]\s+[\"']?(?:\./)?%s(?![\w./-])" % re.escape(pth), cmds[0]):
                err(cmd_line, "test-command-file", "the test command names a file Task %d creates, "
                    "so it fails after each earlier task: guard it, `{ [ ! -e %s ] || <command>; }`"
                    % (creators[pth], pth), pth)
    # the decisions file
    if dec is None or not dec.ref:
        err(dec.header_line if dec else 0, "decisions-missing", "no `**Decisions:**` line in the plan header", "")
    elif dec.path is None:
        err(dec.header_line, "decisions-missing", "decisions file not found (repo root, the plan's own repo root, then the plan folder)",
            dec.ref)
    else:
        if dec.asked is None:
            err(view.asked_line or view.line, "asked-mismatch", "decisions file has no `**Asked:**` line",
                view.asked or "")
        elif view.asked is not None and " ".join(view.asked.split()) != " ".join(dec.asked.split()):
            err(view.asked_line, "asked-mismatch", "Asked differs from the decisions file: %s" % dec.asked,
                view.asked)
        for txt in dec.open:
            md = RE_DEFERRED.search(txt)
            if not md:
                err(dec.header_line, "open-items", "decisions file `## Open` item neither settled nor "
                    "`· deferred: …`", txt)
            elif not re.search(r"[^\W_]", txt[md.end():]):
                err(dec.header_line, "open-items", "`· deferred:` needs at least one word after it: why", txt)
    seen: Dict[str, int] = {}
    for key, letter, title in ID_SECTIONS:
        for it in {"decisions": view.decisions, "assumptions": view.assumptions,
                   "not in this plan": view.out_of_scope}[key]:
            if not it.id:
                err(it.line, "id-mismatch", "%s item must start with its decisions-file id (`%s1 `)"
                    % (title, letter), it.label)
                continue
            if it.id[0] != letter:
                err(it.line, "id-mismatch", "`%s` under %s: ids there start `%s`" % (it.id, title, letter), it.id)
            if it.id in seen:
                err(it.line, "id-mismatch", "`%s` appears twice in the Plan View" % it.id, it.id)
            seen.setdefault(it.id, it.line)
    if dec is not None and dec.path is not None:
        file_ids = []
        for sec in DEC_SECTIONS:
            for fid, txt in dec.items.get(sec, []):
                if not fid or fid[0] != DEC_SECTIONS[sec]:
                    err(dec.header_line, "id-mismatch", "decisions-file item under `## %s` needs a `%s1 ` id"
                        % (sec.capitalize(), DEC_SECTIONS[sec]), fid or txt)
                if fid:
                    file_ids.append(fid)
        where = {letter: view.sections.get(key, (view.line,))[0] for key, letter, _ in ID_SECTIONS}
        for fid in file_ids:
            if fid not in seen:
                err(where.get(fid[0], view.line), "id-mismatch",
                    "`%s` is in the decisions file but not in the Plan View" % fid, fid)
        for vid, line in seen.items():
            if vid not in file_ids:
                err(line, "id-mismatch", "`%s` is not in the decisions file" % vid, vid)
        # an overruled, added, default or inherited decision says so on its Plan View top line
        decided = {fid: txt for sec in ("decided", "decisions") for fid, txt in dec.items.get(sec, []) if fid}
        for it in view.decisions:
            if it.id not in decided:
                continue
            for mark, phrase, rule in MARKERS:
                says = re.search(r"\b%s\b" % re.escape(phrase), decided[it.id], re.I)
                if says and mark not in it.markers:
                    err(it.line, rule, "the decisions file says `%s`: add ` · %s` to the top line" % (phrase, mark),
                        it.id)
                elif mark in it.markers and not says:
                    err(it.line, "marker-unfounded", "` · %s` needs `%s` on the decisions-file line"
                        % (mark, phrase), "%s · %s" % (it.id, mark))


# --------------------------------------------------------------------------- model

def _task_labels(plan: "core.Plan", clean: List[str], outside: List[bool]) -> Dict[int, Tuple[str, bool, int]]:
    out: Dict[int, Tuple[str, bool, int]] = {}
    for t in plan.tasks:
        if t.n in out:
            continue
        found = None
        for i in t.idxs[1:]:
            if not outside[i]:
                continue
            m = RE_FIELD.match(clean[i])
            if m and m.group(1).strip().lower() == "label":
                found = (m.group(2).strip(), True, i)
                break
        out[t.n] = found or (t.name or "Task %d" % t.n, False, t.heading_line)
    return out


def writes_tests(plan: "core.Plan", row: "core.Row") -> bool:
    """A `Test:` row whose task has a **Tests:** list: that task writes the tests into the file."""
    by_n = plan.task_by_n
    return any("T" in ks and n in by_n and bool(by_n[n].test_items) for n, ks in row.task_kinds.items())


def _areas(plan: "core.Plan", base: Optional[set] = None) -> List[dict]:
    """Files grouped by folder. A row counts as deleted (D), created (C, or absent at --base),
    run only (a test no task edits, commits or lists under **Tests:**), else modified."""
    groups: Dict[str, dict] = {}
    for r in plan.rows:
        if r.status == "tree":
            cs = core.comps(r.path)
            dcs = cs if r.is_dir else cs[:-1]
            key = "/".join(dcs[:3]) + "/" if dcs else "./"
            kind = "tree"
        elif r.status == "outside":
            key, kind = "outside repo", "outside"
        else:
            key, kind = "unresolved", "unresolved"
        g = groups.setdefault(key, {"path": key, "kind": kind, "rows": [], "created": 0, "modified": 0,
                                    "deleted": 0, "run_only": 0, "tests": 0, "tasks": []})
        g["rows"].append(r)
        if "D" in r.kinds:
            g["deleted"] += 1
        elif "C" in r.kinds or (base is not None and r.status == "tree" and not r.is_dir and r.path not in base):
            g["created"] += 1
        elif r.kinds == ["T"] and not staged(r) and not writes_tests(plan, r):
            g["run_only"] += 1
        else:
            g["modified"] += 1
        name = r.path.rstrip("/").rsplit("/", 1)[-1]
        if "T" in r.kinds or re.match(r"^test_.*\.py$", name):
            g["tests"] += 1
        for n in r.tasks:
            if n not in g["tasks"]:
                g["tasks"].append(n)
    order = {"tree": 0, "outside": 1, "unresolved": 2}
    out = sorted(groups.values(), key=lambda g: (order[g["kind"]], g["path"]))
    for g in out:
        g["tasks"].sort()
        g["rows"].sort(key=lambda r: r.path)
        g["files"] = len(g["rows"])
    return out


def _phase_graph(plan: "core.Plan", phases: List[Phase]):
    of: Dict[int, int] = {}
    for k, p in enumerate(phases):
        for n in p.tasks:
            of.setdefault(n, k)
    edges = set()
    for t in plan.tasks:
        for d in t.depends_on:
            if d in of and t.n in of and of[d] != of[t.n]:
                edges.add((of[d], of[t.n]))
    nodes = list(range(len(phases)))
    try:
        red = core.transitive_reduction(nodes, edges)
    except (ValueError, KeyError):
        return sorted(edges), []
    # longest path in the phase DAG; ties go to the path holding most tasks of the task-level
    # longest chain (the critical work), then to the earliest phases
    succ: Dict[int, List[int]] = {k: [] for k in nodes}
    for u, v in red:
        succ[u].append(v)
    on_task_chain = set(plan.chain)
    weight = [sum(1 for n in p.tasks if n in on_task_chain) for p in phases]
    best: Dict[int, Tuple[int, int, List[int]]] = {}

    def walk(u: int) -> Tuple[int, int, List[int]]:
        if u not in best:
            cands = [walk(v) for v in succ[u]]
            if cands:
                ln, w, path = max(cands, key=lambda c: (c[0], c[1], [-x for x in c[2]]))
                best[u] = (ln + 1, w + weight[u], [u] + path)
            else:
                best[u] = (1, weight[u], [u])
        return best[u]

    if len(nodes) > 64 or not red:
        return red, []
    ln, w, chain = max((walk(u) for u in nodes), key=lambda c: (c[0], c[1], [-x for x in c[2]]))
    return red, chain if len(chain) >= 2 else []


def build(text: str, path: str = "PLAN.md", display_path: Optional[str] = None,
          repo_root: Optional[str] = None, base: Optional[str] = None) -> Model:
    plan = core.parse_plan(text, path, display_path, repo_root)
    lines = plan.lines
    clean = [l[:-1] if l.endswith("\r") else l for l in lines]
    if clean and clean[0].startswith("﻿"):
        clean[0] = clean[0][1:]
    infence, fence_line, outside = _masks(lines)
    heads = [i for i in range(len(lines)) if not infence[i] and core.RE_TASK_HEADING.match(lines[i])]
    first_task = heads[0] if heads else len(lines)
    repo = RepoFiles(repo_root, rev=base if repo_root else None)
    base_paths = repo.paths if repo.rev else None
    view = parse_view(plan, clean, outside, first_task, repo)
    _, secs = _header_sections(clean, outside, first_task)
    review_focus = _review_focus(clean, outside, secs)
    gc = secs.get("global constraints")
    labels = _task_labels(plan, clean, outside)
    bchanges: List[BChange] = []
    for t in plan.tasks:
        bl = t.field_lines.get("behavior_changes", t.heading_line)
        for bc in t.behavior_changes:
            bchanges.append(parse_bchange(t, bc, bl))
    dec = read_decisions(path, repo_root, clean, outside, first_task)
    errors = lint(plan, view, clean, outside, review_focus, labels, bchanges, secs, dec, repo)
    roadmap, rm_errors = find_roadmap(path)
    errors.extend(rm_errors)
    for it in view.decisions:
        it.choice = not no_choice(it, dec)
    flags = list(plan.flags)       # body flags: informational, never errors
    areas = _areas(plan, base_paths)
    phase_edges, phase_chain = _phase_graph(plan, view.phases)
    # an accent that lands on most phases marks nothing: shown only while the chain is a minority
    accent = 2 * len(phase_chain) <= len(view.phases)
    for k, p in enumerate(view.phases):
        p.on_chain = accent and k in phase_chain
    n_groups = len({f.rule for f in flags})
    counts = {"tasks": len(plan.tasks), "files": len(plan.rows), "tests": plan.counts.get("tests", 0),
              "flags": len(flags), "flag_groups": n_groups, "decisions": len(view.decisions),
              "choices": sum(1 for it in view.decisions if it.choice),
              "overruled": sum(1 for it in view.decisions if "overruled" in it.markers),
              "added": sum(1 for it in view.decisions if "added" in it.markers),
              "defaults": sum(1 for it in view.decisions if "default" in it.markers),
              "inherited": sum(1 for it in view.decisions if "inherited" in it.markers),
              "manual_steps": len(view.steps), "assumptions": len(view.assumptions),
              "out_of_scope": len(view.out_of_scope), "behavior_changes": len(merged_bchanges(bchanges)),
              "behavior_change_lines": len(bchanges), "risks": len(view.risks),
              "phases": len(view.phases), "terms": len(view.terms), "areas": len(areas),
              "diagrams": len(view.diagrams), "errors": len(errors),
              "longest_chain": len(plan.chain), "review_focus": len(review_focus)}
    headline = view.headline if (view.present and view.headline) else (plan.heading or plan.title)
    return Model(plan, view, review_focus, (gc[1], gc[2]) if gc else (0, 0), labels, bchanges, errors,
                 flags, counts, areas, phase_edges, phase_chain, plan.title, headline, base_paths, dec, roadmap)


def load(path: str, display_path: Optional[str] = None, repo_root: Optional[str] = None,
         base: Optional[str] = None) -> Model:
    """``repo_root`` (default: the git root above ``path``) resolves bare names in Files lists and diagram
    node labels / `%% file` paths that no Files list names; ``base`` is the commit the plan starts
    from (see --base)."""
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8", "surrogateescape")
    return build(text, path, display_path or core._default_display_path(path), repo_root or core.git_root(path), base)


# --------------------------------------------------------------------------- progress file

TASK_STATES = ("queued", "running", "review", "fixing", "done", "failed", "blocked", "question", "skipped")
RUN_STATES = ("run_started", "final_review", "run_done", "run_stopped")
ACTIVE_STATES = ("running", "review", "fixing")
SEVERITIES = ("critical", "high", "medium", "low")
LIM_NOTE = 12


@dataclass
class Progress:
    """A run as its progress file records it, over the plan's tasks."""
    tasks: Dict[int, dict]         # task n -> {state, commit, verdict, summary, findings, tests, round, note}, each from the latest event that set it
    total: int                     # distinct task numbers in the plan
    counts: Dict[str, int]         # task state -> plan tasks whose latest event has it
    state: Optional[str]           # run state; None before any run event
    current: Optional[int]         # the task running, in review or fixing
    started: Optional[str]         # `t` of the latest run_started
    base: Optional[str]            # its `base`
    updated: Optional[str]         # `t` of the last event read
    events: int                    # events read (malformed lines excluded)


def _count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def parse_progress(text: str) -> Tuple[List[dict], List[str]]:
    """The events of a progress JSONL text, in file order, with only the known keys, and one warning
    per line skipped (not a JSON object; `t`, `task` or `state` missing or invalid) or trimmed (an
    optional value of the wrong type, dropped)."""
    events: List[dict] = []
    warns: List[str] = []
    for k, raw in enumerate(text.split("\n"), 1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            warns.append("progress: line %d: not JSON, skipped" % k)
            continue
        if not isinstance(obj, dict):
            warns.append("progress: line %d: not a JSON object, skipped" % k)
            continue
        t, task, state = obj.get("t"), obj.get("task"), obj.get("state")
        why = ""
        if not isinstance(t, str) or not t.strip():
            why = "no `t`"
        elif "task" not in obj:
            why = "no `task`"
        elif task is not None and not (_count(task) and task > 0):
            why = "`task` is not a task number or null"
        elif task is not None and state not in TASK_STATES:
            why = "task state %s unknown" % json.dumps(state)
        elif task is None and state not in RUN_STATES:
            why = "run state %s unknown" % json.dumps(state)
        if why:
            warns.append("progress: line %d: %s, skipped" % (k, why))
            continue
        ev = {"t": t.strip(), "task": task, "state": state}
        bad = []
        for key in ("commit", "verdict", "note", "base", "summary", "tests"):
            v = obj.get(key)
            if v is None:
                continue
            if isinstance(v, str) and v.strip():
                ev[key] = " ".join(v.split())
            else:
                bad.append(key)
        if obj.get("round") is not None:
            if _count(obj["round"]):
                ev["round"] = obj["round"]
            else:
                bad.append("round")
        f = obj.get("findings")
        if f is not None:
            if isinstance(f, dict) and all(_count(f.get(s, 0)) for s in SEVERITIES):
                ev["findings"] = {s: f.get(s, 0) for s in SEVERITIES}
            else:
                bad.append("findings")
        if bad:
            warns.append("progress: line %d: invalid %s ignored" % (k, ", ".join("`%s`" % b for b in bad)))
        events.append(ev)
    return events, warns


def summarize_progress(events: List[dict], task_ns: List[int]) -> Tuple[Progress, List[str]]:
    """Each plan task's state and the run-level state. A task's latest event sets its state and every
    key it carries; a key it leaves out keeps its earlier value. Events for task numbers the plan
    does not have are ignored (one warning per number). `started` is the first run_started. A
    run_done / run_stopped / final_review followed by task events reads as a resumed run."""
    plan_ns = list(dict.fromkeys(task_ns))
    known = set(plan_ns)
    warns: List[str] = []
    cur: Dict[int, dict] = {}
    at: Dict[int, int] = {}          # task n -> index of its latest event
    unknown: List[int] = []
    last_task = last_run = -1
    run_ev: Optional[dict] = None
    started = base = None
    for i, e in enumerate(events):
        if e["task"] is None:
            run_ev, last_run = e, i
            if e["state"] == "run_started" and started is None:
                started, base = e["t"], e.get("base")
            continue
        n = e["task"]
        if n not in known:
            if n not in unknown:
                unknown.append(n)
                warns.append("progress: task %d is not in the plan, ignored" % n)
            continue
        row = cur.setdefault(n, {"state": None, "commit": None, "verdict": None, "findings": None, "round": None,
                                 "note": None, "summary": None, "tests": None})
        row["state"] = e["state"]
        for key in ("commit", "verdict", "findings", "round", "note", "summary", "tests"):
            if key in e:
                row[key] = e[key]
        at[n] = last_task = i
    state = run_ev["state"] if run_ev else None
    if state in ("final_review", "run_done", "run_stopped") and last_task > last_run:
        state = "run_started"
    current = None
    if state not in ("run_done", "run_stopped"):
        active = [(at[n], n) for n, row in cur.items() if row["state"] in ACTIVE_STATES]
        if active:
            current = max(active)[1]
    counts = {s: 0 for s in TASK_STATES}
    tasks = {n: cur[n] for n in plan_ns if n in cur}
    for row in tasks.values():
        counts[row["state"]] += 1
    return Progress(tasks, len(plan_ns), counts, state, current, started, base,
                    events[-1]["t"] if events else None, len(events)), warns


def load_progress(path: str, m: Model) -> Tuple[Progress, List[str]]:
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8", "replace")
    events, warns = parse_progress(text)
    pr, more = summarize_progress(events, [t.n for t in m.plan.tasks])
    return pr, warns + more


# --------------------------------------------------------------------------- roadmap

RE_RM_TITLE = re.compile(r"^#[ \t]+(.+?)[ \t]+·[ \t]+roadmap[ \t]*$")
RE_RM_STAGE = re.compile(r"^-[ \t]+(S\d+)[ \t]+(.+?)[ \t]+·[ \t]+(?:plan:[ \t]*(\S+)|(done)(?:[ \t]+(\d{4}-\d{2}-\d{2}))?"
                         r"|(next|later|deferred))[ \t]*$")
RE_RM_INFO = re.compile(r"^[ \t]{2,}-[ \t]+(\S.*?)[ \t]*$")
RE_RM_STAGE_LIKE = re.compile(r"^-[ \t]+S\d+[ \t]")
ROADMAP_SUFFIX = ".roadmap.md"


@dataclass
class Stage:
    """One `- S<k> <label> · <plan: stem | done [date] | next | later | deferred>` line of a roadmap."""
    id: str
    label: str
    plan: Optional[str]            # the plan stem after `plan:`
    written: Optional[str]         # `done`, `next`, `later` or `deferred`; None for a `plan:` stage
    date: Optional[str]            # the date after `done`
    info: str                      # its indented `  - ` lines, joined with spaces
    line: int                      # 1-based, in the roadmap file


@dataclass
class Roadmap:
    """The `<project>.roadmap.md` in a plan's folder that names the plan on a `plan:` stage."""
    project: str
    path: str                      # absolute path of the roadmap file
    stem: str                      # the plan it attached to (base name without `.md`)
    stages: List[Stage]


def _read_lines(path: str) -> List[str]:
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8", "surrogateescape")
    if text.startswith("﻿"):
        text = text[1:]
    return [l[:-1] if l.endswith("\r") else l for l in text.split("\n")]


def parse_roadmap(path: str, stem: str) -> Tuple[Roadmap, List[Err]]:
    """The roadmap at `path`, attached to plan `stem`, and its lint errors; the stages that parsed
    are kept even when errors exist."""
    name = os.path.basename(path)
    folder = os.path.dirname(path)
    errors: List[Err] = []

    def err(line: int, rule: str, what: str, text: str, words: Optional[int] = None) -> None:
        errors.append(Err(line, rule, "%s: %s" % (name, what), text, words))

    project = ""
    stages: List[Stage] = []
    info_at: Dict[int, Tuple[int, str]] = {}     # stage index -> (line, text) of its first info line
    seen_plans: set = set()
    titled = False
    k = 0                                        # stage lines so far, malformed `- S<n> ` lines included
    for ln, raw in enumerate(_read_lines(path), 1):
        text = raw.strip()
        if not text:
            continue
        if not titled:
            titled = True
            mt = RE_RM_TITLE.match(raw)
            if mt:
                project = mt.group(1)
            else:
                err(ln, "roadmap-title", "first line is not `# <project> · roadmap`", text)
            continue
        ms = RE_RM_STAGE.match(raw)
        if ms:
            k += 1
            sid, label, plan, done, date, later = ms.groups()
            if sid != "S%d" % k:
                err(ln, "roadmap-id", "stage %d has id %s, not S%d" % (k, sid, k), text)
            w = count_words(label)
            if w > LIM_PHASE:
                err(ln, "roadmap-label-length", "stage label over %d words" % LIM_PHASE, text, w)
            if plan is not None:
                # a stem is a bare file name: `../x` would name a plan outside the folder and
                # `./x` would alias one another stage names
                if "/" in plan or "\\" in plan or not os.path.isfile(os.path.join(folder, plan + ".md")):
                    err(ln, "roadmap-plan-unknown", "no plan %s.md in the roadmap's folder" % plan, text)
                if plan in seen_plans:
                    err(ln, "roadmap-duplicate", "plan %s is already named by an earlier stage" % plan, text)
                seen_plans.add(plan)
            stages.append(Stage(sid, label, plan, done or later, date, "", ln))
            continue
        mi = RE_RM_INFO.match(raw)
        if mi and stages:
            st = stages[-1]
            st.info = (st.info + " " + mi.group(1)) if st.info else mi.group(1)
            info_at.setdefault(len(stages) - 1, (ln, text))
            continue
        what = "info line before the first stage" if mi else \
            "not a stage line `- S<k> <label> · plan: <stem> | done [date] | next | later | deferred`"
        if RE_RM_STAGE_LIKE.match(raw):
            k += 1          # a malformed stage line keeps its place: the stages after it keep their ids
        err(ln, "roadmap-format", what, text)
    for i, st in enumerate(stages):
        if not st.info:
            continue
        ln, text = info_at[i]
        w, s = count_words(st.info), count_sentences(st.info)
        if w > LIM_INFO:
            err(ln, "roadmap-info-length", "%s info over %d words" % (st.id, LIM_INFO), text, w)
        elif s > LIM_SENTENCES:
            err(ln, "roadmap-info-length", "%s info over %d sentences" % (st.id, LIM_SENTENCES), text)
    errors.sort(key=lambda e: e.line)
    return Roadmap(project, os.path.abspath(path), stem, stages), errors


def find_roadmap(plan_path: str) -> Tuple[Optional[Roadmap], List[Err]]:
    """The one `*.roadmap.md` in the plan's folder that names the plan on a `plan:` stage, parsed,
    with its lint errors. None when no roadmap names it; two or more that name it are refused."""
    if not os.path.isfile(plan_path):
        return None, []
    base = os.path.basename(plan_path)
    stem = base[:-3] if base.endswith(".md") else base
    folder = os.path.dirname(os.path.abspath(plan_path))
    names_plan = re.compile(r"^-[ \t]+S\d+[ \t].*·[ \t]*plan:[ \t]*%s[ \t]*$" % re.escape(stem))
    found: List[str] = []
    for fn in sorted(os.listdir(folder)):
        p = os.path.join(folder, fn)
        if not fn.endswith(ROADMAP_SUFFIX) or not os.path.isfile(p):
            continue
        if any(names_plan.match(l) for l in _read_lines(p)):     # an unreadable roadmap raises
            found.append(p)
    if not found:
        return None, []
    if len(found) > 1:
        names = ", ".join(os.path.basename(p) for p in found)
        return None, [Err(1, "roadmap-ambiguous", "%s each name plan %s; keep one" % (names, stem))]
    return parse_roadmap(found[0], stem)


ROADMAP_STATES = ("done", "running", "stopped", "planned", "next", "later", "deferred")


@dataclass
class StageState:
    """A roadmap stage with the state its chip shows: a written stage keeps its word, a plan stage
    follows its run folder (or the page's own progress, for the plan the page renders)."""
    stage: Stage
    state: str                     # one of ROADMAP_STATES
    done: Optional[int]            # tasks done in the stage's run; None before any event
    total: Optional[int]           # tasks in that run; None before any event
    active: bool                   # the stage is the plan this page renders
    progress: Optional[Progress]   # the run it was read from


def runs_root(folder: str) -> Optional[str]:
    """`plan_runs` in the git common dir of the repository holding `folder`; None outside git."""
    try:
        r = subprocess.run(["git", "-C", folder, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return os.path.join(r.stdout.decode("utf-8", "surrogateescape").strip(), "plan_runs")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def run_progress(run_dir: str, warned: Optional[set] = None) -> Optional[Progress]:
    """The run recorded in `run_dir`, over the tasks its run.json lists (else the tasks its events
    name); None when it has no progress file, or that file cannot be read (one `roadmap:` warning,
    skipped when its path is already in `warned`; the path is then added to `warned`).
    Parse warnings are dropped: another stage's run file is its own page's business. The two files
    are read one after the other: a carry-over between the reads can mis-show this stage until the
    next render."""
    path = os.path.join(run_dir, "progress.jsonl")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8", "replace")
    except OSError as e:
        if warned is None or path not in warned:
            print("roadmap: %s: %s" % (path, e.strerror or e), file=sys.stderr)
        if warned is not None:
            warned.add(path)
        return None
    events, _ = parse_progress(text)
    task_ns: Optional[List[int]] = None
    try:
        with open(os.path.join(run_dir, "run.json"), "rb") as fh:
            run = json.loads(fh.read().decode("utf-8", "replace"))
        if isinstance(run, dict) and isinstance(run.get("tasks"), list):
            task_ns = [t["n"] for t in run["tasks"] if isinstance(t, dict) and _is_int(t.get("n"))]
    except (OSError, ValueError):
        task_ns = None
    if task_ns is None:
        task_ns = list(dict.fromkeys(e["task"] for e in events if e["task"] is not None))
    return summarize_progress(events, task_ns)[0]


def state_of(pr: Optional[Progress]) -> str:
    """A plan stage's chip state from its run: planned before any event, then done, stopped or running."""
    if pr is None or pr.events == 0:
        return "planned"
    if pr.state == "run_done":
        return "done"
    if pr.state == "run_stopped":
        return "stopped"
    return "running"


def stage_states(m: Model, progress: Optional[Progress] = None) -> List[StageState]:
    """Each roadmap stage's state, in roadmap order; [] without a roadmap. Only
    `plan_runs/<stem>/` is read, never a set-aside `plan_runs/<stem>.<sha8>/`. An unreadable
    progress file is warned about once per model (`m.roadmap_warned`), so a page and sidecar
    rendered from one model print one warning."""
    rm = m.roadmap
    if rm is None:
        return []
    root = runs_root(os.path.dirname(rm.path))
    out: List[StageState] = []
    for st in rm.stages:
        if st.plan is None:
            out.append(StageState(st, st.written, None, None, False, None))
            continue
        active = st.plan == rm.stem
        pr: Optional[Progress] = None
        if active and progress is not None:
            pr = progress
        elif root:
            pr = run_progress(os.path.join(root, st.plan), m.roadmap_warned)
        if pr is not None and pr.events:
            done, total = pr.counts["done"], pr.total
        else:
            done = total = None
        out.append(StageState(st, state_of(pr), done, total, active, pr))
    return out


# --------------------------------------------------------------------------- HTML helpers

def icon(name: str, cls: str = "ic") -> str:
    return ('<svg class="%s" viewBox="0 0 24 24" aria-hidden="true" focusable="false">%s</svg>'
            % (cls, ICONS[name]))


def inline(s: str) -> str:
    return core.md_inline(s or "")


class Page:
    """Popovers and term first-use bookkeeping while the page is written in reading order."""

    def __init__(self, m: Model):
        self.m = m
        self.pops: List[Tuple[str, str, str]] = []      # (id, html, extra attrs)
        self.ids: set = set()
        self.terms = []
        for k, tm in enumerate(m.view.terms):
            rx = term_regex(tm.term) if (tm.ok and tm.term) else None
            if rx is not None:
                self.terms.append({"k": k, "term": tm.term, "def": tm.definition, "re": rx, "used": False})

    def pid(self, base: str) -> str:
        base = "p-" + re.sub(r"[^\w\-]", "-", base)
        pid, k = base, 1
        while pid in self.ids:
            k += 1
            pid = "%s-%d" % (base, k)
        self.ids.add(pid)
        return pid

    def pop(self, base: str, body_html: str, about: str, extra: str = "") -> str:
        """Register a popover; return its ⓘ trigger button."""
        pid = self.pid(base)
        self.pops.append((pid, body_html, extra))
        return ('<button type="button" class="info" popovertarget="%s" aria-label="about %s">%s</button>'
                % (pid, esc(plain(about))[:120], icon("info")))

    def node_pop(self, base: str, body_html: str) -> str:
        pid = self.pid(base)
        self.pops.append((pid, body_html, ""))
        return pid

    def terms_in(self, h: str) -> str:
        """Rendered HTML ``h`` with the first visible use of each term not yet shown wrapped in a
        dotted-underline button that opens the definition. Text inside <code> is never wrapped."""
        if not h or not any(not t["used"] for t in self.terms):
            return h
        parts = re.split(r"(<[^>]+>)", h)
        in_code = 0
        for i, p in enumerate(parts):
            if p.startswith("<"):
                low = p.lower()
                if low.startswith("<code"):
                    in_code += 1
                elif low.startswith("</code"):
                    in_code = max(0, in_code - 1)
                continue
            if p and not in_code:
                parts[i] = self._wrap(p)
        return "".join(parts)

    def _wrap(self, s: str) -> str:
        hits = []
        for t in self.terms:
            if t["used"]:
                continue
            mm = t["re"].search(s)
            if mm:
                hits.append((mm.start(), mm.end(), t))
        out, at = [], 0
        for a, b, t in sorted(hits, key=lambda x: (x[0], -x[1])):
            if a < at:
                continue
            t["used"] = True
            pid = self.pid("term-%d" % t["k"])
            self.pops.append((pid, "<b>%s</b> · %s" % (inline(t["term"]), inline(t["def"])), ""))
            out.append(s[at:a])
            out.append('<button type="button" class="tm" popovertarget="%s">%s</button>' % (pid, s[a:b]))
            at = b
        out.append(s[at:])
        return "".join(out)


def id_tag(it: Item) -> str:
    """The decisions-file id as a small tag beside the row label (never inside the counted label)."""
    return '<span class="rid">%s</span>' % esc(it.id) if it.id else ""


def task_chip(m: Model, n: int) -> str:
    if n in m.plan.task_by_n:
        return '<a class="tc" href="#task-%d">#%d</a>' % (n, n)
    return '<span class="tc bad">#%d</span>' % n


def chips(m: Model, ns: List[int]) -> str:
    if not ns:
        return ""
    return '<span class="chips">%s</span>' % "".join(task_chip(m, n) for n in ns)


def verbatim_html(lines: List[str]) -> str:
    """Plan lines exactly as given (each + newline): prose in .vt blocks, fenced code in
    nested closed folds. The text of every .vt, in order, is the input byte for byte."""
    out: List[str] = []
    buf: List[str] = []

    def flush():
        if buf:
            out.append('<div class="vt">%s</div>' % vesc("".join(l + "\n" for l in buf)))
            del buf[:]

    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        fo = core._fence_open(line[:-1] if line.endswith("\r") else line)
        if fo:
            j = i + 1
            while j < n and not core._fence_close(lines[j][:-1] if lines[j].endswith("\r") else lines[j], fo[1], fo[2]):
                j += 1
            block = lines[i:j + 1] if j < n else lines[i:]
            flush()
            info = fo[3]
            lang = re.sub(r"[^\w+\-.#]", "", info.split()[0]).lower() if info.split() else ""
            body = block[1:-1] if j < n else block[1:]
            bits = [esc(lang or "text"), plural(len(body), "line")]
            if body:
                pm = core.RE_PATH_COMMENT.match(body[0])
                if pm:
                    bits.append("<code>%s</code>" % esc(pm.group(1)))
            out.append('<details class="cf"><summary>%s</summary><div class="vt vc">%s</div></details>'
                       % (" · ".join(bits), vesc("".join(l + "\n" for l in block))))
            i = j + 1 if j < n else n
            continue
        buf.append(line)
        i += 1
    flush()
    return "".join(out)


def outside_paths(text: str) -> List[str]:
    return [m.group(1) for m in RE_OUTSIDE_PATH.finditer(text or "")]


# --------------------------------------------------------------------------- page sections

def node_popup(md: MDiagram, nid: str, base: Optional[set] = None) -> Optional[str]:
    """An Architecture node's popup HTML: its written `%% ⓘ` text (verbatim) for a node that is
    not one repo file, else the computed `<repo path> · created #n · modified #m` line for the one file it
    stands for. Workflow steps get none (the caption's task chip carries the trace)."""
    if md.block != "architecture":
        return None
    if nid in md.info:
        return inline(md.info[nid][0])
    if nid in md.symbols:
        what = ("new symbol" if nid in md.new else "changed symbol" if nid in md.changed else
                "gone with its file" if nid in md.gone else "symbol")
        rest = computed_info(md.files[nid], md.file_rows.get(nid), base).split(" · ", 1)[1]
        return "<code>%s::%s</code> · %s · %s" % (esc(md.files[nid]), esc(md.symbols[nid]), what, rest)
    if nid in md.files:
        return computed_info(md.files[nid], md.file_rows.get(nid), base)
    return None


def figure_key(md: MDiagram) -> str:
    """The key under one figure: only the marks that figure shows."""
    bits = []
    if md.new:
        bits.append('<span class="sw new" aria-hidden="true"></span>accent = new')
    if md.changed:
        bits.append('<span class="sw mod" aria-hidden="true"></span>tinted = changed')
    if md.gone:
        bits.append('<span class="sw gone" aria-hidden="true"></span>dashed box = gone')
    if md.block == "workflow" and any(e.dashed for e in md.edges):
        bits.append("dashed arrow = failure or optional path")
    return '<div class="key">%s</div>' % " · ".join(bits) if bits else ""


def _figure(pg: Page, m: Model, md: MDiagram) -> str:
    info_map = {}
    for nid in list(md.nodes) + [s for s in md.subgraphs if s not in md.nodes]:
        body = node_popup(md, nid, m.base)
        if body is not None:
            info_map[nid] = pg.node_pop("n-" + nid, body)
    side = ' data-side="%s"' % md.side if md.side else ""
    cap = md.claim
    tail = chips(m, md.tasks) if md.block == "workflow" else ""
    return ('<figure class="dg" data-m="diagram" data-kind="%s"%s data-label="%s" data-infomap="%s">'
            '<figcaption data-m="title"%s>%s%s</figcaption>'
            '<div class="mm-box"><pre class="mm-src" data-m="verbatim">%s</pre><div class="mm-out"></div></div>'
            '%s</figure>'
            % (md.block, side, esc(plain(cap)), esc(json.dumps(info_map)), side,
               pg.terms_in(inline(cap)) or esc(md.block), tail, esc(mermaid_page_source(md)), figure_key(md)))


def _gen_figure(pg: Page, kind: str, caption: str, source: str, info_map: Dict[str, str],
                link_map: Optional[Dict[str, str]] = None, key: str = "") -> str:
    links = ' data-linkmap="%s"' % esc(json.dumps(link_map)) if link_map else ""
    return ('<figure class="dg" data-m="diagram" data-kind="%s" data-label="%s" data-infomap="%s"%s>'
            '<figcaption data-m="title">%s</figcaption>'
            '<div class="mm-box"><pre class="mm-src" data-m="verbatim">%s</pre><div class="mm-out"></div></div>'
            '%s</figure>' % (kind, esc(caption), esc(json.dumps(info_map)), links, esc(caption), esc(source),
                             '<div class="key">%s</div>' % key if key else ""))


def _words_head(s: str, k: int) -> str:
    ws = plain(s).split()
    return " ".join(ws[:k]) + ("…" if len(ws) > k else "")


def chain_accent(m: Model) -> bool:
    """The longest chain is accented (build graph and phase steps) only while it spans at most
    half the phases; a plan with no phases accents any chain of two or more tasks."""
    if len(m.plan.chain) < 2:
        return False
    return not m.view.phases or 2 * len(m.phase_chain) <= len(m.view.phases)


def _task_graph_source(pg: Page, m: Model) -> Tuple[str, Dict[str, str]]:
    """The task graph (transitive reduction) and, per node, the task row it links to."""
    plan = m.plan
    out = ["flowchart TB"]
    links: Dict[str, str] = {}
    ids: Dict[int, str] = {}
    for t in plan.tasks:
        if t.n in ids:
            continue
        ids[t.n] = "pv_t_%d" % t.n
        label = m.labels[t.n][0]
        out.append('  %s["%s"]' % (ids[t.n], core.mermaid_label("#%d %s" % (t.n, _words_head(label, 3)))))
        links[ids[t.n]] = "task-%d" % t.n
    chain_pairs = set(zip(plan.chain, plan.chain[1:]))
    chain_links = []
    for j, (u, v) in enumerate(plan.graph_edges):
        out.append("  %s --> %s" % (ids[u], ids[v]))
        if (u, v) in chain_pairs:
            chain_links.append(j)
    if not plan.graph_edges and len(ids) > 1:
        order = list(ids)
        for a, b in zip(order, order[1:]):
            out.append("  %s ~~~ %s" % (ids[a], ids[b]))
    if chain_accent(m):
        out.append("  classDef pvchain stroke:%s,stroke-width:2px" % LIGHT_ACCENT)
        out.append("  class %s pvchain" % ",".join(ids[x] for x in plan.chain))
        if chain_links:
            out.append("  linkStyle %s stroke:%s,stroke-width:2px" % (",".join(map(str, chain_links)), LIGHT_ACCENT))
    return "\n".join(out), links


def _kind_icon(kinds: List[str]) -> Tuple[str, str]:
    if "D" in kinds:
        return "file-x", "del"
    if "T" in kinds:
        return "flask-conical", ""
    if "C" in kinds:
        return "file-plus", ""
    return "file-pen", ""


def flag_popup(texts: List[str], fs: List["core.Flag"]) -> str:
    """A flag group's popup: the offending paths/text in code (1 word each), then plan lines,
    cut to fit the 40-word popup limit; the full list is in the sidecar."""
    budget = LIM_INFO - 4
    shown = texts[:budget]
    rest = len(texts) - len(shown)
    body = " ".join("<code>%s</code>" % esc(x) for x in shown)
    if rest:
        body += " · +%d more" % rest
    left = budget - len(shown) - (2 if rest else 0)
    if left > 1:
        lines = ["L%d" % f.line for f in fs]
        body += " · " + " ".join(lines[:left]) + (" …" if len(lines) > left else "")
    return body


def fits_popup(text: str) -> bool:
    return count_words(text) <= LIM_INFO and count_sentences(text) <= LIM_SENTENCES


def _sec(sid: str, title: str, body: str, actions: str = "") -> str:
    h = '<h2 data-m="title">%s</h2>' % esc(title)
    if actions:
        h = '<div class="sh2">%s<div class="acts">%s</div></div>' % (h, actions)
    return '<section class="sec" id="%s">%s%s</section>\n' % (sid, h, body)


STATE_WORD = {"review": "in review"}
RE_WHEN = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?[0-5]\d)?$")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
TASK_KEY = "state · commit · verdict · findings critical/high/medium/low · tests · fix round · note"


def _when(t: str, tz: Optional[datetime.tzinfo] = None) -> str:
    """A progress time as the page prints it. With a zone: in `tz` (default: this machine's zone)
    on a 12-hour clock, `Sep 24, 9:40 AM PDT`; the page script (`TIME_JS`) rewrites it into the
    viewer's zone. Without a zone: `2026-09-24 16:40`, as written. Anything else: unchanged."""
    mm = RE_WHEN.match(t)
    if not mm:
        return t
    day, hh, mi, zone = mm.groups()
    if not zone:
        return "%s %s:%s" % (day, hh, mi)
    sign, z = (-1 if zone[0] == "-" else 1), zone[1:].replace(":", "")
    off = datetime.timedelta(0) if zone == "Z" else sign * datetime.timedelta(hours=int(z[:2]), minutes=int(z[2:]))
    try:
        at = datetime.datetime.strptime("%s %s:%s" % (day, hh, mi), "%Y-%m-%d %H:%M")
        at = at.replace(tzinfo=datetime.timezone(off)).astimezone(tz)
    except (ValueError, OverflowError):      # month 13, hour 25, offset of 24 h or more, year 1 or 9999
        return t
    return "%s %d, %d:%02d %s %s" % (MONTHS[at.month - 1], at.day, at.hour % 12 or 12, at.minute,
                                     "AM" if at.hour < 12 else "PM", at.tzname())


# A zoned `<time datetime>` in the viewer's own zone, as `_when` prints it; null = keep the text.
# Parsed field by field like RE_WHEN (`new Date(s)` rolls Feb 30 over to Mar 2). Intl's en-US names
# US zones (`PDT`) and prints others as offsets (`GMT+9`).
TIME_JS = r"""
function localTime(s){
  var m=/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:(Z)|([+-])(\d{2}):?([0-5]\d))$/.exec(s);
  if(!m){return null;}
  var f=m.slice(1,6).map(Number),wall=new Date(Date.UTC(f[0],f[1]-1,f[2],f[3],f[4]));
  if(wall.getUTCFullYear()!==f[0]||wall.getUTCMonth()!==f[1]-1||wall.getUTCDate()!==f[2]||
     wall.getUTCHours()!==f[3]||wall.getUTCMinutes()!==f[4]){return null;}
  var off=m[6]?0:(m[7]==='-'?-1:1)*(Number(m[8])*60+Number(m[9]));
  if(Math.abs(off)>=1440){return null;}
  return new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',
    hour12:true,timeZoneName:'short'}).format(new Date(wall.getTime()-off*60000)).replace(/\s/g,' ');
}
"""


def progress_line(pr: Progress, task_ns: List[int]) -> str:
    """Under the tiles: `k of n done`, the current task, failures, the run state, the last update,
    and a static bar with one segment per task in plan order."""
    c = pr.counts
    parts = [("%d of %d done" % (c["done"], pr.total), "")]      # (text, extra class); a part never wraps inside
    if pr.current is not None:
        e = pr.tasks[pr.current]
        s = "Task %d %s" % (pr.current, STATE_WORD.get(e["state"], e["state"]))
        if e["state"] == "fixing" and e["round"]:
            s += ", round %d" % e["round"]
        parts.append((s, ""))
    for key in ("failed", "blocked"):
        if c[key]:
            parts.append(("%d %s" % (c[key], key), " pg-bad"))
    if c["question"] and pr.current is None:
        n = c["question"]
        parts.append(("%d question%s" % (n, "" if n == 1 else "s"), " pg-warn"))
    if c["skipped"]:
        parts.append(("%d skipped" % c["skipped"], ""))
    if pr.state == "final_review":
        parts.append(("final review", ""))
    elif pr.state == "run_done":
        parts.append(("run done", ""))
    elif pr.state == "run_stopped":
        parts.append(("run stopped", " pg-bad"))
    elif not pr.events:
        parts.append(("not started", ""))
    txt = " · ".join('<span class="pg-p%s">%s</span>' % (cls, esc(s)) for s, cls in parts)
    upd = ('<span class="pg-u">updated <time datetime="%s">%s</time></span>' % (esc(pr.updated), esc(_when(pr.updated)))
           if pr.updated else "")
    segs = "".join('<span class="pg-seg %s"></span>' % (pr.tasks[n]["state"] if n in pr.tasks else "none")
                   for n in dict.fromkeys(task_ns))
    return ('<div class="pg" data-m="progress" data-pg><div class="pg-top"><span class="al">progress</span>'
            '<span class="pg-t">%s</span>%s</div><div class="pg-bar" aria-hidden="true">%s</div></div>'
            % (txt, upd, segs))


def progress_phase(pr: Progress, p: Phase) -> str:
    """`k/n done` under a phase name; the check icon when all its tasks are done."""
    ns = list(dict.fromkeys(p.tasks))
    if not ns:
        return ""
    k = sum(1 for n in ns if n in pr.tasks and pr.tasks[n]["state"] == "done")
    return '<div class="pg-k" data-pg>%s%d/%d done</div>' % (icon("check") if k == len(ns) else "", k, len(ns))


RE_TEST_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped)")


def tests_tag(tests: str) -> str:
    """A test result line's tag: its first two `<int> <word>` counts joined by `, `; without a
    count, its first 3 words."""
    counts = ["%s %s" % m.groups() for m in RE_TEST_COUNT.finditer(tests)][:2]
    return ", ".join(counts) if counts else " ".join(tests.split()[:3])


def progress_task(pr: Progress, n: int) -> str:
    """A task row's state chip, short commit, verdict (review summary on hover), finding counts,
    test tag (the full test line on hover), fix round and note."""
    e = pr.tasks.get(n)
    if e is None:
        return ""
    st = e["state"]
    ic = icon("check") if st == "done" else (icon("x") if st in ("failed", "blocked") else "")
    parts = ['<span class="pg-st %s">%s%s</span>' % (st, ic, esc(STATE_WORD.get(st, st)))]
    if e["commit"]:
        parts.append("<code>%s</code>" % esc(e["commit"][:7]))
    if e["verdict"]:
        hover = ' title="%s"' % esc(e["summary"]) if e.get("summary") else ""
        parts.append('<span class="pg-v"%s>%s</span>' % (hover, esc(e["verdict"])))
    if e["findings"]:
        parts.append('<span class="pg-f" title="critical/high/medium/low">%s</span>'
                     % "/".join(str(e["findings"][s]) for s in SEVERITIES))
    if e.get("tests"):
        parts.append('<span class="pg-t" title="%s">%s</span>' % (esc(e["tests"]), esc(tests_tag(e["tests"]))))
    if e["round"]:
        parts.append("<span>round %d</span>" % e["round"])
    if e["note"]:
        parts.append('<span class="pg-n">%s</span>' % esc(_words_head(e["note"], LIM_NOTE)))
    return '<span class="pg-row" data-pg>%s</span>' % "".join(parts)


def roadmap_strip(pg: Page, m: Model, progress: Optional[Progress] = None) -> str:
    """The project's stages as one chip row (each part marked ``data-rm``); "" without a roadmap."""
    states = stage_states(m, progress)
    if not states:
        return ""
    lis = []
    for s in states:
        st = s.stage
        on = " on" if s.active else ""
        cur = ' aria-current="step"' if s.active else ""
        check = icon("check") if s.state == "done" else ""
        bar = ""
        if s.active and s.progress is not None and s.progress.events:
            segs = "".join('<span class="rm-seg %s"></span>' % s.progress.tasks.get(t.n, {}).get("state", "none")
                           for t in m.plan.tasks)
            bar = '<span class="rm-bar" aria-hidden="true">%s</span>' % segs
        count = ('<span class="rm-k">%d/%d</span>' % (s.done, s.total)
                 if s.state in ("running", "stopped") and s.done is not None else "")
        word = '<span class="rm-w">· %s</span>' % s.state if s.state != "done" else ""
        info = pg.pop("rm-" + st.id, inline(st.info), st.label, "data-rm") if st.info else ""
        lis.append('<li class="rm-c %s%s" data-state="%s"%s>%s<span data-m="label">%s</span>%s%s%s%s</li>'
                   % (s.state, on, s.state, cur, check, inline(st.label), bar, count, word, info))
    project = esc(m.roadmap.project)
    return ('<nav class="rm" data-m="roadmap" data-rm aria-label="%s roadmap"><span class="rm-l">%s · roadmap</span>'
            '<ol class="rm-s">%s</ol></nav>' % (project, project, "".join(lis)))


def render_html(m: Model, progress: Optional[Progress] = None) -> str:
    """The page. With ``progress`` the overlay parts (each marked ``data-pg``) are inserted; outside
    the roadmap strip nothing else changes. With a roadmap attached, ``progress`` also sets the
    active stage's chip (its state, ``rm-k`` count and ``rm-bar`` segments, inside ``data-rm``), so
    removing the ``data-pg`` parts restores the page only for a plan without a roadmap."""
    pr = progress
    pg = Page(m)
    plan, view, c = m.plan, m.view, m.counts
    P: List[str] = []
    P.append("<title>%s</title>\n" % esc(m.title))
    P.append('<link rel="stylesheet" href="%s">\n' % esc(FONT_HREF))
    P.append("<style>%s</style>\n" % CSS)
    strip = roadmap_strip(pg, m, pr)        # built before the header, so its popovers come first
    if strip:
        P.append("<style data-rm>%s</style>\n" % ROADMAP_CSS)
    if pr is not None:
        P.append("<style data-pg>%s</style>\n" % PROGRESS_CSS)
    P.append('<div class="pv" id="pv-top">\n')
    if strip:
        P.append(strip + "\n")

    # ---- header: eyebrow, headline, tiles (the plan's one path identity is in the footer)
    spec = plain(plan.fields.get("spec", ""))
    spec_path = spec.split()[0] if spec.split() else ""
    tiles = []
    for key, ic, label in (("tasks", "list-checks", "tasks"), ("files", "files", "files"),
                           ("tests", "flask-conical", "test functions"), ("flags", "flag", "flags")):
        n = c[key]
        warn = " warn" if key == "flags" and n > 0 else ""
        inner = '<span class="tn">%d</span><span class="tl">%s<span>%s</span></span>' % (n, icon(ic), label)
        if key == "flags" and n and m.flags:
            tiles.append('<a class="tile%s" data-m="tile" data-k="%s" href="#flags">%s</a>' % (warn, key, inner))
        else:
            tiles.append('<div class="tile%s" data-m="tile" data-k="%s">%s</div>' % (warn, key, inner))
    # the asked line: label and text are separate blocks (a flex row), no term underlines in the header
    asked = ""
    if view.present and (view.asked or "").strip():
        added = c["added"]      # decisions the user added beyond the Asked line
        asked = ('<div class="asked" data-m="asked"><span class="al">asked</span><span class="at">%s</span>%s</div>'
                 % (inline(view.asked), '<a class="ax" data-m="asked-added" href="#decisions">+ %d added</a>' % added
                    if added else ""))
    P.append('<header class="hd"><div class="eyebrow">plan · %s · <code>%s</code></div>'
             '<h1 data-m="headline">%s</h1>%s'
             '<div class="tiles" data-m="tiles">%s</div>%s</header>\n'
             % (esc(m.title), esc(plan.sha8), inline(m.headline), asked, "".join(tiles),
                progress_line(pr, [t.n for t in plan.tasks]) if pr is not None else ""))

    # ---- needs-you strip: what the reviewer decides or does, then what to check
    needs = []
    for key, ic, one, many, anchor in (("choices", "git-branch", "decision", "decisions", "decisions"),
                                       ("manual_steps", "hand", "manual step", "manual steps", "steps"),
                                       ("assumptions", "circle-help", "assumption", "assumptions", "assumptions"),
                                       ("behavior_changes", "arrow-right-left", "behavior change",
                                        "behavior changes", "changes")):
        n = c[key]
        cls = "need" + ("" if n else " zero")
        inner = '%s<span data-m="label">%d %s</span>' % (icon(ic), n, one if n == 1 else many)
        if key == "behavior_changes":   # decisions and manual steps need the reviewer; the rest is to check
            needs.append('<span class="nl chk">check</span>')
        if n:
            needs.append('<a class="%s" href="#%s">%s</a>' % (cls, anchor, inner))
        else:
            needs.append('<span class="%s">%s</span>' % (cls, inner))
    P.append('<div class="needs" data-m="needs"><span class="nl">needs you</span>%s</div>\n' % "".join(needs))

    # ---- build phases stepper
    if view.phases:
        steps = []
        for k, p in enumerate(view.phases):
            steps.append('<li class="step%s"><div class="sn">%s<span data-m="label">%s</span>%s</div>%s%s</li>'
                         % (" chain" if p.on_chain else "", icon("layers"), inline(p.name), "",
                            progress_phase(pr, p) if pr is not None else "", chips(m, p.tasks)))
        key = "#n = task, runs in this order"
        if any(p.on_chain for p in view.phases):
            key += " · accent = longest chain"
        P.append('<section class="phases" id="phases" data-m="phases"><h2 data-m="title">%s in %s</h2>'
                 '<ol class="steps" style="--n:%d">%s</ol><div class="key">%s</div></section>\n'
                 % (plural(c["tasks"], "task"), plural(len(view.phases), "phase"), len(view.phases),
                    "".join(steps), esc(key)))
    else:
        P.append('<section class="phases" id="phases" data-m="phases"><h2 data-m="title">%s, no phases authored</h2>'
                 '<div class="key">no Plan View block</div></section>\n' % plural(c["tasks"], "task"))

    arch = [d for d in view.diagrams if d.block == "architecture"]
    work = [d for d in view.diagrams if d.block == "workflow"]
    nav = [("needs-you", "needs you")]
    if arch:
        nav.append(("architecture", "architecture"))
    if work:
        nav.append(("workflow", "workflow"))
    if len(plan.tasks) >= 2:
        nav.append(("build", "build order"))
    nav += [("files", "files"), ("risks", "risks"), ("tasks", "tasks")]
    if view.terms:
        nav.append(("terms", "terms"))
    P.append('<nav class="nav" aria-label="sections">%s</nav>\n'
             % "".join('<a href="#%s">%s</a>' % (a, esc(b)) for a, b in nav))
    P.append("<main>\n")

    # ---- needs you
    blocks = []
    if view.decisions:
        rows = []
        for k, it in enumerate(view.decisions):
            info = pg.pop("d-%d" % (k + 1), inline(it.detail), it.label) if it.subs else ""
            quiet = "" if it.choice else '<span class="tag">no real choice</span>'   # not counted as needing you
            marks = "".join('<span class="tag mk">%s</span>' % esc(MARK_PHRASE[k]) for k in it.markers)
            rows.append('<li class="row%s">%s%s<span class="rl"><span data-m="label">%s</span></span>%s%s%s%s</li>'
                        % ("" if it.choice else " quiet", icon("git-branch"), id_tag(it),
                           pg.terms_in(inline(it.label)), marks, quiet, chips(m, it.tasks), info))
        blocks.append('<div class="blk" id="decisions"><h3 data-m="title">%sDecisions</h3><ul class="rows">%s</ul></div>'
                      % (icon("git-branch"), "".join(rows)))
    if view.steps:
        rows = []
        for k, it in enumerate(view.steps):
            info = pg.pop("s-%d" % (k + 1), inline(it.detail), it.label) if it.subs else ""
            db = ""
            if outside_paths(it.text) or outside_paths(it.detail):
                db = '<span class="tag">%s<span>outside repo</span></span>' % icon("database")
            rows.append('<li class="row">%s<span class="rl"><span data-m="label">%s</span></span>%s%s%s</li>'
                        % (icon("hand"), pg.terms_in(inline(it.label)), db, chips(m, it.tasks), info))
        blocks.append('<div class="blk" id="steps"><h3 data-m="title">%sManual steps</h3><ul class="rows">%s</ul></div>'
                      % (icon("hand"), "".join(rows)))
    for items, bid, ic, title, pre in ((view.assumptions, "assumptions", "circle-help", "Assumptions", "a"),
                                       (view.out_of_scope, "out-of-scope", "ban", "Not in this plan", "o")):
        if not items:
            continue
        rows = []
        for k, it in enumerate(items):
            info = pg.pop("%s-%d" % (pre, k + 1), inline(it.detail), it.label) if it.subs else ""
            rows.append('<li class="row">%s%s<span class="rl"><span data-m="label">%s</span></span>%s%s</li>'
                        % (icon(ic), id_tag(it), pg.terms_in(inline(it.label)), chips(m, it.tasks), info))
        blocks.append('<div class="blk" id="%s"><h3 data-m="title">%s%s</h3><ul class="rows">%s</ul></div>'
                      % (bid, icon(ic), title, "".join(rows)))
    bc_rows = merged_bchanges(m.bchanges)
    if bc_rows:
        trs = []
        for bc, ns in bc_rows:
            if bc.ok:
                mark = '<span class="brk-m" aria-label="breaking">!</span>' if bc.breaking else ""
                trs.append('<tr%s><td>%s<span data-m="label">%s</span></td><td><span data-m="bc-old">%s</span></td>'
                           '<td><span class="arr" aria-hidden="true">→</span> <span data-m="bc-new">%s</span></td>'
                           '<td>%s</td></tr>' % (' class="brk"' if bc.breaking else "", mark,
                                                 pg.terms_in(inline(bc.subject)), pg.terms_in(inline(bc.old)),
                                                 pg.terms_in(inline(bc.new)), chips(m, ns)))
            else:
                trs.append('<tr><td colspan="3"><span data-m="label">%s</span></td><td>%s</td></tr>'
                           % (inline(bc.text), chips(m, ns)))
        bkey = ('<div class="key"><span class="brk-m" aria-hidden="true">!</span> red = breaks existing callers</div>'
                if any(bc.breaking for bc, _ in bc_rows) else "")
        blocks.append('<div class="blk" id="changes"><h3 data-m="title">%sBehavior changes</h3><div class="tbl"><table class="bc">'
                      '<thead><tr><th>subject</th><th>old</th><th>new</th><th>task</th></tr></thead>'
                      '<tbody>%s</tbody></table></div>%s</div>'
                      % (icon("arrow-right-left"), "".join(trs), bkey))
    if m.flags:
        groups: Dict[str, List] = {}
        for f in m.flags:
            groups.setdefault(f.rule, []).append(f)
        rows = []
        for k, (rule, fs) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0].line)):
            texts = []
            for f in fs:
                if f.text not in texts:
                    texts.append(f.text)
            tasks = sorted({f.task for f in fs if f.task is not None})
            label = RULE_TEXT.get(rule) or fs[0].label
            info = pg.pop("f-%d" % (k + 1), flag_popup(texts, fs), label)
            rows.append('<li class="row flag">%s<span class="rl"><span data-m="label">%s</span>'
                        '<span class="cnt">× %d</span></span>%s%s</li>'
                        % (icon("flag"), esc(label), len(fs), chips(m, tasks), info))
        blocks.append('<div class="blk" id="flags"><h3 data-m="title">%sFlags in %s</h3><ul class="rows">%s</ul></div>'
                      % (icon("flag"), plural(len(groups), "group"), "".join(rows)))
    need = c["choices"] + c["manual_steps"] + c["assumptions"]
    chk = c["behavior_changes"]
    title = ("%d %s you" % (need, "needs" if need == 1 else "need")) if need else "Nothing needs you"
    if chk:
        title += " · %d to check" % chk
    P.append(_sec("needs-you", title, "".join(blocks)))

    # ---- architecture: figures in authored order, consecutive pairs side by side when both fit
    if arch:
        before = [d for d in arch if d.side == "before"]
        after = [d for d in arch if d.side != "before"]

        def part(d: MDiagram, n: str) -> str:   # a part drawn in two figures counts once
            if n in d.symbols:
                return d.files[n] + "::" + d.symbols[n]
            return d.files.get(n) or re.sub(r"\s+", " ", d.label_of(n)).strip()

        n_new = len({part(d, n) for d in after for n in d.new})
        n_mod = len({part(d, n) for d in after for n in d.changed} - {part(d, n) for d in after for n in d.new})
        n_gone = len({part(d, n) for d in before for n in d.gone})
        bits = ["%d %s" % (k, w) for k, w in ((n_new, "new"), (n_mod, "changed"), (n_gone, "gone")) if k]
        if bits:                                # the noun: parts drawn, not files
            bits[0] += " part" if bits[0].startswith("1 ") else " parts"
        if after:
            atitle = " · ".join(bits) if bits else "No part changes"
        else:
            atitle = "Before only, no After drawn"
        figs = "".join(_figure(pg, m, d) for d in arch)
        P.append(_sec("architecture", atitle, '<div class="pair">%s</div>' % figs))

    # ---- workflow
    if work:
        # a step drawn in two figures (split at a seam) counts once
        nn = len({re.sub(r"\s+", " ", d.label_of(n)).strip() for d in work for n in d.node_ids})
        nd = sum(1 for d in work for e in d.edges if e.dashed)
        wtitle = "%s, %s" % (plural(nn, "step"), "no failure paths" if not nd else
                             plural(nd, "failure or optional path"))
        figs = "".join(_figure(pg, m, d) for d in work)
        P.append(_sec("workflow", wtitle, '<div class="figs">%s</div>' % figs))

    # ---- build order: the task graph (implied arrows left out), each node linked to its task row
    if len(plan.tasks) >= 2:
        tsrc, links = _task_graph_source(pg, m)
        k = len(plan.chain)
        btitle = ("Longest chain: %d of %d tasks" % (k, len(plan.tasks))) if k >= 2 else \
            "%s, none waits on another" % plural(len(plan.tasks), "task")
        tcap = "%s, %s" % (plural(len(plan.tasks), "task"), plural(len(plan.graph_edges), "direct dependency",
                                                                     "direct dependencies"))
        key = "A → B = B needs A · implied arrows left out%s" % (" · accent = longest chain" if chain_accent(m) else "")
        P.append(_sec("build", btitle, _gen_figure(pg, "build", tcap, tsrc, {}, links, esc(key))))

    # ---- files
    if m.areas:
        rows = []
        for k, a in enumerate(m.areas):
            ic = "database" if a["kind"] == "outside" else "files"
            path_html = ('<code data-m="label">%s</code>' % esc(a["path"])) if a["kind"] == "tree" else \
                '<span data-m="label">%s</span>' % esc(a["path"])
            cnt = []   # only the counts that are not zero
            for fmt, key, cls in (("+%d", "created", ""), ("~%d", "modified", ""), ("−%d", "deleted", "d"),
                                  ("%d run only", "run_only", "z"), ("tests %d", "tests", "")):
                if a[key]:
                    cnt.append('<span class="%s">%s</span>' % (cls, fmt % a[key]))
            ts = chips(m, a["tasks"]) if len(a["tasks"]) <= 6 else \
                '<span class="chips"><span class="meta">%d tasks</span></span>' % len(a["tasks"])
            rows.append('<li class="row">%s<span class="rl">%s</span><span class="cnt">%s</span>%s</li>'
                        % (icon(ic), path_html, " ".join(cnt), ts))
        tree = []
        for a in m.areas:
            lis = []
            for r in a["rows"]:
                ic, cls = _kind_icon(r.kinds)
                rel = r.path
                if a["kind"] == "tree" and a["path"] != "./" and rel.startswith(a["path"]):
                    rel = rel[len(a["path"]):] or rel
                rel += "/" if r.is_dir and not rel.endswith("/") else ""
                mv = "".join(' <span class="mv">%s <code>%s</code></span>' % (arr, esc(o)) for arr, o in r.moves)
                lis.append('<li class="frow"><span class="fk %s">%s%s</span><code data-m="label">%s</code>%s%s</li>'
                           % (cls, icon(ic), esc("".join(r.kinds) or "?"), esc(rel), mv, chips(m, r.tasks)))
            tree.append('<div class="area"><h3 data-m="title"><code>%s</code> · %s</h3><ul class="flist">%s</ul></div>'
                        % (esc(a["path"]), plural(a["files"], "file"), "".join(lis)))
        body = '<ul class="rows">%s</ul>' % "".join(rows)
        body += ('<details class="fold"><summary>all %s · letters C create, M modify, T test, D delete, R move,'
                 ' ? committed by git add, in no Files list</summary>%s</details>'
                 % (plural(c["files"], "file"), "".join(tree)))
        P.append(_sec("files", "%s in %s" % (plural(c["files"], "file"), plural(len(m.areas), "area")), body))
    else:
        P.append(_sec("files", "No Files entries found", ""))

    # ---- risks
    rows = []
    for k, it in enumerate(view.risks):
        rf = m.review_focus[k][0] if k < len(m.review_focus) else ""
        info = fold = ""
        if rf and fits_popup(rf):
            info = pg.pop("r-%d" % (k + 1), inline(rf), it.label)
        elif rf:   # over the popup limit: the verbatim line sits one click away in a fold
            fold = ('<details class="fold rf"><summary>Review Focus %d, verbatim</summary>'
                    '<div class="vt" data-m="verbatim">%s</div></details>' % (k + 1, inline(rf)))
        rows.append('<li class="row">%s<span class="rl"><span data-m="label">%s</span>%s</span>%s%s</li>'
                    % (icon("shield-alert"), pg.terms_in(inline(it.label)), fold, chips(m, it.tasks), info))
    if not view.risks:
        for k, (rf, _) in enumerate(m.review_focus):
            rows.append('<li class="row">%s<span class="rl" data-m="verbatim">%s</span></li>'
                        % (icon("shield-alert"), inline(rf)))
    n_risks = len(view.risks) or len(m.review_focus)
    body = '<ul class="rows">%s</ul>' % "".join(rows) if rows else ""
    ga, gb = m.global_constraints
    if gb > ga:
        gl = list(plan.lines[ga:gb])
        while gl and not gl[0].strip():
            gl.pop(0)
        while gl and not gl[-1].strip():
            gl.pop()
        n_gc = sum(1 for l in gl if re.match(r"^[-*+]\s|^\d+[.)]\s", l))
        body += ('<details class="fold"><summary>%s</summary><div class="vb" data-m="verbatim">%s</div></details>'
                 % (plural(n_gc, "global constraint"), verbatim_html(gl)))
    pinned = all(it.tasks for it in view.risks) and view.risks
    rtitle = ("%s, each pinned by a task" % plural(n_risks, "risk")) if pinned else \
        ("%s to check" % plural(n_risks, "risk") if n_risks else "No risks listed")
    P.append(_sec("risks", rtitle, body))

    # ---- tasks
    rows = []
    row_ids: set = set()
    direct: Dict[int, List[int]] = {}   # the build-order graph's arrows: implied needs left out
    for u, v in plan.graph_edges:
        direct.setdefault(v, []).append(u)
    for t in plan.tasks:
        label = m.labels[t.n][0]
        meta = []
        if direct.get(t.n):
            meta.append("needs " + " ".join("#%d" % d for d in sorted(direct[t.n])))
        why = '<span class="why" data-m="label">%s</span>' % pg.terms_in(inline(t.why)) if t.why else ""
        rid, k = "task-%d" % t.n, 1
        while rid in row_ids:
            k += 1
            rid = "task-%d-%d" % (t.n, k)
        row_ids.add(rid)
        # exactly what `task_brief.py PLAN <key>` hands the executor
        brief = core.task_brief(plan.text, t.key)
        rows.append('<details class="task" id="%s" data-key="%s"><summary><span class="tnum">#%d</span>'
                    '<span class="tt"><span class="tlab" data-m="label">%s</span>%s%s</span>'
                    '<span class="meta">%s</span></summary><div class="vb" data-m="verbatim">%s</div></details>'
                    % (rid, esc(t.key), t.n, pg.terms_in(inline(label)), why,
                       progress_task(pr, t.n) if pr is not None else "", esc(" · ".join(meta)),
                       verbatim_html(core.split_lines(brief))))
    actions = ('<button type="button" class="btn" id="expand-all">expand all</button>'
               '<button type="button" class="btn" id="collapse-all">collapse all</button>') if rows else ""
    tkey = ('<div class="key pg-key" data-pg>%s</div>' % esc(TASK_KEY)) if (pr is not None and pr.tasks) else ""
    P.append(_sec("tasks", "Task text as executors get it", '%s<div class="tasks">%s</div>' % (tkey, "".join(rows)),
                  actions))

    # ---- terms
    if view.terms:
        dl = "".join('<div class="term"><dt data-m="label">%s</dt><dd>%s</dd></div>'
                     % (inline(tm.term), inline(tm.definition)) for tm in view.terms)
        P.append(_sec("terms", "%s for new readers" % plural(len(view.terms), "term"),
                      '<details class="fold"><summary>show</summary><dl class="terms">%s</dl></details>' % dl))
    P.append("</main>\n")
    P.append('<footer class="ft">rendered from <code>%s</code>%s · sha <code>%s</code></footer>\n'
             % (esc(plan.display_path), (" · spec <code>%s</code>" % esc(spec_path)) if spec_path else "",
                esc(plan.sha8)))
    P.append('<div class="pops">%s</div>\n' % "".join(
        '<div class="pop" id="%s" popover%s>%s</div>' % (pid, (" " + extra) if extra else "", body)
        for pid, body, extra in pg.pops))
    P.append("</div>\n")
    P.append('<script src="%s"></script>\n' % MERMAID_SRC)
    P.append("<script>%s</script>\n" % JS.replace("__ELK_SRC__", ELK_SRC))
    return "".join(P)


# --------------------------------------------------------------------------- sidecar

def sidecar(m: Model, progress: Optional[Progress] = None) -> dict:
    """The page's facts as JSON. With ``progress``: ``progress`` (task number -> its state, commit,
    verdict, findings, round, note, summary and tests) and ``run`` (started; done, failed, blocked, question and
    skipped as task-number lists; current, total, state, base, updated)."""
    plan = m.plan
    data = {
        "version": 2,
        "title": m.title,
        "headline": m.headline,
        "description": core.plan_description(plan),
        "sha8": plan.sha8,
        "path": plan.display_path,
        "base": m.base is not None,
        "plan_view": m.view.present,
        "counts": m.counts,
        "lint": {"errors": [e.to_dict() for e in m.errors]},
        "flags": [f.to_dict() for f in m.flags],
        "phases": [{"name": p.name, "tasks": p.tasks, "on_chain": p.on_chain} for p in m.view.phases],
        "asked": m.view.asked,
        "decisions": [{"id": i.id, "label": i.label, "tasks": i.tasks, "detail": i.detail, "choice": i.choice,
                       "markers": i.markers} for i in m.view.decisions],
        "assumptions": [{"id": i.id, "label": i.label, "tasks": i.tasks, "detail": i.detail}
                        for i in m.view.assumptions],
        "out_of_scope": [{"id": i.id, "label": i.label, "detail": i.detail} for i in m.view.out_of_scope],
        "operator_steps": [{"label": i.label, "tasks": i.tasks, "detail": i.detail,
                            "outside_repo": bool(outside_paths(i.text) or outside_paths(i.detail))}
                           for i in m.view.steps],
        "risks": [{"label": i.label, "tasks": i.tasks,
                   "review_focus": m.review_focus[k][0] if k < len(m.review_focus) else None}
                  for k, i in enumerate(m.view.risks)],
        "behavior_changes": [{"tasks": ns, "subject": b.subject, "old": b.old, "new": b.new, "ok": b.ok,
                              "breaking": b.breaking} for b, ns in merged_bchanges(m.bchanges)],
        "terms": [{"term": t.term, "definition": t.definition} for t in m.view.terms],
        "diagrams": [{"block": d.block, "side": d.side, "caption": d.caption, "claim": d.claim, "tasks": d.tasks,
                      "nodes": len(d.node_ids), "edges": len(d.edges), "new": [d.label_of(n) for n in d.new],
                      "changed": [d.label_of(n) for n in d.changed],
                      "gone": [d.label_of(n) for n in d.gone], "files": d.files,
                      "symbols": d.symbols,
                      "info_nodes": sorted(n for n in d.info if n in d.nodes)} for d in m.view.diagrams],
        "areas": [{k: v for k, v in a.items() if k != "rows"} for a in m.areas],
        "phase_edges": [[u, v] for u, v in m.phase_edges],
        "tasks": [{"n": t.n, "label": m.labels[t.n][0], "name": t.name, "why": t.why, "depends_on": t.depends_on,
                   "files": sorted({f.final for f in t.files}),
                   "brief_sha256": hashlib.sha256(core.task_brief(plan.text, t.key)
                                                  .encode("utf-8", "surrogateescape")).hexdigest()}
                  for t in plan.tasks],
    }
    if progress is not None:
        pr = progress

        def ns(state: str) -> List[int]:
            return [n for n, e in pr.tasks.items() if e["state"] == state]

        data["progress"] = {str(n): dict(e) for n, e in pr.tasks.items()}
        data["run"] = {"started": pr.started, "done": ns("done"), "failed": ns("failed"), "current": pr.current,
                       "blocked": ns("blocked"), "question": ns("question"), "skipped": ns("skipped"),
                       "total": pr.total, "state": pr.state, "base": pr.base, "updated": pr.updated}
    states = stage_states(m, progress)
    if states:
        data["roadmap"] = {"project": m.roadmap.project, "path": os.path.basename(m.roadmap.path),
                           "stages": [{"id": s.stage.id, "label": s.stage.label, "state": s.state,
                                       "date": s.stage.date, "plan": s.stage.plan, "done": s.done,
                                       "total": s.total, "active": s.active, "info": s.stage.info}
                                      for s in states]}
    return data


# --------------------------------------------------------------------------- CSS / JS

CSS = r"""
/* Icons: Lucide (lucide.dev), ISC License. Copyright (c) for portions of Lucide are held by
   Cole Bemis 2013-2022 as part of Feather (MIT). All other copyright (c) for Lucide are held by
   Lucide Contributors 2022. */
:root{--ground:#F2F4F6;--surface:#FFFFFF;--sunken:#E8ECF0;--ink:#17202A;--muted:#5A6573;--rule:#D3D9E0;
--accent:#0E6A87;--accent-soft:#DDEEF3;--warn:#8A4500;--warn-soft:#F6E9DA;--danger:#A4261C;--danger-soft:#F7E1DE;
--sans:"IBM Plex Sans",system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
--mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color-scheme:light}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--ground:#0E1217;--surface:#151A21;
--sunken:#1C232C;--ink:#E3E7ED;--muted:#97A2B0;--rule:#2A323C;--accent:#5DB7D5;--accent-soft:#15313B;
--warn:#F2A457;--warn-soft:#3A2A17;--danger:#F08A80;--danger-soft:#3B1D1A;color-scheme:dark}}
:root[data-theme="dark"]{--ground:#0E1217;--surface:#151A21;--sunken:#1C232C;--ink:#E3E7ED;--muted:#97A2B0;
--rule:#2A323C;--accent:#5DB7D5;--accent-soft:#15313B;--warn:#F2A457;--warn-soft:#3A2A17;--danger:#F08A80;
--danger-soft:#3B1D1A;color-scheme:dark}
body{margin:0;background:var(--ground);color:var(--ink);font-family:var(--sans);font-size:15px;line-height:1.5;
-webkit-text-size-adjust:100%}
.pv{box-sizing:border-box;max-width:1120px;margin:0 auto;padding-inline:16px;padding-block:20px 40px;
overflow-wrap:anywhere;font-family:var(--sans);color:var(--ink)}
.pv *,.pv *::before,.pv *::after{box-sizing:border-box}
.pv h1,.pv h2{font-size:24px;line-height:1.2;font-weight:600;margin:0}
.pv h3{font-size:15px;line-height:1.5;font-weight:600;margin:0}
.pv code{font-family:var(--mono)}
.pv a{color:inherit}
button{font:inherit;color:inherit}
.pv .btn{font-size:12.5px;line-height:1.35}
.pv :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.ic{width:16px;height:16px;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;
stroke-linejoin:round;vertical-align:-3px}
.eyebrow,.tl,.nl,.nav a,.bc th,.al{font-size:12.5px;line-height:1.35;text-transform:uppercase;letter-spacing:.06em;
color:var(--muted)}
.eyebrow code{text-transform:none;letter-spacing:0}
.key,.ft,.cnt,.tag,.meta,.tc,.fk,.mv,.cf>summary,.fold>summary,.asked{font-size:12.5px;line-height:1.35}
.key,.ft,.tag,.meta,.asked{color:var(--muted)}
.hd h1{margin-top:4px}
.asked{display:flex;align-items:baseline;gap:8px;margin-top:6px}
.al{flex:none}
.at{min-width:0}
.info{display:inline-flex;align-items:center;justify-content:center;width:24px;height:24px;padding:0;margin:0 0 0 2px;
border:0;border-radius:4px;background:transparent;color:var(--muted);cursor:pointer;vertical-align:middle;flex:none}
.info:hover{color:var(--ink);background:var(--sunken)}
h1 .info,h2 .info{vertical-align:2px}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:16px}
.tile{display:flex;flex-direction:column;gap:2px;padding:10px 14px;background:var(--surface);border:1px solid var(--rule);
border-radius:8px}
.tile .tn{font-size:24px;line-height:1.2;font-weight:600}
.tile .tl{display:flex;align-items:center;gap:6px}
.tile.warn{border-color:var(--warn)}
.tile.warn .tn,.tile.warn .tl{color:var(--warn)}
.pv a.tile{text-decoration:none;color:var(--ink)}
.pv a.tile.warn{color:var(--warn)}
a.tile:hover{border-color:var(--ink)}
.needs{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin-top:16px}
.nl{margin-right:4px}
.nl.chk{margin-left:10px;padding-left:14px;border-left:1px solid var(--rule)}
.need{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border:1px solid var(--rule);border-radius:999px;
background:var(--surface);color:var(--ink);text-decoration:none}
.pv a.need{text-decoration:none}
.need.warn{border-color:var(--warn);color:var(--warn)}
.need.zero{color:var(--muted);background:transparent}
a.need:hover{border-color:var(--ink)}
.phases{margin-top:24px}
.phases h2{margin-bottom:10px}
.steps{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));gap:8px}
.step{padding:9px 12px 10px;background:var(--surface);border:1px solid var(--rule);border-top:3px solid var(--rule);
border-radius:8px;min-width:0;display:flex;flex-direction:column}
.step.chain{border-top-color:var(--accent)}
.sn{display:flex;gap:6px;align-items:flex-start;font-weight:600;line-height:1.35}
.sn .ic{margin-top:1px}
.chips{display:inline-flex;flex-wrap:wrap;gap:4px;align-items:center}
.step .chips{display:flex;margin-top:auto;padding-top:8px}
.tc{display:inline-block;font-family:var(--mono);padding:1px 5px;border:1px solid var(--rule);border-radius:4px;
color:var(--ink);background:var(--surface);text-decoration:none;white-space:nowrap}
.pv a.tc{text-decoration:none}
a.tc:hover{border-color:var(--ink)}
.tc.bad{color:var(--danger);border-color:var(--danger)}
.key{margin-top:8px}
.nav{position:sticky;top:env(safe-area-inset-top,0px);z-index:5;display:flex;gap:4px 18px;overflow-x:auto;
white-space:nowrap;margin-top:28px;padding:8px 0 0;background:var(--ground);border-bottom:1px solid var(--rule)}
.nav a{text-decoration:none;padding:2px 0 6px;border-bottom:2px solid transparent;flex:none}
.pv .nav a{text-decoration:none}
.nav a:hover{color:var(--ink)}
.nav a[aria-current="true"]{color:var(--accent);border-bottom-color:var(--accent)}
.sec{margin-top:36px;scroll-margin-top:48px}
.sec>h2,.sh2{margin-bottom:12px}
.sh2{display:flex;align-items:center;justify-content:space-between;gap:8px 16px;flex-wrap:wrap}
.acts{display:flex;gap:8px}
.btn{padding:4px 10px;border:1px solid var(--rule);border-radius:4px;background:var(--surface);cursor:pointer}
.btn:hover{border-color:var(--ink)}
.blk{margin-top:18px;scroll-margin-top:48px}
.blk h3,.area h3{display:flex;align-items:center;gap:6px;padding-bottom:4px;border-bottom:1px solid var(--rule)}
.rows,.flist{list-style:none;margin:0;padding:0}
.row{display:flex;align-items:flex-start;gap:8px;padding:6px 0;border-bottom:1px solid var(--rule)}
.row:last-child{border-bottom:0}
.row>.ic{margin-top:4px}
.rl{flex:1 1 auto;min-width:0}
.row .chips{flex:0 1 auto;min-width:0;max-width:40%;justify-content:flex-end;margin-top:2px}
.row .info{margin-top:-1px}
.row.flag>.ic{color:var(--warn)}
.cnt{font-family:var(--mono);color:var(--muted);white-space:nowrap;margin-left:6px}
.row>.cnt{margin-top:3px}
.cnt span{color:var(--ink)}
.cnt span.z{color:var(--muted)}
.cnt span.d{color:var(--danger)}
.tag{display:inline-flex;align-items:center;gap:4px;white-space:nowrap;margin-top:3px}
.rid{font-family:var(--mono);font-size:12.5px;color:var(--muted);white-space:nowrap;margin-top:3px}
.row.quiet .rl,.row.quiet>.ic{color:var(--muted)}
.tag.mk,.ax{color:var(--warn)}
.ax{white-space:nowrap}
.tbl{overflow-x:auto}
.bc{border-collapse:collapse;width:100%}
.bc th{font-weight:500;text-align:left;padding:6px 12px 4px 0;border-bottom:1px solid var(--rule)}
.bc td{padding:6px 12px 6px 0;border-bottom:1px solid var(--rule);vertical-align:top}
.bc tr:last-child td{border-bottom:0}
.arr{color:var(--muted)}
.bc tr.brk td:first-child{color:var(--danger)}
.brk-m{color:var(--danger);font-weight:600;margin-right:4px}
.dg{margin:0;min-width:0}
.dg figcaption{font-weight:600;margin-bottom:8px;line-height:1.35}
.dg figcaption[data-side]::before{content:attr(data-side);display:inline-block;margin-right:8px;padding:0 6px;
border:1px solid var(--rule);border-radius:4px;font-size:12.5px;line-height:1.5;font-weight:500;text-transform:uppercase;
letter-spacing:.06em;color:var(--muted);vertical-align:1px}
.mm-box{box-sizing:border-box;overflow-x:auto;background:var(--surface);padding:12px}
.mm-src{margin:0;font-family:var(--mono);font-size:12.5px;line-height:1.35;white-space:pre;color:var(--muted)}
.mm-src[hidden]{display:none}
.mm-out svg{display:block;max-width:none;height:auto;margin-inline:auto}
.mm-out:empty{display:none}
.pair,.figs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}
.pair>.dg,.figs>.dg{grid-column:1/-1}
.pair>.dg.half,.figs>.dg.half{grid-column:auto}
.dg .key{margin-top:6px}
.sw{display:inline-block;width:14px;height:10px;border:2px solid var(--accent);border-radius:2px;margin-right:5px;
vertical-align:-1px}
.sw.gone{border:1.5px dashed var(--muted)}
.sw.mod{border:1px solid var(--muted);background:var(--accent-soft)}
.tm{display:inline;padding:0;margin:0;border:0;background:none;font:inherit;color:inherit;cursor:help;text-align:inherit;
text-decoration:underline dotted var(--muted);text-decoration-thickness:1px;text-underline-offset:3px}
.tm:hover{text-decoration-color:var(--ink)}
.fold{margin-top:14px}
.fold>summary,.cf>summary{cursor:pointer;color:var(--muted)}
.fold>summary{padding:4px 0}
.fold>summary:hover,.cf>summary:hover{color:var(--ink)}
.fold .dg{margin-top:10px}
.area{margin-top:14px}
.frow{display:flex;align-items:flex-start;gap:10px;padding:3px 0}
.frow code{flex:1 1 auto;min-width:0}
.fk{display:inline-flex;align-items:center;gap:4px;font-family:var(--mono);color:var(--muted);min-width:4.2em;
margin-top:2px}
.fk.del{color:var(--danger)}
.mv{color:var(--muted)}
.rf{margin-top:2px}
.rf>summary{padding:0}
.tasks{border-top:1px solid var(--rule)}
details.task{border-bottom:1px solid var(--rule);scroll-margin-top:48px}
details.task>summary{display:grid;grid-template-columns:12px 2.6em minmax(0,1fr) auto;gap:0 10px;align-items:baseline;
padding:8px 0;cursor:pointer;list-style:none}
details.task>summary::-webkit-details-marker{display:none}
details.task>summary::before{content:"\25B8";color:var(--muted)}
details.task[open]>summary::before{content:"\25BE"}
.tnum{font-family:var(--mono);color:var(--muted)}
.tt{display:flex;flex-direction:column;min-width:0}
.tlab{font-weight:600}
.why{color:var(--muted)}
.meta{white-space:nowrap;text-align:right}
.vb{padding:4px 0 14px 22px}
.vt{white-space:pre-wrap;font-family:var(--sans);margin:0}
.vc{white-space:pre;font-family:var(--mono);font-size:12.5px;line-height:1.35;overflow-x:auto;padding:8px 12px;
background:var(--sunken)}
.cf{margin:2px 0}
.cf>summary{font-family:var(--mono);padding:2px 0}
.terms{margin:8px 0 0}
.term{display:grid;grid-template-columns:minmax(8em,14em) minmax(0,1fr);gap:0 16px;padding:5px 0;
border-bottom:1px solid var(--rule)}
.term dt{font-weight:600}
.term dd{margin:0}
.ft{margin-top:40px;padding-top:12px;border-top:1px solid var(--rule)}
.pop{position:fixed;inset:auto;margin:0;width:max-content;max-width:min(360px,calc(100vw - 32px));padding:10px 12px;
border:1px solid var(--rule);border-radius:8px;background:var(--surface);color:var(--ink);font-family:var(--sans);
font-size:15px;line-height:1.5;overflow-wrap:anywhere}
.pop code{font-family:var(--mono)}
.pv-ig{cursor:pointer}
.pv-ig .bg{fill:var(--surface);stroke:none}
.pv-ig .fg{fill:none;stroke:var(--muted);stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.mm-out g[data-info],.mm-out g[data-link]{cursor:pointer}
.mm-out g[data-link]:focus{outline:none}
.mm-out g[data-link]:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.mm-out g[data-info]:focus{outline:none}
.mm-out g[data-info]:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.mm-out g.node.pvgone text{fill:var(--muted)!important}
.mm-out .edgeLabel rect{opacity:1!important}
a,button,summary,.tc,.need,.nav a{transition:color .12s,background-color .12s,border-color .12s}
@media (prefers-reduced-motion: reduce){.pv *,.pv *::before,.pv *::after{transition:none!important}}
@media (max-width:640px){
.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}
.steps{grid-template-columns:minmax(0,1fr)}
.pair,.figs{grid-template-columns:minmax(0,1fr)}
.pair>.dg.half,.figs>.dg.half{grid-column:1/-1}
details.task>summary{grid-template-columns:12px 2.6em minmax(0,1fr)}
details.task>summary .meta{grid-column:3;text-align:left}
.vb{padding-left:0}
.term{grid-template-columns:minmax(0,1fr)}
.row .chips{max-width:100%;justify-content:flex-start}
.row{flex-wrap:wrap}
.rl{flex-basis:calc(100% - 60px)}
}
"""

# The progress overlay's rules: only the page's tokens (neutral, accent, warn, danger), two of its
# three sizes, no motion.
PROGRESS_CSS = r"""
.pg{margin-top:12px}
.pg-top{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px}
.pg-t{font-weight:600}
.pg-p{white-space:nowrap}
.pg-bad{color:var(--danger)}
.pg-warn{color:var(--warn)}
.pg-u{font-size:12.5px;line-height:1.35;color:var(--muted)}
.pg-bar{display:flex;gap:3px;height:6px;margin-top:6px}
.pg-seg{flex:1 1 0;min-width:0;border-radius:2px;background:var(--rule)}
.pg-seg.running,.pg-seg.review{background:var(--muted)}
.pg-seg.fixing,.pg-seg.question{background:var(--warn)}
.pg-seg.done{background:var(--accent)}
.pg-seg.failed,.pg-seg.blocked{background:var(--danger)}
.pg-k{display:flex;align-items:center;gap:4px;margin-top:6px;font-size:12.5px;line-height:1.35;color:var(--muted)}
.pg-k .ic{color:var(--accent)}
.pg-key{margin:0 0 10px}
.pg-row{display:flex;flex-wrap:wrap;align-items:center;gap:2px 10px;margin-top:4px;font-size:12.5px;line-height:1.35;
color:var(--muted)}
.pg-st{display:inline-flex;align-items:center;gap:4px;padding:0 6px;border:1px solid var(--rule);border-radius:4px;
background:var(--surface);color:var(--ink)}
.pg-st .ic{width:14px;height:14px;vertical-align:0}
.pg-st.fixing,.pg-st.question{color:var(--warn);border-color:var(--warn)}
.pg-st.done{color:var(--accent);border-color:var(--accent)}
.pg-st.failed,.pg-st.blocked{color:var(--danger);border-color:var(--danger)}
.pg-v{color:var(--ink)}
.pg-f{font-family:var(--mono)}
"""

# The roadmap strip's rules: only the page's colour tokens, the small size, no motion.
ROADMAP_CSS = r"""
.rm{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin:0 0 14px;font-size:12.5px;line-height:1.35}
.rm-l{color:var(--muted);font-weight:600}
.rm-s{display:flex;flex-wrap:wrap;gap:6px;margin:0;padding:0;list-style:none}
.rm-c{display:inline-flex;align-items:center;gap:4px;padding:1px 8px;border:1px solid var(--rule);border-radius:999px;
color:var(--muted);background:var(--surface)}
.rm-c.on{border-color:var(--accent);background:var(--accent-soft);color:var(--ink)}
.rm-c.stopped{border-color:var(--danger);color:var(--danger)}
.rm-c .ic{width:14px;height:14px;color:var(--accent)}
.rm-bar{display:inline-flex;gap:2px;height:6px;width:48px}
.rm-seg{flex:1 1 0;min-width:0;border-radius:2px;background:var(--rule)}
.rm-seg.running,.rm-seg.review{background:var(--muted)}
.rm-seg.fixing,.rm-seg.question{background:var(--warn)}
.rm-seg.done{background:var(--accent)}
.rm-seg.failed,.rm-seg.blocked{background:var(--danger)}
.rm-k{font-variant-numeric:tabular-nums}
"""

JS = r"""
(function(){
'use strict';
var d=document,root=d.documentElement,M=window.mermaid||null;
var FINE=!!(window.matchMedia&&matchMedia('(hover: hover) and (pointer: fine)').matches);
""" + TIME_JS + r"""
try{d.querySelectorAll('time[datetime]').forEach(function(el){
  var s=localTime(el.getAttribute('datetime'));if(s){el.textContent=s;}});}catch(e){}
/* ---- popovers: native popover + popovertarget; positioned under the trigger; hover (fine pointers) and
   keyboard focus also open them, click pins them; never hover-only */
var anchorOf=new Map(),pinned=new Map(),openSet=new Set(),hideTimer=null;
function isOpen(p){try{return p.matches(':popover-open');}catch(e){return false;}}
function place(p){
  var a=anchorOf.get(p);if(!a||!a.isConnected){return;}
  var r=a.getBoundingClientRect(),vw=root.clientWidth,vh=window.innerHeight;
  var w=p.offsetWidth,h=p.offsetHeight,left=Math.max(8,Math.min(r.left,vw-w-8)),top=r.bottom+6;
  if(top+h>vh-8&&r.top-h-6>8){top=r.top-h-6;}
  p.style.left=left+'px';p.style.top=Math.max(8,top)+'px';
}
function show(p,a,pin){
  if(!p){return;}
  anchorOf.set(p,a);
  if(!isOpen(p)){try{p.showPopover({source:a});}catch(e){try{p.showPopover();}catch(x){}}}
  if(pin){pinned.set(p,true);}
  place(p);
}
function hide(p){if(p&&isOpen(p)){try{p.hidePopover();}catch(e){}}}
function later(p){clearTimeout(hideTimer);hideTimer=setTimeout(function(){if(!pinned.get(p)){hide(p);}},220);}
d.addEventListener('toggle',function(e){
  var p=e.target;if(!p||!p.classList||!p.classList.contains('pop')){return;}
  if(e.newState==='open'){openSet.add(p);place(p);}else{openSet.delete(p);pinned.delete(p);}
},true);
function popFor(el){var id=el.getAttribute('popovertarget')||el.getAttribute('data-info');return id?d.getElementById(id):null;}
d.addEventListener('click',function(e){
  var b=e.target.closest?e.target.closest('button[popovertarget]'):null;
  if(!b){return;}
  var p=popFor(b);if(!p){return;}
  anchorOf.set(p,b);
  // a term inside a task row's <summary> opens its definition, never the row
  if(b.closest('summary')){e.preventDefault();if(isOpen(p)&&pinned.get(p)){hide(p);}else{show(p,b,true);}return;}
  if(isOpen(p)&&!pinned.get(p)){e.preventDefault();pinned.set(p,true);place(p);}
  else if(!isOpen(p)){pinned.set(p,true);}
});
function hoverable(el){
  el.addEventListener('pointerenter',function(e){if(e.pointerType==='mouse'&&FINE){clearTimeout(hideTimer);show(popFor(el),el,false);}});
  el.addEventListener('pointerleave',function(e){if(e.pointerType==='mouse'&&FINE){later(popFor(el));}});
  el.addEventListener('focusin',function(){var ok=false;try{ok=el.matches(':focus-visible');}catch(x){}if(ok){show(popFor(el),el,false);}});
  el.addEventListener('focusout',function(){later(popFor(el));});
}
[].forEach.call(d.querySelectorAll('button[popovertarget]'),hoverable);
[].forEach.call(d.querySelectorAll('.pop'),function(p){
  p.addEventListener('pointerenter',function(){clearTimeout(hideTimer);});
  p.addEventListener('pointerleave',function(e){if(e.pointerType==='mouse'){later(p);}});
});
function repos(){openSet.forEach(place);}
window.addEventListener('scroll',repos,{passive:true});window.addEventListener('resize',repos);
/* ---- hash targets open their folds; expand / collapse all */
function openTo(id){var el=id?d.getElementById(id):null;for(var p=el;p;p=p.parentElement){if(p.tagName==='DETAILS'){p.open=true;}}}
function fromHash(){var h=location.hash.slice(1);if(h){try{openTo(decodeURIComponent(h));}catch(e){}}}
window.addEventListener('hashchange',fromHash);fromHash();
d.addEventListener('click',function(e){var a=e.target.closest?e.target.closest('a[href^="#"]'):null;if(a){openTo(a.getAttribute('href').slice(1));}});
function setAll(v){[].forEach.call(d.querySelectorAll('details.task'),function(x){x.open=v;});}
var ex=d.getElementById('expand-all'),co=d.getElementById('collapse-all');
if(ex){ex.addEventListener('click',function(){setAll(true);});}
if(co){co.addEventListener('click',function(){setAll(false);});}
/* ---- active nav item */
var links=[].slice.call(d.querySelectorAll('.nav a[href^="#"]'));
if('IntersectionObserver' in window&&links.length){
  var byId={};links.forEach(function(a){byId[a.getAttribute('href').slice(1)]=a;});
  var io=new IntersectionObserver(function(es){es.forEach(function(en){if(en.isIntersecting&&byId[en.target.id]){
    links.forEach(function(a){a.removeAttribute('aria-current');});byId[en.target.id].setAttribute('aria-current','true');}});},
    {rootMargin:'-40% 0px -55% 0px'});
  Object.keys(byId).forEach(function(id){var s=d.getElementById(id);if(s){io.observe(s);}});
}
/* ---- diagrams: the pinned mermaid, themed from the page tokens, re-rendered on theme change */
var figs=[].slice.call(d.querySelectorAll('figure.dg'));
var LA='#0E6A87',LM='#5A6573',LS='#DDEEF3',SVGNS='http://www.w3.org/2000/svg';
function tok(n){return getComputedStyle(root).getPropertyValue(n).trim();}
function isDark(){var t=root.getAttribute('data-theme');if(t==='dark'){return true;}if(t==='light'){return false;}
  return !!(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches);}
function themeVars(){
  var s=tok('--surface'),k=tok('--sunken'),i=tok('--ink'),m=tok('--muted'),r=tok('--rule');
  return {darkMode:isDark(),background:s,fontFamily:'"IBM Plex Sans", system-ui, sans-serif',fontSize:'12.5px',
    primaryColor:s,primaryTextColor:i,primaryBorderColor:m,secondaryColor:k,secondaryTextColor:i,secondaryBorderColor:m,
    tertiaryColor:k,tertiaryTextColor:i,tertiaryBorderColor:r,lineColor:m,textColor:i,mainBkg:s,nodeBorder:m,
    nodeTextColor:i,clusterBkg:k,clusterBorder:r,titleColor:i,edgeLabelBackground:s};
}
function srcOf(fig){
  var s=fig.querySelector('pre.mm-src').textContent;
  s=s.split('\n').filter(function(l){return !/^\s*%%\s*ⓘ/.test(l);}).join('\n');
  return s.split(LA).join(tok('--accent')).split(LM).join(tok('--muted')).split(LS).join(tok('--accent-soft'));
}
function nodeKey(g,keys){
  var di=g.getAttribute('data-id');if(di&&keys.indexOf(di)>=0){return di;}
  var id=g.getAttribute('id')||'';
  for(var j=0;j<keys.length;j++){var k=keys[j];
    if(id===k){return k;}
    var at=id.lastIndexOf('flowchart-'+k+'-');
    if(at>=0&&/^\d+$/.test(id.slice(at+('flowchart-'+k+'-').length))){return k;}
  }
  return null;
}
function glyph(g){
  if(g.querySelector('.pv-ig')){return;}
  var bb;try{bb=g.getBBox();}catch(e){return;}
  if(!bb.width&&!bb.height){return;}
  var x=bb.x+bb.width-6,y=bb.y-6,G=d.createElementNS(SVGNS,'g');
  G.setAttribute('class','pv-ig');G.setAttribute('transform','translate('+x+','+y+') scale(0.5)');G.setAttribute('aria-hidden','true');
  G.innerHTML='<circle class="bg" cx="12" cy="12" r="12"/><circle class="fg" cx="12" cy="12" r="10"/><path class="fg" d="M12 16v-4"/><path class="fg" d="M12 8h.01"/>';
  g.appendChild(G);
}
function decorate(fig){
  var svg=fig.querySelector('.mm-out svg');if(!svg){return;}
  svg.setAttribute('role','img');svg.setAttribute('aria-label',fig.getAttribute('data-label')||'diagram');
  var info={};try{info=JSON.parse(fig.getAttribute('data-infomap')||'{}');}catch(e){}
  var keys=Object.keys(info).sort(function(a,b){return b.length-a.length;});
  [].forEach.call(svg.querySelectorAll('g.node, g.cluster'),function(g){
    var k=nodeKey(g,keys);if(!k){return;}
    var pid=info[k],p=d.getElementById(pid);if(!p){return;}
    g.setAttribute('data-pvinfo',pid);g.setAttribute('aria-label',((g.textContent||'').trim()||k)+', details');
    var was=false;
    g.addEventListener('pointerdown',function(){was=isOpen(p)&&pinned.get(p);});
    g.addEventListener('click',function(){if(was){hide(p);was=false;}else{show(p,g,true);}});
    g.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();if(isOpen(p)&&pinned.get(p)){hide(p);}else{show(p,g,true);}}});
    hoverable(g);
  });
  var links={};try{links=JSON.parse(fig.getAttribute('data-linkmap')||'{}');}catch(e){}
  var lkeys=Object.keys(links).sort(function(a,b){return b.length-a.length;});
  if(lkeys.length){[].forEach.call(svg.querySelectorAll('g.node'),function(g){
    var k=nodeKey(g,lkeys);if(!k){return;}
    var id=links[k];
    g.setAttribute('data-link',id);g.setAttribute('role','link');g.setAttribute('tabindex','0');
    g.setAttribute('aria-label',((g.textContent||'').trim()||k)+', go to task');
    function go(){openTo(id);var el=d.getElementById(id);
      if(el){el.scrollIntoView({block:'start'});try{history.replaceState(null,'','#'+id);}catch(x){}}}
    g.addEventListener('click',go);
    g.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();go();}});
  });}
  arm(fig);
}
// A node is a control only while a reader can reach it: inside a closed fold it is not
// wired (no data-info, role or tab stop) and gets its glyph once the fold opens.
function arm(fig){
  var on=!fig.closest('details:not([open])');
  [].forEach.call(fig.querySelectorAll('.mm-out [data-pvinfo]'),function(g){
    if(on){g.setAttribute('data-info',g.getAttribute('data-pvinfo'));g.setAttribute('role','button');g.setAttribute('tabindex','0');
      if(g.classList.contains('node')){glyph(g);}}
    else{g.removeAttribute('data-info');g.removeAttribute('role');g.removeAttribute('tabindex');}
  });
}
d.addEventListener('toggle',function(e){
  var t=e.target;if(!t||t.tagName!=='DETAILS'){return;}
  [].forEach.call(t.querySelectorAll('figure.dg'),arm);
},true);
// Figures run full width in authored order; two consecutive figures that each fit half the
// column sit side by side (greedy, left to right). One column below 640px.
function layoutPairs(){
  var narrow=!!(window.matchMedia&&matchMedia('(max-width: 640px)').matches);
  [].forEach.call(d.querySelectorAll('.pair,.figs'),function(pr){
    var fs=[].filter.call(pr.children,function(x){return x.matches('figure.dg');});
    fs.forEach(function(f){f.classList.remove('half');});
    if(narrow){return;}
    var half=(pr.clientWidth-24)/2;
    function fits(f){var s=f.querySelector('.mm-out svg');if(!s){return false;}
      var w=parseFloat(s.getAttribute('width'))||s.getBoundingClientRect().width;return w+24<=half;}
    for(var k=0;k+1<fs.length;){
      if(fits(fs[k])&&fits(fs[k+1])){fs[k].classList.add('half');fs[k+1].classList.add('half');k+=2;}else{k+=1;}
    }
  });
  bleed();
}
// A diagram wider than the column widens into the page margins (never past the viewport less
// 24px a side); anything wider still scrolls inside its own box.
function bleed(){
  var vw=root.clientWidth;
  [].forEach.call(d.querySelectorAll('.mm-box'),function(b){
    b.style.width='';b.style.marginLeft='';
    var s=b.querySelector('.mm-out svg');if(!s||b.closest('.half')){return;}
    var need=(parseFloat(s.getAttribute('width'))||s.getBoundingClientRect().width)+24,col=b.clientWidth;
    if(need<=col){return;}
    var W=Math.min(need,vw-48);if(W<=col){return;}
    b.style.width=W+'px';b.style.marginLeft=((col-W)/2)+'px';
  });
}
window.addEventListener('resize',layoutPairs);
var gen=0;
function renderAll(){
  gen+=1;var g=gen;
  if(!M||!figs.length){return Promise.resolve();}
  try{M.initialize({startOnLoad:false,theme:'base',securityLevel:'strict',themeVariables:themeVars(),
    layout:useElk?'elk':'dagre',flowchart:{useMaxWidth:false,htmlLabels:false,padding:8}});}catch(e){return Promise.resolve();}
  var chain=Promise.resolve();
  figs.forEach(function(fig,k){
    chain=chain.then(function(){
      var pre=fig.querySelector('pre.mm-src'),out=fig.querySelector('.mm-out'),id='pvmm'+k+'g'+g;
      var src=srcOf(fig);
      // an ELK failure on one diagram retries that diagram with dagre before showing the source
      return M.render(id,src).catch(function(e){
        if(!useElk){throw e;}
        ['d'+id,id].forEach(function(x){var j=d.getElementById(x);if(j){j.remove();}});
        return M.render(id,'---\nconfig:\n  layout: dagre\n---\n'+src);
      }).then(function(res){
        out.innerHTML=res.svg;decorate(fig);pre.hidden=true;fig.classList.remove('mm-failed');
      },function(){
        out.innerHTML='';pre.hidden=false;fig.classList.add('mm-failed');
        ['d'+id,id].forEach(function(x){var j=d.getElementById(x);if(j&&!out.contains(j)){j.remove();}});
      });
    });
  });
  return chain.then(layoutPairs);
}
var busy=null,again=false;
function rerender(){if(busy){again=true;return;}busy=renderAll().then(function(){busy=null;if(again){again=false;rerender();}});}
// Labels are measured at render time, so the faces must be loaded first: fonts.ready alone can
// resolve before any Plex face has been requested, and labels then clip.
function within(pr,ms,v){return Promise.race([pr,new Promise(function(r){setTimeout(function(){r(v);},ms);})]);}
var fontsReady=(d.fonts&&d.fonts.load)?within(Promise.all(['400 12.5px "IBM Plex Sans"','500 12.5px "IBM Plex Sans"',
  '600 12.5px "IBM Plex Sans"','400 12.5px "IBM Plex Mono"'].map(function(f){return d.fonts.load(f);}))
  .then(function(){return d.fonts.ready;}),2500).catch(function(){}):Promise.resolve();
var useElk=false;
var elkReady=(M&&M.registerLayoutLoaders)?within(import('__ELK_SRC__').then(function(mod){
  M.registerLayoutLoaders(mod.default);return true;}),8000,false).catch(function(){return false;}):Promise.resolve(false);
busy=Promise.all([fontsReady,elkReady.then(function(v){useElk=!!v;})]).then(renderAll).catch(function(){}).then(function(){
  busy=null;window.__planReady=true;
  if(again){again=false;rerender();}
  if(window.matchMedia){var mq=matchMedia('(prefers-color-scheme: dark)');
    if(mq.addEventListener){mq.addEventListener('change',rerender);}else if(mq.addListener){mq.addListener(rerender);}}
  if(window.MutationObserver){new MutationObserver(rerender).observe(root,{attributes:true,attributeFilter:['data-theme']});}
});
})();
"""


# --------------------------------------------------------------------------- CLI

def lint_report(m: Model) -> str:
    out = ["ERRORS (%d)" % len(m.errors)]
    out += [e.format() for e in m.errors]
    out.append("")
    out.append("BODY FLAGS (%d, informational)" % len(m.flags))
    out += ["L%d · %s · %s · %s · %s" % (f.line, f.rule, f.where(), f.label, f.text) for f in m.flags]
    return "\n".join(out) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Render an implementation plan with a Plan View as a review page; lint it.")
    ap.add_argument("plan", help="the plan .md")
    ap.add_argument("--lint", action="store_true", help="print ERRORS and BODY FLAGS; exit 1 when any ERROR")
    ap.add_argument("--out", help="write the HTML page here")
    ap.add_argument("--json", dest="json_out", help="write the JSON sidecar here")
    ap.add_argument("--display-path", help="path shown in the footer (default: relative to the git root)")
    ap.add_argument("--repo-root", help="repository the plan changes (default: the git root above PLAN)")
    ap.add_argument("--base", help="commit the plan starts from: files absent there count as created")
    ap.add_argument("--progress", help="a run's progress JSONL: overlay each task's latest state on the page and sidecar")
    args = ap.parse_args(argv)
    if not (args.out or args.json_out or args.lint):
        ap.error("nothing to do: pass --lint, --out or --json")
    if args.progress and not os.path.isfile(args.progress):
        ap.error("progress file not found: %s" % args.progress)
    m = load(args.plan, args.display_path, args.repo_root, args.base)
    pr = None
    if args.progress:
        pr, warns = load_progress(args.progress, m)
        for w in warns:
            print(w, file=sys.stderr)
    if args.out:
        with open(args.out, "wb") as fh:
            fh.write(render_html(m, pr).encode("utf-8", "replace"))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(sidecar(m, pr), fh, indent=1, ensure_ascii=True)
            fh.write("\n")
    if args.lint:
        out = getattr(sys.stdout, "buffer", None)
        rep = lint_report(m)
        if out is not None:
            out.write(rep.encode("utf-8", "replace"))
            out.flush()
        else:
            sys.stdout.write(rep)
        return 1 if m.errors else 0
    c = m.counts
    done = (" · %d of %d done" % (pr.counts["done"], pr.total)) if pr is not None else ""
    print("wrote %s · %d tasks · %d files · %d tests · %d flags · %d lint errors%s"
          % (args.out or args.json_out, c["tasks"], c["files"], c["tests"], c["flags"], c["errors"], done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
