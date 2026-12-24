# Shared skills

Copied from the MICE project, which sends a pull request here when a skill changes. Every AI (Claude, Codex, Gemini) reads the same files.
Pick the skill that matches the work and read its `SKILL.md`. A skill never overrides this repo's own rules.

- Any web page work: `webapp-design`, `impeccable`, `frontend-design`
- After changing a web page: `agent-browser`, `break-ui`, `fix-layout-shift`
- Animation: `animate`, `review-animations`, `animation-performance`
- Replies and token use: `caveman`, `plain-speak`, `token-thrift`

Sources and licenses:

- `animate`, `review-animations`, `animation-performance`, `break-ui`, `fix-layout-shift`: [emilkowalski/skills](https://github.com/emilkowalski/skills), MIT, [EMIL-LICENSE](EMIL-LICENSE)
- `impeccable`: [pbakaus/impeccable](https://github.com/pbakaus/impeccable), Apache-2.0, [IMPECCABLE-LICENSE](IMPECCABLE-LICENSE). Its `scripts/` folder is not copied: use the "Launcher unavailable" steps in its `SKILL.md`.
- `agent-browser`: [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser), Apache-2.0, [AGENT-BROWSER-LICENSE](AGENT-BROWSER-LICENSE). The browser program itself is a separate install.
