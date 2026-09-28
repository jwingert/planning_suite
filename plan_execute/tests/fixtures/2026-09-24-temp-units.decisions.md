# temperature units · decisions

**Asked:** Add Celsius and Fahrenheit conversion helpers and a unit-string parser.

## Decided
- D1 floats, never `Decimal` · callers already pass floats · rejected: `Decimal` (no caller needs it)

## Open

## Assumptions
- A1 callers pass upper-case unit letters · fails if a caller passes `c` · check: grep the callers

## Not in this plan
- N1 Kelvin support · no caller needs it yet
