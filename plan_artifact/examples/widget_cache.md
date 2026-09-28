# Widget render cache

**Goal:** Repeat renders of the same widget spec read a bounded on-disk cache instead of the renderer.
**Decisions:** `widget_cache.decisions.md`

## Global Constraints

- Only `widgets/`, `tests/` and `docs/` change.
- Standard library only; no new dependencies.
- Python 3.9: signatures write `Optional[X]`, never `X | None`.
- The cache root is `~/.cache/widgets`; tests pass a `tmp_path` root instead.
- Test command: `python -m pytest tests -q`

## Review Focus

1. A spec edited in place after a cached render → `spec_key` changes, so the next render misses. Pinned by `test_key_changes_after_in_place_edit` in Task 2.
2. A reader runs while a writer stores the same key → it gets the old bytes or `None`, never partial bytes. Pinned by `test_put_is_atomic` in Task 1.
3. 500 entries with equal mtimes, then one `put` → the new entry survives and 500 entries remain. Pinned by `test_evict_keeps_the_new_entry` in Task 4.

## Plan View

**Headline:** Repeat renders read one bounded disk cache

### Asked
Cache rendered widgets on disk so repeat renders of the same spec are fast

### Phases
- Store and keys · Task 1, Task 2
- Read-through render · Task 3
- Eviction and notes · Task 4, Task 5

### Architecture
Before · Every render calls the slow renderer
```mermaid
flowchart LR
  b_caller["caller"] -->|calls| b_render["render.py"]
  b_render -->|draws with| b_engine["renderer"]
  b_render -->|writes| b_tmp["temp files"]
  %% ⓘ b_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% ⓘ b_tmp: one scratch file per render under `/srv/data/widgets/tmp`, never cleaned.
  %% file b_engine: widgets/engine.py
```
After · Render reads through one cache
```mermaid
flowchart LR
  subgraph a_pkg["widgets/"]
    a_render["render.py"] -->|keys with| a_keys["keys.py"]
    a_render -->|looks up| a_cache["cache.py"]
  end
  a_caller["caller"] -->|calls| a_render
  a_render -.->|on miss| a_engine["renderer"]
  a_cache -->|stores in| a_dir["cache folder"]
  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% ⓘ a_dir: one file per spec key under `~/.cache/widgets`; Task 4 keeps the newest 500.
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
Each put keeps the newest 500 entries · Task 4
```mermaid
flowchart TB
  w_put["put entry"] -->|then| w_count["count entries"]
  w_count -->|over 500| w_old["delete oldest"]
  w_old -.->|never deletes| w_new["entry just written"]
  w_count -->|500 or fewer| w_done["return"]
```

### Decisions
- D1 write to a temp file, then `os.replace` · Task 1
  - A reader sees the old file or the new one, never a partial one · rejected: `fcntl` locks, POSIX only and held across slow renders
- D2 key is sha256 of the spec as sorted JSON · Task 2
  - An in-place edit yields a new key · rejected: `id(spec)`, which a mutated spec keeps
- D3 cache lives under `~/.cache/widgets` · Task 3
  - Generated files stay off the shared disk · rejected: `/srv/data/widgets`, which other hosts write to
- D4 evict by entry count, newest 500 kept · added · Task 4
  - Counting files needs no shared state · rejected: a byte cap, which needs a running total across processes

### Assumptions
- A1 renderer output is identical for one spec · Task 3
  - fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal
- A2 `os.replace` is atomic on the cache disk · Task 1
  - fails if `~/.cache` sits on a network mount · check: unchecked

### Not in this plan
- N1 size-based eviction
  - Entry-count eviction covers current use; revisit if disk use grows.
- N2 cleaning `.tmp` files left by crashed writers
  - Rare, and deleting the cache folder clears them.
- N3 one cache shared across machines
  - Each host renders for itself today.

### Risks
- stale entry after an in-place spec edit · Task 2
- torn read during a concurrent write · Task 1
- eviction deletes the entry just written · Task 4

### Operator steps
- delete the old folder `/srv/data/widgets/tmp` by hand · Task 3
  - Only after Task 3 lands; nothing writes there afterwards.

### Terms
- spec key · sha256 of the widget spec as JSON with sorted keys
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
- Produces: `Store.get(key: str) -> Optional[bytes]`

**Do:**
1. Add class `Store` to `widgets/cache.py`. `Store(root)` stores `root` and calls `root.mkdir(parents=True, exist_ok=True)`.
2. `put(key, data)` writes `data` to a file from `tempfile.mkstemp(dir=root, suffix=".tmp")`, then `os.replace`s it onto `root / key`. On any exception it deletes that `.tmp` file and re-raises.
3. `get(key)` returns the bytes of `root / key`, or `None` when the file does not exist.

**Tests:**
- `test_put_get`: `put("k", b"v")` → `get("k") == b"v"`
- `test_get_missing`: empty store → `get("k") is None`
- `test_put_is_atomic`: `os.replace` patched to raise `OSError` → `put` raises, `get("k") is None`, no `.tmp` file in `root`

**Done when:** `python -m pytest tests -q` passes; `python -c "import pathlib, tempfile; from widgets.cache import Store; s = Store(pathlib.Path(tempfile.mkdtemp())); s.put('k', b'v'); print(s.get('k'))"` prints `b'v'`

---

### Task 2: Spec keys
**Why:** an edited spec never matches its old entry
**Depends on:** none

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
- `test_key_ignores_dict_order`: `a = {"a": 1, "b": 2}`, `b = {"b": 2, "a": 1}` → `spec_key(a) == spec_key(b)`
- `test_key_changes_after_in_place_edit`: `k1 = spec_key(spec)` for `spec = {"a": 1}`, set `spec["a"] = 2`, `k2 = spec_key(spec)` → `k1 != k2`
- `test_key_rejects_unserializable`: `{"a": object()}` → `TypeError`

**Done when:** `python -m pytest tests -q` passes; `python -c "from widgets.keys import spec_key; print(len(spec_key({})))"` prints `64`

---

### Task 3: Read-through render
**Why:** repeat renders skip the renderer
**Depends on:** Task 1, Task 2
**Behavior changes:** `render`: always calls the renderer → reads the cache first

**Files:**
- Modify: `widgets/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `Store(root: Path)` (Task 1)
- Consumes: `Store.put(key: str, data: bytes) -> None` (Task 1)
- Consumes: `Store.get(key: str) -> Optional[bytes]` (Task 1)
- Consumes: `spec_key(spec: dict) -> str` (Task 2)
- Produces: `render(spec: dict, store: Optional[Store] = None) -> bytes`

