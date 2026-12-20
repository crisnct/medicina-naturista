# Assistant instructions

This directory contains project guidance and Claude Code configuration.
The repository contract is [AGENTS.md](../AGENTS.md); [CLAUDE.md](../CLAUDE.md) points Claude to it.

## Entry points

| Capability | Source | Skill adapter |
|---|---|---|
| Engineering role guides | `skills/medicina-engineering/` | `.agents/skills/medicina-engineering/SKILL.md` |
| OpenWolf protocol | `skills/openwolf/SKILL.md`, `rules/openwolf.md` | `.agents/skills/openwolf/SKILL.md` |
| Testing role | `agents/app-tester.md` | `.agents/skills/app-tester/SKILL.md` |
| Session handoff | `commands/handoff.md` | `.agents/skills/handoff/SKILL.md` |
| Visual review | `commands/designqc.md` | `.agents/skills/designqc/SKILL.md` |
| UI framework/design work | `commands/reframe.md` | `.agents/skills/reframe/SKILL.md` |
| Security audit | `commands/security-audit.md` | `.agents/skills/security-audit/SKILL.md` |
| Molecular ML (DeepChem) | `skills/deepchem/` | `.agents/skills/deepchem/SKILL.md` |
| Compound triage filters | `skills/medchem/` | `.agents/skills/medchem/SKILL.md` |
| GPU optimization | `skills/optimize-for-gpu/` | `.agents/skills/optimize-for-gpu/SKILL.md` |
| Scholarly paper search | `skills/paper-lookup/` | `.agents/skills/paper-lookup/SKILL.md` |
| Design tokens and slides | `skills/design-system/` | `.agents/skills/design-system/SKILL.md` |
| UI styling (shadcn/Tailwind) | `skills/ui-styling/` | `.agents/skills/ui-styling/SKILL.md` |
| UI/UX design intelligence | `skills/ui-ux-pro-max/` | `.agents/skills/ui-ux-pro-max/SKILL.md` |

Paths in the table are relative to this directory, except `.agents/`, which is at
the repository root. The skills are thin adapters to these maintained sources;
change the source rather than copying the full instructions into each adapter.

Do not claim instructions were loaded without reading them.

## Directory contents

| Path | Purpose |
|---|---|
| `agents/app-tester.md` | Testing role (Claude subagent) |
| `commands/` | Slash commands: `handoff`, `designqc`, `reframe`, `security-audit` |
| `skills/medicina-engineering/` | Role guides: Python development/review, architecture, draw.io, database, embeddings, Docker/CI |
| `skills/openwolf/`, `rules/openwolf.md` | OpenWolf protocol and always-on rules |
| `skills/deepchem/` | DeepChem molecular property prediction (MoleculeNet, SMILES featurization, ADMET/toxicity models) |
| `skills/medchem/` | Medicinal chemistry filters for compound triage (Lipinski/Veber/CNS rules, PAINS/NIBR/ChEMBL alerts) |
| `skills/optimize-for-gpu/` | GPU acceleration of scientific Python on NVIDIA (CuPy, RAPIDS, Numba-CUDA) with correctness and speed checks |
| `skills/paper-lookup/` | Scholarly search across 18 APIs (PubMed, Europe PMC, OpenAlex, Crossref, Unpaywall, ...) with provenance |
| `skills/design-system/` | Design tokens (primitive, semantic, component), component specs and slide generation |
| `skills/ui-styling/` | shadcn/ui, Tailwind CSS and canvas-based visual design |
| `skills/ui-ux-pro-max/` | UI/UX design intelligence: searchable styles, palettes, font pairings, UX guidelines and stack-specific guidance |
| Other files in `rules/` | Technical traps, loaded when a file matching their `paths` is read or edited; public, so nothing private |
| `settings.json`: `autoMemoryDirectory` | Agent memory in `.wolf/agent-memory/` (git-ignored, the repository is public) |
| `hooks/` | Repository-owned hooks: no-commit guard, Ruff check, OpenWolf adapter (see `hooks/README.md`) |
| `settings.json` | Claude hook registrations and the OpenWolf status line |
| `launch.json` | Preview servers: `naturist-app` (Uvicorn, port 7861) and `naturist-frontend` (Vite, port 5173) |

The application is bilingual (Romanian default, English): keep user-facing copy in
`src/backend/resources/texts.{ro,en}.toml` and prompts in `ai/prompts/` (`<name>.md` and `<name>_en.md`).
Role guides here describe the conventions; `AGENTS.md` and `README.md` remain authoritative.

## Shell

Adapt shell syntax to the active shell. For example, Bash's `PYTHONPATH=src command`
becomes `$env:PYTHONPATH = 'src'` followed by the command in PowerShell. Invoke the
project interpreter as `.venv/Scripts/python.exe` on Windows and `.venv/bin/python`
on Linux.

## Runtime-specific files

`settings.json` and `launch.json` are Claude configuration. Hooks use the repository-owned
`hooks/openwolf-compat.js` adapter; see [hook setup](hooks/README.md#openwolf-compatibility)
for verification and re-registration after an OpenWolf update. The hook scripts also
accept manual CLI arguments documented in [hooks/README.md](hooks/README.md).

OpenWolf bookkeeping is automatic only where hooks have actually been installed.
If its CLI is unavailable, use targeted file searches and report the missing bookkeeping
capability. Do not install it, invent session IDs, or fabricate hook events as a fallback.
Existing user restrictions on memory writes apply to `.wolf` files as well.

## Discovery verification

Check that `AGENTS.md` and all fourteen `.agents/skills/*/SKILL.md` adapters exist and their
source links resolve. Validate each skill with the installed skill-creator validator
when available. A host's skill picker is the final check of runtime discovery; refresh
or restart the session if its instruction inventory is stale. These repository files
do not modify global settings or install a plugin.
