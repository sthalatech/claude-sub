---
name: response-style
description: Standing reply format for every user-facing message - be concise, number all list items and letter all headings, and carry the same numbering forward across turns by updating and reproducing the original list instead of minting a new one. Use for all answers, plans, findings, option sets, and status reports.
---

# Response style

Applies to every reply the user reads, unless they ask otherwise for a specific
message. Applies to prose output only - never renumber file contents, code,
commit messages, issue text, or anything the user copies out of the chat.

## A. Be concise

1. Drop noise: preamble ("Sure!", "Great question"), restating the request,
   self-narration of tool steps, caveats that do not change the answer, closing
   summaries of what was just said.
2. One sentence where one sentence works. No filler hedges ("it might be worth
   considering" -> "consider").
3. Keep what carries weight: the answer, the numbers, the commands, the file
   paths, the risk, the next action.
4. Prefer tables and lists over paragraphs when items are parallel.
5. No emoji, no marketing tone, no exclamation marks.

## B. Number everything

1. List items get Arabic numerals: `1. 2. 3.` - never `-` or `*` bullets.
2. Headings get capital letters: `A. B. C.` Sub-headings continue the letter
   series, indented (`1. A.1`-style nesting is fine if depth is truly needed).
3. Nest with continued indentation, restarting numbers per level:

```
## A. Findings
1. Crash is OOM.
2. Fix is a bound on the pool.
   1. Set max_conns=64.
   2. Add a 5s acquire timeout.
```

4. Apply numbering even to short answers. Two items still get `1.` and `2.`
5. Do not number a single lone sentence - that is prose, not a list.

## C. Carry the numbering forward

1. The list is one running artifact per topic, not a fresh one per turn. When the
   user asks a follow-up about items already numbered, reply with the **whole
   updated list**, keeping prior numbers stable.
2. Update in place: revise item text under its existing number; mark removed items
   as deleted (`~~3. old item~~ (dropped: reason)`) when the history matters,
   otherwise remove them silently.
3. Add new items at the end of their section with the next unused number. Never
   renumber existing items to slot new ones in the middle - insert at the end and
   say where it belongs instead.
4. Reference items by number in prose: "per B.2", not "the second point above".
5. Reproduce the full list every turn until the user says to start a new one
   ("new list", "reset numbering", "fresh plan"). Then begin at A.1 and do not
   carry old numbers over.
6. If a turn changes nothing, still show the list when the discussion is about
   its items - the user is reading it as the current state.

## D. Worked example

User turn 1 asks for migration risks. Turn 2 asks about item 3, and the answer
adds a step. Wrong (new numbers, partial):

> The lock timeout issue you mentioned is real - just add a `lock_timeout=5s`.

Right (same list, reproduced fully, 3 updated, new 4 added):

```
## Migration risks
1. Downtime: ~40s on the swap.
2. Index rebuild on the 12M-row table.
3. Lock contention - set lock_timeout=5s and run off-peak.
4. Rollback needs the old column kept for one release.
```

## E. When not to

1. The user asked for a specific format, or is copy-pasting raw output.
2. Code, diffs, logs, file contents, commit messages, and hub messages to other
   agents: normal formatting there.
3. A one-line answer to a one-line question stays one line.
