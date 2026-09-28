# widget cache Implementation Plan

> **For agentic workers:** implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cache rendered widgets on disk so a repeat render of the same spec skips the renderer.

**Architecture:** A `widgets/cache.py` store keyed by a spec hash; `widgets/render.py` reads through it.

**Tech Stack:** Python 3.9, pytest

**Spec:** `docs/specs/2026-09-01-widget-cache.md`

**View:** https://claude.ai/code/artifact/00000000-0000-0000-0000-000000000000

## Global Constraints

- Only `widgets/`, `tests/` and `docs/` change.
- No new dependencies; standard library only.
- Test command: `python -m pytest tests -q`.

## Review Focus

1. A stale cache entry is never served after the spec changes. Pinned in Task 2.
2. Eviction never deletes an entry that is being read. Pinned in Task 3.

## File map

| file | responsibility | task |
|---|---|---|
| `widgets/cache.py` | on-disk store | 1 |
| `widgets/keys.py` | spec hash | 2 |
| `widgets/render.py` | read-through render | 3 |
| `docs/cache.md` | operator notes | 4 |

## Plan View

### Architecture
Before · render always calls the renderer
```mermaid
flowchart LR
  b_caller["caller"] -->|calls| b_render["render.py"]
```
After · render reads through one cache
```mermaid
flowchart LR
  subgraph a_pkg["widgets/"]
    a_render["render.py"] -->|looks up| a_cache["cache.py"]
    a_cache -->|hashes with| a_keys["keys.py"]
  end
  a_caller["caller"] -->|calls| a_render
```

### Workflow
spec · key · hit or render · store
```mermaid
flowchart TB
  w_spec["spec"] -->|hashed by| w_key["key"]
  w_key -->|looks up| w_store["store"]
  w_store -->|miss renders| w_render["render"]
```

### Decisions
- key = sha256 of the canonical spec JSON · stable across processes
- entries never expire by age · eviction is size-based only

### Operator steps
- delete `/var/cache/widgets/` once after deploy · old entries use the v0 layout

---

### Task 1: On-disk cache store

**Why:** one place that reads and writes entries
**Depends on:** none

**Files:**
- Create: `widgets/cache.py`
- Test: `tests/test_cache.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cache.py
from widgets.cache import Cache


def test_roundtrip(tmp_path):
    c = Cache(tmp_path)
    c.put("k", b"v")
    assert c.get("k") == b"v"


def test_missing_key_returns_none(tmp_path):
    assert Cache(tmp_path).get("nope") is None
```

- [ ] **Step 2: Run it and watch it fail**

Run: `python -m pytest tests/test_cache.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'widgets.cache'`

- [ ] **Step 3: Write the store**

```python
# widgets/cache.py
from pathlib import Path


class Cache:
    def __init__(self, root):
        self.root = Path(root)

    def get(self, key):
        p = self.root / key
        return p.read_bytes() if p.exists() else None

    def put(self, key, data):
        (self.root / key).write_bytes(data)
```

- [ ] **Step 4: Commit**

```bash
git add widgets/cache.py tests/test_cache.py
git commit -m "feat(widgets): on-disk cache store"
```

### Task 2: Spec keys

**Why:** same spec, same key; changed spec, new key
**Depends on:** Task 1
**Patches:** Task 1 · `widgets/cache.py` · keys entries by spec hash

**Files:**
- Create: `widgets/keys.py`
- Modify: `cache.py:5-9` (use the key helper)
- Test: `tests/test_keys.py`

- [ ] **Step 1: Test**

```python
# tests/test_keys.py
from widgets.keys import spec_key


def test_key_ignores_dict_order():
    assert spec_key({"a": 1, "b": 2}) == spec_key({"b": 2, "a": 1})
```

- [ ] **Step 2: Commit**

```bash
git add widgets/keys.py widgets/cache.py tests/test_keys.py
git commit -m "feat(widgets): spec keys"
```

### Task 3: Read-through render

**Why:** repeat renders skip the renderer
**Depends on:** Task 1, Task 2
**Patches:** Task 1 · `widgets/cache.py` · adds size-based eviction; Task 2 · `widgets/cache.py` · evicts by spec key
**Behavior changes:** `render()` returns cached bytes on a hit; `render(cache=None)` keeps the old path

**Files:**
- Modify: `widgets/render.py:10-40`, `cache.py`
- Test: `tests/test_render.py`

| case | expected |
|---|---|
| hit | cached bytes |
| miss | renders, then stores |

> Eviction runs after the store, never before the read.

- [ ] **Step 1: Test**
  - hit returns cached bytes
  - miss stores the result
    - and returns it

```python
# tests/test_render.py
def test_hit_skips_renderer(tmp_path):
    ...
```

- [ ] **Step 2: Commit**

```bash
git add widgets/render.py widgets/cache.py \
  tests/test_render.py
git commit -m "feat(widgets): read-through render"
```

### Task 4: Operator notes

**Why:** operators know how to clear the cache
**Depends on:** Task 3

**Files:**
- Create: `docs/cache.md`
- Modify: `/etc/widgets/widgets.conf` (cache_dir line; operator applies)

- [ ] **Step 1: Write the notes and commit**

```bash
git add docs/cache.md
git commit -m "docs(widgets): cache notes"
```
