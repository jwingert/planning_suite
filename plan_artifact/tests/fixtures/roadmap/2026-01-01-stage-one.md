# Widget cache Implementation Plan

**Goal:** Cache rendered widgets on disk so a repeat render of the same spec skips the renderer.
**Decisions:** `good.decisions.md`

## Global Constraints

- Only `widgets/`, `tests/` and `docs/` change.
- No new dependencies; standard library only.
- Test command: `python -m pytest tests -q`

## Review Focus

1. A spec edited after caching → the next render misses. Pinned by `test_key_changes_with_spec` in Task 2.
2. Evict while a reader holds the entry → the entry survives. Pinned by `test_eviction_waits_for_reader` in Task 3.

## Plan View

**Headline:** Repeat renders read one on-disk cache

### Asked
Cache rendered widgets on disk so repeat renders of the same spec are fast

### Phases
- Store and keys · Task 1, Task 2
- Read-through render · Task 3
- Operator notes · Task 4

### Architecture
Before · Every render calls the slow renderer
```mermaid
flowchart LR
  b_caller["caller"] -->|calls| b_render["render.py"]
  b_render -->|draws with| b_engine["renderer"]
  b_render -->|writes| b_tmp["temp files"]
  %% ⓘ b_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% ⓘ b_tmp: scratch files under `/tmp`, never cleaned.
  %% file b_engine: widgets/engine.py
```
After · Render reads through one cache
```mermaid
flowchart LR
  subgraph a_pkg["widgets/"]
    a_render["render.py"] -->|looks up| a_cache["cache.py"]
    a_cache -->|hashes with| a_keys["keys.py"]
  end
  a_caller["caller"] -->|calls| a_render
  a_render -.->|on miss| a_engine["renderer"]
  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% file a_engine: widgets/engine.py
```

### Workflow
A miss renders once, then caches · Task 3
```mermaid
flowchart TB
  w_spec["widget spec"] -->|hashed by| w_key["spec key"]
  w_key -->|looked up in| w_store["cache store"]
  w_store -->|hit returns| w_out["rendered widget"]
  w_store -.->|miss calls| w_engine["renderer"]
  w_engine -->|stored in| w_store
```

### Decisions
- D1 cache lives under `~/.cache/widgets` · Task 1
  - Keeps generated files out of the repository.
- D2 key is sha256 of the canonical spec · Task 2

### Assumptions
- A1 renderer output is identical for one spec · Task 3
  - fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal

### Not in this plan
- N1 size-based eviction
  - entry-count eviction covers current use; revisit if disk use grows

### Risks
- stale entry served after a spec change · Task 2
- eviction deletes an entry being read · Task 3

### Operator steps
- clear the old folder `/srv/data/widgets/tmp` by hand · Task 4
  - Only after Task 3 lands.

### Terms
- spec key · sha256 of the canonical widget spec
- read-through · a lookup that renders and stores on a miss

---

### Task 1: On-disk cache store
**Why:** one store for rendered widgets
**Depends on:** none

**Files:**
- Create: `widgets/cache.py`
- Test: `tests/test_cache.py`

**Interfaces:**
- Produces: `Store(root: Path)`
- Produces: `Store.put(key: str, data: bytes) -> None`
- Produces: `Store.get(key: str) -> bytes | None`

**Do:**
1. Add `Store` to `widgets/cache.py`: `put` writes `data` to `root / key`; `get` returns those bytes, or `None` when the file is absent.

**Tests:**
- `test_put_get`: `put("k", b"v")` → `get("k") == b"v"`

**Done when:** `python -m pytest tests -q` passes; `python -m pytest tests/test_cache.py -q` prints `1 passed`

---

### Task 2: Spec keys
**Why:** stale entries never match a changed spec
**Depends on:** Task 1
**Behavior changes:** cache key: spec object id → sha256 of the spec

**Files:**
- Create: `widgets/keys.py`
- Test: `tests/test_keys.py`

**Interfaces:**
- Produces: `spec_key(spec: dict) -> str`

**Do:**
1. Add `spec_key` to `widgets/keys.py`, exactly:

```python
def spec_key(spec: dict) -> str:
    blob = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
```

**Tests:**
- `test_key_ignores_dict_order`: `{"a": 1, "b": 2}` and `{"b": 2, "a": 1}` → `spec_key(a) == spec_key(b)`
- `test_key_changes_with_spec`: `{"a": 1}` vs `{"a": 2}` → `spec_key(a) != spec_key(b)`

**Done when:** `python -m pytest tests -q` passes; `python -c "from widgets.keys import spec_key; print(len(spec_key({})))"` prints `64`

---

### Task 3: Read-through render that stores every miss in the cache folder on disk
**Why:** repeat renders skip the renderer
**Depends on:** Task 1, Task 2
**Patches:** Task 1 · `widgets/cache.py` · adds a read lock
**Label:** Read-through render

**Files:**
- Modify: `widgets/render.py`
- Modify: `widgets/cache.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `Store.get(key: str) -> bytes | None` (Task 1)
- Consumes: `spec_key(spec: dict) -> str` (Task 2)

**Do:**
1. In `widgets/render.py`, `render(spec)` returns `Store.get(spec_key(spec))` when it is not `None`; otherwise it calls the engine, stores the bytes with `Store.put` and returns them.
2. In `widgets/cache.py`, eviction skips every entry a reader holds open.

**Tests:**
- `test_second_render_hits`: render one spec twice → `engine.draw` runs once
- `test_eviction_waits_for_reader`: evict while a reader holds the entry → `get(key)` still returns its bytes

**Done when:** `python -m pytest tests -q` passes; `python -m pytest tests/test_render.py -q` prints `2 passed`

---

### Task 4: Operator notes
**Why:** operators know when to clear the old folder
**Depends on:** Task 3

**Files:**
- Create: `docs/cache.md`

**Do:**
1. Write `docs/cache.md`: the store lives under `~/.cache/widgets`; delete `/srv/data/widgets/tmp` by hand once Task 3 lands.

**Done when:** `grep -q /srv/data/widgets/tmp docs/cache.md` succeeds; `grep -c "~/.cache/widgets" docs/cache.md` prints `1`
