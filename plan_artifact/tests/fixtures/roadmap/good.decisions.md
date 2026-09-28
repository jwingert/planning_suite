# widget cache · decisions

**Asked:** Cache rendered widgets on disk so repeat renders of the same spec are fast

## Decided
- D1 cache lives under `~/.cache/widgets` · keeps generated files out of the repository · rejected: `.cache/` in the repository (shows up in `git status`)
- D2 key is sha256 of the canonical spec · a changed spec never matches an old entry · rejected: `id(spec)` (a mutated spec keeps its id)

## Open

## Assumptions
- A1 renderer output is identical for one spec · fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal

## Not in this plan
- N1 size-based eviction · entry-count eviction covers current use; revisit if disk use grows
