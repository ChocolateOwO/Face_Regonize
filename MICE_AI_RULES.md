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
9. Shared skills (`.agents/skills/`, list in its `README.md`): bundled in git so every PC and AI (Claude, Codex, Gemini) uses the same skills. Read the matching `SKILL.md` yourself, without being asked:
   - Before making or changing a web page: `webapp-design` and `impeccable` (and `frontend-design` for a new look)
   - After changing a web page: open the real page and look at it at phone and desktop width with test data, then go through `agent-browser`, `break-ui` and `fix-layout-shift`. Say which of these you ran.
   - Animation: `animate` before, `review-animations` after (`animation-performance` when it is not smooth)
   - Communication & token thrift: `caveman`, `plain-speak`, `token-thrift`
   - If a skill or a tool it needs is missing, say so. Never claim a skill was used when it was not.
10. Work on a branch and open a pull request. Do not push to `main`. Before starting, fetch and check that nobody else is working on the same files.
11. From 4 files or about 150 changed lines, write a short plan first. For 8 files or more, or risky work (login, data, install, update), have a second AI argue against the plan, at most 2 rounds.
12. Before you start each new task from the person, look for what the person did not think of, what is unclear and what is wrong. Say only what is real, with the reason and a better option, unasked and before the step it affects. Nothing found: just start; never make up an objection. If the person is not convinced and the problem is still real, argue again with a new reason until they agree or say to do it. Wait for the answer first only when the step cannot be undone and the person did not order it, or when another rule here says to ask first. The same goes for a problem found later.
13. When you start work, and in each progress report, say what is left, why, and one tight clock time from similar past work (a range of 30 minutes at most); say unknown rather than invent one. Once that time passes and the work is not done, tell the person a new time the same way, with what is still left and why.
14. Root cause: do not name a cause before it is proven. Follow the data through every step from the source to the screen and check each one, compare with a case that works, then switch the suspected cause off and on and see the fault go and come back. Until then call it a guess and say what would prove it; where it cannot be switched, say which evidence stands in for that.
15. Cameras in tests: open only the PC's own camera, by its name. Never open a camera by number, the browser's default camera or a phone camera ("Windows Virtual Camera", Galaxy, iPhone): it wakes the person's phone. Browser tests use a fake camera (`--use-fake-device-for-media-stream`). The product itself still lists phone cameras.
16. Report every finding: write each result down the moment a job, test or trial ends. Before the final report go through all of them and give every finding, also speed, a bad result and what was not run.
