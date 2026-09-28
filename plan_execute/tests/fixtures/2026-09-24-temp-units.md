# Temperature units

**Goal:** Convert temperatures between Celsius and Fahrenheit from one helper module.
**Decisions:** `docs/plans/2026-09-24-temp-units.decisions.md`

## Global Constraints
- Only `temps/` and `tests/` change.
- Standard library only.
- Test command: `python -m pytest tests -q`

## Review Focus
1. `to_f(-40)` → `-40.0`. Pinned by `test_to_f_minus_40` in Task 1.
2. An unknown unit string → `ValueError`. Pinned by `test_unknown_unit` in Task 2.

## Plan View

**Headline:** One module converts temperature units

### Asked
Add Celsius and Fahrenheit conversion helpers and a unit-string parser.

### Phases
- Conversions · Task 1
- Parsing · Task 2

### Architecture
After · The parser calls the conversion helpers
```mermaid
flowchart LR
  a_parse["parse.py"] -->|calls| a_convert["convert.py"]
```

### Workflow
A unit string becomes a number · Task 2
```mermaid
flowchart LR
  w_in["unit string"] -->|split by| w_parse["parse"]
  w_parse -->|returns| w_out["value and unit"]
  w_parse -.->|unknown unit| w_err["ValueError"]
```

### Decisions
- D1 floats, never `Decimal` · Task 1
  - Callers already pass floats · rejected: `Decimal`, which no caller needs

### Assumptions
- A1 callers pass upper-case unit letters · Task 2
  - fails if a caller passes `c` · check: grep the callers

### Not in this plan
- N1 Kelvin support
  - No caller needs it yet.

### Risks
- the -40 round trip drifts · Task 1
- an unknown unit is accepted silently · Task 2

---

### Task 1: Conversion helpers
**Why:** one place converts units
**Depends on:** none

**Files:**
- Create: `temps/convert.py`
- Test: `tests/test_convert.py`

**Interfaces:**
- Produces: `to_f(c: float) -> float`
- Produces: `to_c(f: float) -> float`

**Do:**
1. `to_f(c)` returns `c * 9 / 5 + 32`; `to_c(f)` returns `(f - 32) * 5 / 9`.

**Tests:**
- `test_to_f_minus_40`: `to_f(-40)` → `-40.0`
- `test_round_trip`: `to_c(to_f(21.5))` → `21.5` within `1e-9`

**Done when:** `python -m pytest tests/test_convert.py -q` passes; `python -c "from temps.convert import to_f; print(to_f(-40))"` prints `-40.0`

---

### Task 2: Unit string parser
**Why:** callers pass strings like `21.5C`
**Depends on:** Task 1

**Files:**
- Create: `temps/parse.py`
- Test: `tests/test_parse.py`

**Interfaces:**
- Consumes: `to_f(c: float) -> float` (Task 1)
- Produces: `parse(s: str) -> tuple`

**Do:**
1. `parse("21.5C")` returns `(21.5, "C")`; the unit is the last character, `C` or `F`.
2. Any other unit raises `ValueError("unknown unit: <u>")`.

**Tests:**
- `test_parse_celsius`: `"21.5C"` → `(21.5, "C")`
- `test_unknown_unit`: `"3K"` → `ValueError`

**Done when:** `python -m pytest tests -q` passes; `python -c "from temps.parse import parse; print(parse('21.5C'))"` prints `(21.5, 'C')`