**Do:**
1. In `widgets/render.py`, `render(spec, store=None)` computes `key = spec_key(spec)` and returns `store.get(key)` when that is not `None`. Otherwise it calls `engine.draw(spec)` as today, passes the bytes to `store.put(key, data)` and returns them.
2. When `store` is `None`, use one module-level `Store(Path("~/.cache/widgets").expanduser())`, built on the first call and reused.
3. Delete the write to `/srv/data/widgets/tmp` from `render`.

**Tests:**
- `test_second_render_hits`: render one spec twice with a `tmp_path` store, `engine.draw` counted → `draw` runs once; both calls return equal bytes
- `test_edited_spec_misses`: render `spec`, set `spec["a"] = 2`, render again → `draw` runs twice
- `test_no_tmp_folder_write`: render one spec with a `tmp_path` store → nothing opened under `/srv/data/widgets/tmp`

**Done when:** `python -m pytest tests -q` passes; `python -c "import pathlib, tempfile; from widgets.cache import Store; from widgets.render import render; s = Store(pathlib.Path(tempfile.mkdtemp())); a = render({'a': 1}, s); print(a == render({'a': 1}, s), len(list(s.root.iterdir())))"` prints `True 1`

---

### Task 4: Entry-count eviction
**Why:** the cache folder stays bounded
**Depends on:** Task 1
**Patches:** Task 1 · `widgets/cache.py` · `put` evicts past `max_entries`
**Behavior changes:** `Store.put`: keeps every entry → keeps the newest 500

**Files:**
- Modify: `widgets/cache.py`
- Test: `tests/test_cache.py`

**Interfaces:**
- Produces: `Store(root: Path, max_entries: int = 500)`
- Produces: `Store.evict(keep: str) -> int`

**Do:**
1. `Store.__init__` takes `max_entries: int = 500` and stores it.
2. Add `evict(keep)`: list the files in `root` whose names do not end in `.tmp`. While more than `max_entries` remain, delete the oldest by `st_mtime`, ties broken by name, skipping `keep`. Ignore `FileNotFoundError` for a file another process removed first. Return the number deleted.
3. `put` calls `self.evict(keep=key)` after its `os.replace`.

**Tests:**
- `test_evict_keeps_newest`: 5 files written straight into `root` with mtimes 1 to 5, `max_entries=3`, `evict(keep="")` → the files with mtimes 3, 4, 5 remain; returns 2
- `test_evict_keeps_the_new_entry`: 500 entries with mtime `2**31`, then `put("new", b"x")` → `get("new") == b"x"` and 500 entries remain
- `test_evict_skips_tmp_files`: `x.tmp` in `root` with `max_entries` exceeded → `x.tmp` still exists

**Done when:** `python -m pytest tests -q` passes; `python -c "import pathlib, tempfile; from widgets.cache import Store; print(Store(pathlib.Path(tempfile.mkdtemp())).max_entries)"` prints `500`

---

### Task 5: Operator notes
**Why:** operators know where the cache lives
**Depends on:** Task 4

**Files:**
- Create: `docs/cache.md`

**Do:**
1. Write `docs/cache.md`: the store lives under `~/.cache/widgets` and keeps the newest 500 entries; deleting that folder is always safe; delete the old `/srv/data/widgets/tmp` by hand once Task 3 lands.

**Done when:** `python -m pytest tests -q` passes; `python -c "t = open('docs/cache.md').read(); print(all(s in t for s in ('~/.cache/widgets', '500', '/srv/data/widgets/tmp')))"` prints `True`
