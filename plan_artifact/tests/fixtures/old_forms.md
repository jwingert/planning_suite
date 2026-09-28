# legacy loader Implementation Plan

**Goal:** Port the loader into `pkg/io/` with no behavior change.

## Global Constraints

- Keep `pkg/io/legacy.py` importable.

---

## Task 1: Move the reader

**Files:** Create `pkg/io/reader.py`, modify `pkg/io/legacy.py:12-40` and `pkg/io/__init__.py`

Steps as a numbered list:

1. Run: `pytest tests/io -q`
2. Expected: PASS

```bash
git mv pkg/legacy_reader.py pkg/io/reader.py
git add pkg/io/legacy.py pkg/io/__init__.py
```

## Task 2: Tests for the reader

**Files:**
- `tests/io/test_reader.py` (new)
- Move: `tests/test_old.py` → `tests/io/test_old.py`
- Modify: `reader.py`, `tests/io/fixtures/`

```python
async def test_async_read():
    pass

def test_sync_read():
    pass
```

```bash
git add tests/io/test_reader.py tests/io/fixtures/sample.json \
    pkg/io/reader.py
git mv tests/test_old.py tests/io/test_old.py
```

## Task 3: Docs

**Files:** see Task 1

Nothing else.
