# Senior architect — architecture documentation

Read repository-root `AGENTS.md` and `.claude/README.md` first.

The architect's job in this repository: which diagrams exist, what they are allowed to
claim, how a claim is verified, and which format each kind of diagram belongs in.

## Format rules

**`architecture/` is draw.io only** (the user's decision, 2026-12-13). The former XMind 8
workbooks were converted text for text and deleted; git history keeps them. Do not introduce
XMind, Mermaid, PlantUML or PNG substitutes there, nor a second copy of a flow.

**To create or edit a diagram, read [draw-io.md](draw-io.md) first**: it is the format
reference. This file tells you *what* to draw, that one tells you *how* to write it.

`l0-index-learning.drawio`, `l1-product-rankings.drawio`, `l2-product-safety.drawio` and
`facts-and-graph.drawio` are the one-page flows of the learning levels the index, the rankings, the safety lists and
the facts. `knowledge-graph.drawio` is the graph the facts build (`kg_edges`), not a flow: its structure, then a real
piece of it. `links-temporary-graph.drawio` is that graph as the links change it in memory.
`hybrid-index-generation.drawio` is the index step by step; `natural-product-condition-classification.drawio` is an
older view of the rankings (2026-10-22).

## The diagrams

Five of the six follow the same shape: an overview sheet of numbered stages, an
implementation-detail sheet, and a contracts/boundary-cases sheet, with
an Attachments page carrying the evidence behind the claims (files and hashes). They were reviewed on **2026-10-14** (the background report
workbook on 2026-10-15), except `hybrid-index-generation`, reviewed on **2026-12-13**.

**`hybrid-index-generation.drawio`** — how the index is built: eight ordered stages from
CLI start and `.env` through document discovery, R1/R2/D1 fragmentation, embedding and
publication. Two sheets (overview + detailed execution), 106 topics. Its central note
records that migrations commit separately in stage 2 while stages 6–8 publish the
generation **in several transactions, fenced by the marker `index_publication`**, that the
exclusive session lock covers preparation and embedding too, and it pins the SHA-256 of
`build_hybrid_index.py` and of `knowledge_index_build.py`.

**`fragment-search-and-scoring.drawio`** — how a message becomes ranked evidence: accept
query and capture A/B/C signals → validate index generation and source selection →
resolve conditions → compute `P1 / P2 · L · V` → rank and admit against the
whole-fragment budget → capture citations and relevance % → display with independent UI
filters → the separately-thresholded report request. Three sheets, 107 topics. Its note
states the two things easiest to misread: runtime retrieval is read-only, and **scores
measure retrieval relevance, not medical confidence.**

**`final-report-generation.drawio`** — the eight stages from reviewing local evidence
through owner authorization and search-snapshot reservation, evidence admission at the
report's `minScore`, the single selected Responses provider, citation validation and
partial-report rules, PDF rendering with cited bibliography, atomic publication, and
download or email. Three sheets, 122 topics. Documents the owner guard as signed token
plus DB revocation, and notes that configuration values shown are **code defaults, not a
claim about the live deployment**.

**`report-generation-background.drawio`** — the asynchronous execution model that
supersedes the synchronous request lifetime in the diagram above: the browser starts a
session-owned job and polls, while provider requests stay synchronous inside a bounded
executor. Three sheets (admission/polling, job lifecycle and guarantees,
provider-independent execution), 24 topics, no relationship arrows — it is prose-led.
Key claims: admission uses the same registry → session lock order while the work itself
runs outside those locks; stable request IDs and active-search checks prevent duplicate
provider calls; **logical completion and physical worker termination are separate.**

**`message-classification-plan.drawio`** — how one message is routed: accept and capture
the context revision → determine intent by deterministic shortcut or local classifier →
validate against catalog guards and strict JSON → clarify or dispatch to exactly one of
`remedii`, `planta`, `top_plante`, `diverse`, `email_raport`, each with its own outcome
branch. Three sheets, 112 topics. Its note records that this workbook **replaced the
former implementation plan with the implemented flow** — the filename still says "plan".

**`chatbot-external-connections.drawio`** — every inbound and outbound connection:
browser SPA, reverse proxy and optional tunnel, the host's llama.cpp servers in their AI roles, the
selected report provider, PostgreSQL, in-process session state, local PDF creation,
Gmail delivery, the local corpus and SQL seeds, the separate index-build command, and
build-time model acquisition into `model_cache`. Three sheets, 118 topics. Its note is
load-bearing: it shows **supported connections, not simultaneous calls to every AI
provider.**

`architecture/README.md` lists them for readers and must be updated when a diagram is
added or its scope changes. Note that it still describes `message-classification-plan`
by its planning-era name; prefer the workbook's own note when the two disagree.

## The verification convention — keep it

The central topic's notes in `hybrid-index-generation.drawio` read, in part:

> Reviewed against the complete `src/scripts/build_hybrid_index.py` … on 2026-12-13 …
> Code snapshot SHA-256: `build_hybrid_index.py` 2c4df457…

A diagram here is a claim about code that was checked against that code at a stated date.
`hybrid-index-generation` is the strongest form — its source files are pinned by hash in
the note. The others state a review date and carry their evidence (files and hashes) on
their Attachments page, because they span many files. Match whichever form the workbook you
are editing already uses; do not downgrade the index workbook to a bare date.

When you update a diagram:

1. Read the source files end to end — not a summary of them.
2. Update the note: the file list, the review date, and the fresh snapshot hash where one
   is pinned. Refresh the Attachments page where that is the evidence form.
3. If you did not re-verify every stage, say which ones you did, in the note and to the
   user. Never carry an old hash or an old date forward on changed code.

A stale diagram that looks authoritative is worse than no diagram. If the code has moved
and you are not re-verifying, say so rather than leaving the old date in place.

Several workbooks also carry a scope disclaimer in their central note — retrieval scores
are not medical confidence, configuration shown is code defaults rather than the live
deployment, the connection map shows supported paths rather than simultaneous calls.
Preserve these. They are the sentences that stop a diagram being read as a stronger claim
than it is.

## Content standards

- Model the flow as it **is**, including the unhappy paths this system cares about:
  `503` during sync, atomic publication, queue admission and `429`, `403 MODEL_FORBIDDEN`,
  classification failure degrading to the existing flow, partial reports.
- Mark the local/external boundary explicitly. It is the project's central privacy claim:
  only the consultation profile plus approved fragments leave the machine.
- One stage box per real execution stage, in order, numbered. Decisions get a `decision`
  style and labelled edges.
- Keep titles short (two lines); put the explanation in the box's text on the detail page or
  in a note card under the flow, never only in a tooltip.
- An overview sheet should be readable without the detail sheet; the detail sheet links
  back rather than repeating.
- Follow the established three-sheet shape for a new flow diagram — overview,
  implementation details, contracts and boundary cases — with the evidence on an
  Attachments page. A short flow may be one page (the `l0` to `l3` diagrams). A new workbook that invents its own structure makes the set harder to read.
- Workbook text is English, including for flows whose runtime prompts and UI copy are
  Romanian or English. Keep API identifiers and intent names (`remedii`, `top_plante`, …) exactly as
  the code spells them.
