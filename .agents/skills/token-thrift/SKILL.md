---
name: token-thrift
description: >
  Cut token and context use during the WORK itself — how files get searched, read and
  edited, and how results get reported — without cutting task quality. Complements
  caveman, which only compresses the reply text. Use when the user asks to save tokens,
  reduce context, work more efficiently, or when a session is long and context is filling
  up. Applies by default to every task on every project.
---

# Token thrift

Rule: **never trade correctness for tokens.** If a shortcut risks a wrong answer, take the
expensive path. Everything below saves tokens on work that produced nothing.

## Reading files

- **Search before reading.** `Grep` with `output_mode:"content"`, `-n`, and `-C 3` answers
  "where is X and what does it look like" for a fraction of a full read.
- **Read the range, not the file.** Big file, known location → `offset` + `limit`.
- **Never re-read a file you just wrote or edited.** Edit/Write fail loudly; a verification
  read proves nothing the tool did not already guarantee.
- **Never re-read to double-check something already in context.** If it is in the
  conversation, it is known.
- Cap exploratory searches with `head_limit`. 250 matching lines never taught anyone more
  than the first 20.
- Reading a whole file is right when you will edit most of it, or when a partial read would
  make you guess at structure. Do it then, without hesitation.

## Tool calls

- **Batch independent calls in one block.** Two greps that don't depend on each other go in
  one message, not two round trips.
- **Prefer `Edit` over `Write`** on existing files — `Write` re-sends the whole file.
- **Don't spawn subagents.** Every subagent starts cold and re-derives context you already
  have. Only when the user asks for one.
- **Don't shell out for what a tool does.** `Read` beats `cat`, `Grep` beats `rg`,
  `Glob` beats `find` — same result, less framing overhead.
- One targeted test/check run while iterating; the full suite once, at the end.

## Output

- **Never paste file contents back to the user.** Reference `path:line`. They have the file.
- **Never restate the request** before doing it, or summarize what you just did in a
  paragraph when one line does it.
- **Don't narrate tools.** No "Let me search for…", "Now I'll read…".
- **Quote the shortest decisive line** from an error or log, not the dump. Full logs only
  when asked.
- **No preamble, no epilogue.** Answer, then stop. No "Let me know if you'd like…".
- Report what changed as a short list of `file:line` + what and why.

## Where thrift stops

Spend the tokens freely on:

- reading the code you are about to change, properly
- multi-step or destructive sequences — spell them out in full, in order
- security warnings and irreversible-action confirmations
- anything the user said they did not understand
- the actual code, commit messages, PRs, and docs you write — those are written normally,
  at full length, never compressed

Terse means fewer wasted tokens, not fewer facts. If cutting a sentence removes information
the user needs to act, keep the sentence.
