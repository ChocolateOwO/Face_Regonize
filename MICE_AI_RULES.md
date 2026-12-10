# Rules for AI helpers (from the MICE project)
This repo's own rule files (AGENTS.md, CLAUDE.md, PROJECT_RULES.md and the like) come first. Where they differ from this file, follow them.

1. Read CODE_MAP.md first. It says what each file does. Open only the file or section you need; use rg and read 40-100 lines around a hit, not whole big files. Read/find/status jobs: use the cheapest model.
2. Keep CODE_MAP.md current: a new code file starts with one comment/docstring line saying what it does; after adding or moving files re-run the MICE tool tools/code_map_for.py (copy in the MICE repo) or edit the line by hand.
3. Tests that delete, move or migrate data (a registered face, a store version) use a temporary folder/database and their own free port, and remove it at the end. Never touch real data or a running app's data. Do not change test data while a person is trying the app.
4. Do not change without the owner: whatever this repo's own rule files protect. The MICE owner has locked nothing more; anything added later is listed here.
5. Package versions: keep a lock file of the tested versions (requirements.lock or the package-lock.json) and install exactly those on a new machine; upgrade in the lock after tests pass, never silently.
6. New machine: a short "run it on a new PC" section lives in README (install steps, where secrets live, test command). Keep it true.
7. Back up a file before overwriting it; never commit keys, passwords, face photos or private data (this repo may be public).
8. Every change: say what was not tested.
9. Shared skills (`.agents/skills/`): bundled in git so every PC and AI (Claude, Codex, Gemini) uses the same skills. Read the matching `SKILL.md` before working:
   - UI / web design: `.agents/skills/frontend-design/SKILL.md` (visual direction, typography) and `.agents/skills/webapp-design/SKILL.md` (tokens, layout, states, responsive checks)
   - Communication & token thrift: `.agents/skills/caveman/SKILL.md`, `.agents/skills/plain-speak/SKILL.md`, `.agents/skills/token-thrift/SKILL.md`
