# widget cache · decisions

**Asked:** Cache rendered widgets on disk so repeat renders of the same spec are fast

## Decided
- D1 write to a temp file, then `os.replace` · a reader sees the old file or the new one, never a partial one · rejected: `fcntl` locks (POSIX only, held across slow renders)
- D2 key is sha256 of the spec as sorted JSON · an in-place edit yields a new key · rejected: `id(spec)` (a mutated spec keeps its id)
- D3 cache lives under `~/.cache/widgets` · generated files stay off the shared disk · rejected: `/srv/data/widgets` (other hosts write to it)
- D4 evict by entry count, newest 500 kept · added by user · counting files needs no shared state · rejected: a byte cap (needs a running total across processes)

## Open

## Assumptions
- A1 renderer output is identical for one spec · fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal
- A2 `os.replace` is atomic on the cache disk · fails if `~/.cache` sits on a network mount · check: unchecked

## Not in this plan
- N1 size-based eviction · entry-count eviction covers current use; revisit if disk use grows
- N2 cleaning `.tmp` files left by crashed writers · rare, and deleting the cache folder clears them
- N3 one cache shared across machines · each host renders for itself today
