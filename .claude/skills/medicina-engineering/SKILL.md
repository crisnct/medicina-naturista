---
name: medicina-engineering
description: Senior-engineer role guides for this repository — Python development, Python code review, architecture diagrams, draw.io diagrams, PostgreSQL/pgvector work, embeddings work, and Docker/GitHub Actions. Load the matching reference file before writing or reviewing code in that area.
---

# Engineering roles for medicina-naturista

Read the repository-root `AGENTS.md` first — it holds the shared project contract and invariants.
Read `.claude/README.md` for tool, shell and hook notes.
This file only
routes you to the right role guide; each one encodes how *this* codebase does the work.

| Task | Open |
|---|---|
| Writing or changing Python application code | [python-development.md](python-development.md) |
| Reviewing a diff, PR or branch of Python code | [python-code-review.md](python-code-review.md) |
| Any diagram — **draw.io is the format** | [draw-io.md](draw-io.md) |
| A diagram in `architecture/`: scope, content, verification | [architecture.md](architecture.md) |
| An `.xmind` file, only if the user names XMind | [xmind.md](xmind.md) |
| Schema, migrations, SQL, psycopg, transactions, locks | [database-engineering.md](database-engineering.md) |
| Embedding model, vectors, chunking, retrieval quality | [embeddings-engineering.md](embeddings-engineering.md) |
| Dockerfile, Compose, CI workflow, dependency locks | [devops-docker-ci.md](devops-docker-ci.md) |

Tasks cross roles. A change to fragment windowing is embeddings **and** database (the
index must be rebuilt atomically) **and** DevOps (the CI integration job must still
pass). Open each relevant file rather than guessing from the nearest one.

## Diagrams: draw.io

**draw.io is the format of every diagram** (the user's decision, 2026-12-13, when the XMind 8
workbooks were converted and deleted) → [draw-io.md](draw-io.md). If it belongs in
`architecture/`, read [architecture.md](architecture.md) with it: that file says what the
diagrams cover, what a diagram may claim, and how claims are verified.

One file per flow: never keep a second copy of a diagram in another format.

## Testing is a separate role

**The app-tester role covers every kind of test** (`.claude/agents/app-tester.md`) and
owns the conventions, fixtures and CI collection rules. These guides say how to write
*testable* code — pure logic in `core/`, injected clocks and pools, Protocol-typed ports
— and leave test conventions to that role. Read and apply it in the current session;
delegate only when the user or applicable instructions authorize delegation and the host
supports it. Preserve user restrictions on creating new tests.

## Checks

Claude registers two project hooks (`.claude/hooks/README.md`) that enforce:

- **Commits are blocked.** `git commit`, `merge`, `revert`, `cherry-pick`, `am`, `rebase`
  and `push` are refused — committing is the user's decision. Do the work in the working
  tree, then report it for review. `status`, `diff`, `log` and `add` still work. Do not
  look for a way around the block.
- **Python writes are ruff-checked.** After you write a `.py` file under `src/`, the hook
  runs `ruff format --check` and `ruff check` on it and reports a failure immediately.
  Fix it before moving on, and re-read the file afterwards — formatting may have moved
  the lines you were editing.

## Before claiming done

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m ruff check src
.venv/Scripts/python.exe -m ruff format --check src
.venv/Scripts/python.exe -m mypy
PYTHONPATH=src .venv/Scripts/python.exe -m unittest discover -s src/tests/unit -t src -v
```

The CPU environment is `.venv`; GPU index builds use the `vllm-embed` container started by the build. That is
the minimum gate — `.github/workflows/ci.yml` is authoritative and runs more (extra
per-file mypy invocations, per-job pytest files, integration, frontend, container).
Report what actually ran and what actually failed.
