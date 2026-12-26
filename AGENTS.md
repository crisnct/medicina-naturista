# AGENTS.md

Repository contract for Claude Code with workspace access.
Read `.claude/README.md` for tools, shell syntax and skill entry points.

## Shared workflows

- Engineering: `.claude/skills/medicina-engineering/SKILL.md`; read only the relevant role guides.
- Testing: `.claude/agents/app-tester.md` is a shared role; delegation is optional and must be authorized.
- OpenWolf: `.claude/rules/openwolf.md` and `.claude/skills/openwolf/SKILL.md`. Hooks are automatic only where installed; use `rg` if its CLI is unavailable. Do not fabricate bookkeeping. Durable agent knowledge lives in the git-ignored `.wolf/agent-memory/` (index `MEMORY.md`), never in tracked files; `cerebrum.md` and `buglog.json` are not sources for it.
- Handoff, design review, reframing and security audit: `.claude/commands/`; skill adapters live in `.agents/skills/`. Read a workflow only when it applies.
- Enforce the no-commit policy and run Ruff even without hooks.
- Preserve current user restrictions: modify or run existing tests; do not add test files or test cases. Memory writes require authorization under the current session rules.

## What this is

A bilingual (Romanian default, English) naturopathy assistant. A private local corpus of Markdown
documents (separate `documents/ro` and `documents/en` sources) is
turned into a **hybrid retrieval index** in PostgreSQL (pgvector + ParadeDB `pg_search` BM25). A FastAPI backend
serves a React SPA: the user describes a health problem, the app classifies the message, searches
the corpus, shows the retrieved fragments for review, and only then sends the selected evidence to
a chosen LLM to draft a structured report, rendered as a PDF and optionally emailed via Gmail.

**Privacy is a design constraint, not a feature.** Documents, fragmentation, indexing, retrieval,
message classification and condition identification all run locally. Only the consultation profile,
the fragments the user approved and the dossiers of the report's conditions (a derived
synthesis of the corpus, decided by the user on 2026-12-01) ever leave the machine, and only to the
model picked for that one report. Besides, the report's study check (plans 2026-12-09, 2026-12-10,
2026-12-22) sends Europe PMC, ClinicalTrials.gov and PubMed (NCBI, with the API key) only the English
and Latin names of the recommended products and of the report's conditions (NCBI also the public
PubMed IDs of trials' result articles): never the message, the profile, a fragment or the
recommendation. EMA (ema.europa.eu, the same check) is asked only for its two public lists and for
the page and monograph of a recommended plant: no condition. The links and the dreams, when the
admin ticks their study search (plan 2026-12-26), send Europe PMC, ClinicalTrials.gov and PubMed the
same catalog names for each plant and condition a hypothesis names, never its text. The substances level of the learning (plan 2026-12-15) sends its cloud model only catalog
names (a product's Latin and English names and a few synonyms) and the names of the substances that
model gave: nothing of the corpus, and only when the administrator starts it. The microbes level (plan 2026-12-18)
sends the same model only the English names of those substances and, in its second pass (plan
2026-12-18-formula-antimicrobiana), the catalog names of the bacteria, fungi and viruses; its
evidence phase (plans 2026-12-19 and 2026-12-23-mai-multe-surse-in-dovada-perechilor) sends PubMed,
Europe PMC and ClinicalTrials.gov only those substance names with the names and aliases of the catalog
microorganisms, and so does the administrator's click on "Toate articolele" (`GET /api/evidence/articles`). Its pass per condition (plan
2026-12-19-formule-antiinflamatoare-si-anticancerigena) sends the model, and then PubMed, only the
English catalog names of the target conditions (cancers and inflammatory conditions). Its PubChem phase (plan
2026-12-19-l9-din-pubchem) sends PubChem only the English names of the substances and PubChem's own identifiers.

License: Business Source License 1.1 (non-production use free; production needs a commercial
agreement). Do not relicense files or add code under incompatible terms.

## Layout

```
src/backend/
  config.py            Settings (frozen dataclass) + heavy __post_init__ validation
  core/                Framework-free domain: sessions, conversation, report orchestration,
                       contracts (Protocols/TypedDicts), owner auth, rate limits, errors,
                       language scope (language.py), text catalog access (texts.py)
  ai/                  Fragmentation, condition & herb catalogs, hybrid search, retrieval,
                       embedding model, LLM clients, provider configs,
                       prompts/*.md (RO) and prompts/*_en.md (EN)
  web/                 FastAPI boundary (main.py), DI container, body limit, static serving
  reporting/           PDF (ReportLab) and chat message rendering
  integrations/        Gmail OAuth2 delivery
  persistence/         Postgres repositories (report metrics)
  migrations/          Versioned, append-only SQL (schema + condition/herb catalogs, bilingual columns)
  resources/           texts.ro.toml / texts.en.toml — the only editable user-facing copy
src/frontend/          React 19 + TypeScript + Vite + TanStack Query (Vitest)
src/scripts/           Operator CLIs: index build, migrations, audits, PDF→Markdown, texts, locks
src/tests/             unit/ (no I/O), integration/ (ephemeral pgvector), eval/, support/, benchmarks/
architecture/          draw.io diagrams (the canonical architecture docs)
```

`README.md` is the long-form spec, in Romanian, and it is kept current — read the relevant
section before changing behaviour it describes, and update it when behaviour changes.

## Running commands

Windows host, PowerShell or Bash depending on the active session, local venv at `.venv`.
`PYTHONPATH=src` is required for anything importing `backend` or `scripts`. The examples
below use Bash; in PowerShell set `$env:PYTHONPATH = 'src'` before running the command.
Docker Compose is the normal application runtime; inspect the current settings and
running services before rebuilding or restarting the app.

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m unittest discover -s src/tests/unit -t src -v
```

Full CI equivalent (see `.github/workflows/ci.yml` for the authoritative list):

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m ruff check src && .venv/Scripts/python.exe -m ruff format --check src && .venv/Scripts/python.exe -m mypy
```

- **Unit tests** need no Docker, Postgres, `.env`, corpus or AI. Keep it that way.
- **Integration tests** start an ephemeral `paradedb/paradedb:0.26.6-pg16` container (pgvector + pg_search) via testcontainers.
  `TEST_POSTGRES_URL` may point at a **disposable** database only — fixtures rewrite its schema.
- Some function-style tests are pytest-only; `unittest discover` does not collect them. CI names
  them one by one per job (unit: `test_report_validation`, `test_report_integrity`,
  `test_message_classification`, `test_herb_ranking`, `test_message_routing`; integration:
  `test_index_integrity`, `test_herb_conditions`). Mirror that in `ci.yml` when adding any.
- Corpus/catalog tests over personal data require `RUN_LOCAL_CORPUS_TESTS=1` and never run in CI.
- Frontend: `npm --prefix src/frontend run test | typecheck | build`.

## Conventions that matter here

**Comments and docstrings.** The codebase explains *why*, above the definition, in English, as a
`#` comment — module docstrings are one or two lines stating the module's contract and its
invariants. Match that: terse, intent-bearing, no restating of the signature.

**User-facing strings follow the selected language (`ro` or `en`).** Browser errors, chat text,
PDF labels and email use the operation language; historical results retain their language.
The language is carried by a `ContextVar` scope (`core/language.py::language_scope`), never a
process-wide global or a mutated AI client. Copy lives only in `resources/texts.ro.toml` and
`texts.en.toml` and is read with `tr("section.key", **params)`; both files must keep identical
keys and named parameters (validate with `scripts.manage_texts`, regenerate the Python/TypeScript
key metadata with `--generate`). There is no EN→RO fallback, and an EN search never returns RO
fragments. Code identifiers, comments and logs are English.

**Typing.** `from __future__ import annotations` everywhere. `src/backend/core/contracts.py` holds
the Protocols/TypedDicts that keep `core` independent of FastAPI, psycopg and the frontend.
Depend on those ports, not on concrete classes. Mypy's `files` list in `pyproject.toml` is a
gradually-expanding allowlist; modules in the `disallow_untyped_defs` override must stay fully
annotated.

**Dependency injection.** `backend/web/dependencies.py::Dependencies` is the container; building it
performs no I/O. `core` never imports `web`.

**Settings.** One frozen `Settings` dataclass; `from_env` is the only place environment variables
are read, and `__post_init__` rejects invalid combinations loudly at startup (URLs without
credentials, budget hierarchies, `deployment_profile=public` requiring HTTPS + Secure cookies +
no content logging). Add new config there, with validation, and add the variable to
`docker-compose.yaml`'s `app.environment` — putting it in `.env` alone does **not** reach the
container.

**Errors.** Raise `ApplicationError(code, tr("errors.<key>"), status)` from `core`; the HTTP boundary
translates it. Codes are part of the API contract (`INDEX_MAINTENANCE`, `INDEX_RESYNC_REQUIRED`,
`MODEL_FORBIDDEN`, `MODEL_NOT_CONFIGURED`, `GENERATION_QUEUE_FULL`, …).

**Line length 100.** Ruff rules `E4, E7, E9, F, I`; ruff format is checked, not applied, in CI.
`src/scripts/dictionaires` (third-party Hunspell) and `src/scripts/icd10_work` are excluded.

## Invariants you must not break

1. **Single Uvicorn worker.** Sessions, capacity limits and the report queue live in process
   memory. `max_concurrent_generations` is validated to be exactly `1`.
2. **Lock ordering in `core/sessions.py`:** acquire registry → session, never the reverse, and
   never perform external I/O while holding either.
3. **`TEXT_REPR_VERSION`** (`ai/index_constants.py`) is a shared constant, not an env var.
   Changing it makes the next index build reprocess every document and makes the running backend
   reject the old index until resynced.
4. **Index publication is several transactions, fenced by a marker** (plan 2026-11-30, the index level).
   The first write puts `sync_metadata.index_publication`; the last transaction publishes the new
   generation and deletes it. While it exists `read_metadata` answers
   `INDEX_PUBLICATION_INCOMPLETE` (nobody reads a half-written index) and no level but the index starts;
   the next index run continues from the documents already written. A build that fails before
   its first write leaves the previous generation and embedding dimension intact. Search may
   answer `503` while a sync runs. Keep every write of a document in its own transaction and the
   marker check in `read_metadata`.
5. **Migrations are append-only.** Add `NNN_description.sql`; never edit an applied file. The web
   app does not migrate at startup — `scripts/migrate_database.py` and the index build do.
6. **Report model catalog is one source of truth:** `core/report_models.py`. The `ReportModel`
   literal, provider routing and `owner_only` flags live there; `REPORT_GENERATION_MODELS` only
   selects and orders which of them are enabled. Authorization is enforced server-side before
   job admission (403 `MODEL_FORBIDDEN`), independently of what the UI shows.
7. **No patient data in configuration, logs or metrics.** `report_generation_metrics` stores
   aggregates only and `report_evidence_log` only content hashes and score signals.
   `LOG_FRAGMENT_TEXT` / `LOG_AI_RESPONSE_TEXT` must be off for public profiles, and the public
   deployment runs with `DEPLOYMENT_PROFILE=public`. No report text is stored in the database.
8. **Long operations run under `OperationBudget`** (`core/operation_context.py`), which bounds
   synchronous I/O and discards late results. It cannot kill threads — capacity stays owned by
   `SessionStore` until the worker actually exits.
9. **The personal corpus is never committed** and never reaches CI. Tests use the synthetic corpus
   in `src/tests/eval/synthetic_corpus`.

10. **Every `/api/` route is closed by default** (plan 2026-12-13): the middleware in `web/main.py`
   asks for the administrator or a valid access code (`core/access_codes.py`, table `access_users`,
   checked in the database on every request, never cached) before any session exists. Open a route
   only by adding it to `PUBLIC_API_PATHS`, and only when it tells nothing about the corpus. A route
   that answers with anything from the sources also goes through `_consented`.
11. **Only the administrator sees the whole corpus.** `core/source_scope.py` is the single definition
   of the safe folders; the scope is a `ContextVar`, `safe` for everyone else and `full` by default,
   so scripts and level builds are unaffected. New SQL that lists fragments, sources, pairs or items
   for the chat must use `visible_sql` / `visible_pair_sql` / `_visible_item_sql`, and every fragment
   text sent to the browser must pass through `core/excerpts.py` (300 characters, heading included,
   the session's kept excerpt). In the `full` scope they must change nothing. Warnings keep their
   line without the text and name of an unsafe source (decision D11). A session keeps the scope it
   was created with; another role ends it.
12. **The legal texts and the consent go together.** The consent screen's texts
   (`texts.*.toml`, `consent_*`) and the legal pages (`frontend/lib/legalContent.ts`, Romanian and
   English) must say what the code does: visitors' messages stay on local models, the access log
   has no client address (`web/access_logs.py`), and each consent is proven in `consent_records`
   without identifying data. A change of substance bumps `CONSENT_VERSION` in
   `core/consent.py`, `frontend/lib/consent.ts` and `frontend/setupTests.ts`. User-facing copy
   says what the sources mention, never what the application recommends, and the assistant is
   never presented as a doctor.

## Administration page

The administrator's tools are on one page: the hash route `#/admin`, opened in its own tab from the
chat's "Administration" section (plan 2026-12-16; `frontend/components/AdminPage.tsx`,
`AdminSection.tsx`, styles in `frontend/admin.css`). The learning pool with the host's resources is
the band on top (`LearningPool.tsx`); the levels (`LearningLevels.tsx`), new sources, studies caches,
users' access and local models are tabs under it. The pool lives in the host agent
(`KnowledgeJobs` in `scripts/llm_host_agent.py`): levels join it and run only while it is on. A pool
that is off must never count as learning: its levels are in `pool`, never in `queue`, which closes
the chat. It starts no chat session and shows no consent screen, so every admin route must
keep answering with the admin's cookie alone: never make one read a session or go through
`_consented`. The tab holds the browser lock `naturist-admin-page` (`frontend/lib/adminPage.ts`); the
chat's page plays the end-of-level chime and turns its section red only while that lock is free. The
page has no language selector: it follows the chat's through the `storage` event. "Vizualizare graf"
on the facts', the links' and the dreams' rows (plans 2026-12-22, `GraphExportDialog.tsx`) shows the
published graph of that level in a new tab, as an SVG kept in memory: the backend only reads it
(`ai/knowledge_graph_export.py` for the facts, safety relations left out; `ai/knowledge_links_graph.py`
for the pairs product -> condition and their chains, with the statements in a node's graph only;
`ai/knowledge_dreams_graph.py` for the dreams, with their details in a node's and a dream's graph
only), the page arranges it (a matrix per kind of node, around the graph's node; one dream as its
chain, `frontend/lib/dreamSvg.ts`) and draws it itself (`frontend/lib/graph*.ts`, a web worker). It
changes nothing and asks no model. README section "Administration page".

## Dependencies

`pyproject.toml` is the single declaration source. Locks are pip-tools output with hashes, one
pair per environment (Windows/py311 and Linux/py311), fingerprinted in `requirements-locks.json`.
CI fails if declarations changed without regeneration. After editing dependencies:

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m scripts.manage_dependencies --generate
```

Regenerate each pair on its own OS. `requirements-web.txt` and `requirements-lock.txt` are
aliases for the Windows lock.

## AI/LLM specifics

- Four report providers behind one `AIProtocol`: Ollama (local), DeepSeek, xAI
  and Hugging Face routing. Report generation is owner-only for every model.
  Transport differences — JSON-mode field, `store`,
  reasoning effort, context budget — live in `ai/providers.py`, not in call sites.
- Message classification and unknown-condition identification use **only** the host Ollama model
  (`MEDICAL_CONDITION_AI_LOCAL_MODEL`, temperature 0, strict JSON schema), with no fallback to a
  cloud provider. A failure degrades gracefully to the existing flow; it never escalates.
- The index, the rankings and the safety lists (plan 2026-11-30): `scripts.build_knowledge` with their numbers runs the index sync
  (`scripts/knowledge_index_build.py`, wrapping `build_hybrid_index.build`), the positive rankings
  and condition scores (`knowledge_rankings_build.py`) and the safety lists (`knowledge_safety_build.py`,
  `--caution` for the warnings); `scripts/build_hybrid_index.py` is only the index's own CLI. Their
  hashes (`ai/knowledge_index_levels.py`) are what the learning card compares. The rankings'
  semantic fingerprint (`semantic_config`) holds `RULES_VERSION`, not the source of
  `ai/herb_association_classification.py`, `herb_association_rules.py`, `herb_positive_repository.py`
  and `herb_association_scope.py` (plan 2026-12-15, C1): a change to them that alters the results bumps
  `RULES_VERSION`, which makes every published ranking stale; comments and renames need no bump. The rankings
  (plan 2026-12-11, migrations `084`, `085`) is built for Romanian only (`RANKING_LANGUAGE`):
  readers go through `ai/herb_run_cache.py`, and English sees the fragments aligned in
  `herb_positive_alignment` (`ai/herb_alignment.py`). Its cache `herb_positive_answers` holds the
  model's raw answer, keyed only by what the model sees; the verification and the rules run over it
  on every build, so never store a judged label there. The evaluation set and its scripts are in
  `aiWork/l1-referinta/` (git-ignored): measure a change of the level there before a full run. The
  chat is closed (`503 LEARNING_IN_PROGRESS`, `GET /api/learning-notice`) while any level runs, and a
  failed run keeps its error (`knowledge_runs.error`, migration `064`) for the admin's error window.
- Product safety lists (the safety lists level, plan 2026-12-11, migration `078`): the model is told only `safety_identity` (id, latin, ro, en, category, family; never a synonym), which also keys the cache. A published list is valid per product (`herb_product_safety_results.identity_hash`, `valid_products`), not per catalog: readers pass the valid ids to `herb_safety.MESSAGES_SQL`, and an outdated product shows only its source messages. There is no model deduplication (it removed different risks): exact merge, then the deterministic filters (`filter_result`, bump `FILTER_VERSION`). `KNOWLEDGE_SAFETY_MODEL` is `vllm-qwen3.5:4b` by default (the user chose it on 2026-12-11 although it missed the plan's recall gate): a vLLM model goes through `build_knowledge.KnowledgeModel`, `THINKING_TOKENS` is part of its semantics and its cache digest is the hashed catalog name (`vllm_digest`); an `ollama-` model stays serial. Every model translation in the app goes through `ai/product_name_translation.py`: catalog product names are written in the target language before the model sees the text.
- Safety messages from a documentary source (plan 2026-12-09, migrations `065`, `066`): `herb_safety_source_messages` (RO + EN text, `source` = the file name) belongs to no safety lists generation, so a new run keeps it and `assert_integrity` never sees it. Every reader goes through `herb_safety.MESSAGES_SQL` (the active generation's messages `UNION ALL` the table's view by language), so the source messages show only while the language's generation is `ready` and current; each message carries `origin` `model` or `source`, and the report, the dossiers and the links' conflicts label the source ones as such, never as model knowledge. A migration that adds source messages must find each target product exactly once or write nothing.
- Levels are named, never numbered (plan 2026-12-20): the index, the rankings, the safety lists, the substances,
  the microbes, the facts, the dossiers, the themes, the links (hypotheses of the discovery), the dreams (free
  hypotheses), and the formula's job (the search formula's evaluation). The name is the level's identity in the code, the
  database, the API and `build_knowledge --level`; the number the interface shows is its place in
  `core.learning.LEVEL_ORDER` (repeated in `scripts/llm_host_agent.py`), computed by `level_number` and never stored.
  `.claude/rules/learning-levels.md` has the exceptions and how to add a level. The levels run in that order; a start asks for the
  levels a level reads (`DEPENDENCIES`), not for its neighbour. A run names the runs it
  was built on by the counters `facts_run_id`, `dossiers_run_id`, `themes_run_id`, `links_run_id` and
  `substances_run_id`. The product tops' variables are N1, N2, N3.
- Multilevel knowledge (migration `047`): `KNOWLEDGE_FACTS_MODEL`, `KNOWLEDGE_DOSSIERS_MODEL`, `KNOWLEDGE_THEMES_MODEL`,
  `KNOWLEDGE_LINKS_MODEL` and `KNOWLEDGE_DREAMS_MODEL`
  must name a local Ollama or vLLM model of the report catalog (validated in `config.py`); the corpus
  never goes to an external provider. The levels are Romanian-only unless
  `KNOWLEDGE_ENGLISH_ENABLED` is on: take the languages from `config.knowledge_languages`, never
  from `LANGUAGES`, in the build, the learning control, the chat view and the questions signal. Provenance is `chunks.text_sha256`, never `chunk_id`. The facts
  are built by `scripts/build_knowledge.py` on the host (logic in `ai/knowledge_facts.py`,
  SQL in `ai/knowledge_repository.py`): a claim is kept only when its quote is located in the
  fragment, and the stored quote is the fragment's text, never the model's. Bump
  `knowledge_facts.OUTPUT_VERSION` when the meaning of the stored output changes: every unpublished
  run with the old prompt hash is then abandoned and the cache is not reused. The same build then
  consolidates the claims into `fact` items (`ai/knowledge_consolidation.py`, migration `048`) and the
  facts into `kg_edges` (`ai/knowledge_edges.py`, migration `088`); bump `CONSOLIDATION_VERSION` when facts or edges change meaning (the next run
  rebuilds from the cache). The graph cleanup there (relation signatures, denied uses, empty terms,
  properties outside the reviewed vocabulary) keeps a fact without its edge and records why in
  `edge_rejected`. Unlinked nodes are typed by their role (`term:`, `property:`, `constituent:`,
  `population:`, `drug:`) or by what they are in the body (`symptom:`, `process:`, `organ:`,
  `microbe:`; `ai/knowledge_node_kinds.py`: the catalog, the reviewed `resources/knowledge_node_kinds.ro.txt`,
  safe rules, then the local model once per name; the microbe catalog of tables `microorganisms` and
  `microorganism_aliases`, migrations 096-099, comes after the reviewed list in `type_names` and gives its
  names to `merge_reviewed_terms` as sealed synonyms, `ai/knowledge_microbes.py`; its hash is part of
  `consolidation_version`, so a new alias outdates the facts); test with `is_unlinked`, never the `term:` prefix.
  An edge's relation (`edge_relation`: also `stimulates`, `inhibits`, `acts_on`, `acts_against`,
  `symptom_of`, `affects`, `form_of`) is not the fact's. The warnings, the interactions and the causes
  (but a microbe's of a condition) are never edges (the user's decision, plan 2026-12-14): read them
  with `KnowledgeRepository.safety_facts`, validate them like edges, and keep them, like `form_of`, out
  of the degrees and paths (`knowledge_lbd.build_graph(edges, safety, forms)`). `form_of` has no fact
  and is never evidence; `acts_on` and `form_of` never make a mechanism alone (`SUPPORTING`). The facts
  never ask their model for contraindications, cautions or interactions (`UNASKED_RELATIONS`, the
  user's decision of 2026-12-14): the rankings and the safety lists hold them. An earlier prompt whose answers still hold
  goes into `REUSED_PROMPTS` instead of starting a new extraction. `treats` is merged into
  `helps`, a product's `causes` is `side_effect` (its lack `deficiency_causes`; a nutrient's only with an excess or harm worded), a `causes` claim whose statement says the
  opposite is turned around first (`ai/knowledge_cause_direction.py`), and `weight` counts
  only the supporting books (`against_weight` the others). A change of
  `resources/knowledge_property_vocabulary.ro.txt` (`scripts.knowledge_property_vocabulary` lists the
  candidates) or of the reviewed synonyms `resources/knowledge_term_synonyms.ro.txt` (applied by
  `merge_reviewed_terms` before the merge by root and vector; the user reviews its lines), of the node
  kinds' list or of the consolidation's prompts outdates the published facts by itself
  (`consolidation_version`: `CONSOLIDATION_VERSION` plus a hash of those lists and prompts); a change
  of the rules (code) needs a new `CONSOLIDATION_VERSION`. Every processed fragment is recorded in `knowledge_run_fragments`, which
  the learning control compares with `chunks` for the new and removed fragments; a facts run that
  would withdraw the sources of over a fifth of its fragments starts only with the admin's
  `confirm_removal`. The dossiers (`scripts/knowledge_dossiers_build.py`, logic in
  `ai/knowledge_dossiers.py`) builds the dossiers of every condition and every catalog product from
  the inputs the chat already uses (`ai/knowledge_dossier_inputs.py`: the counts of the conditions
  search with only signal A, as one aggregate over `chunks` (user's choice, review X10; the same as
  `rank()` on 40 conditions), `herb_conditions_for`, the condition top);
  reuse them, never add a retrieval of its own. A condition's dossier is computed from
  the data (`ai/knowledge_dossier_condition.py`); the model writes only its introduction (three
  slots, definition, causes and effects, of 0-3 sentences each, from the facts of each). A product's dossier uses no model (`ai/knowledge_dossier_product.py`). The facts that name no catalog entity form the free dossiers (`ai/knowledge_dossier_free.py`): grouped by their embeddings with HDBSCAN (scikit-learn, imported lazily, dev lock only, never the web image), listed from the data, titled and summarized by the model; the grouping constants are part of the level's prompt hash. A dossier's body is JSON (`ai/knowledge_dossier_body.py`); the chat and the embedding read its `render_text()`. A summary sentence is kept only with a valid fact
  citation or a located quote (in the dossiers also no talk about facts or sources, no sentence saying only
  what is missing, at least `MIN_COVERAGE` of its words from its cited facts and no near duplicate; a
  short or cut answer is asked once more). A dossier stores no warning (review N5, N6): the chat
  attaches the rankings' prohibitions and the safety lists' messages when it is read
  (`ai/knowledge_dossier_warnings.py`), so no model is given them. The model's answers are cached by
  `asking_sha256`, the run by `prompt_sha256` (review C2). Bump `knowledge_dossiers.OUTPUT_VERSION`
  when the dossier output changes meaning. The themes (`scripts/knowledge_themes_build.py`;
  logic in `ai/knowledge_themes.py`, `ai/knowledge_theme_patterns.py`, `ai/knowledge_theme_names.py`) group
  only the published condition dossiers that have sources into themes (products and free dossiers did not group; a
  theme lists its conditions' most recommended products), with the free dossiers' HDBSCAN on each
  condition's name embedded again on `vllm-embed` (synonyms, products and the stored dossier vectors
  grouped worse in the pilot of plan 2026-12-12); a group over a tenth of the conditions is a
  catch-all and is grouped again on its own members, and a grouping that misses its gates stops the
  run (`KNOWLEDGE_THEME_GATES_FAILED`). The model writes only a theme's title, from its members'
  names: never ask it for medical sentences there (they passed the citation checks and were false),
  and keep medical titles out of the prompt's examples (it copied them). A refused or repeated title
  is asked once more, then replaced by the members' names; the patterns and gaps are counted and worded from text templates, with no model. A theme's body is a
  `dossier/1` JSON of kind `theme`, its vector the centroid of its members' grouping vectors, its
  ancestors its dossiers and their facts. The themes also mine the rules (`ai/knowledge_rules.py`,
  migration `055`, plan 5.2): `helps|unsafe(X, C) <= property|contains(X, B)` over the graph of the
  facts the dossiers were built on (`counters.facts_run_id`, never the newest facts), counted with
  sparse matrices in products, distinct documents and lift, without a model (the code writes the
  text), only for bodies that are properties or constituents (`is_body`), ranked by the lower bound
  of their confidence; a rule's parents are the facts of its instances, and its hidden-pairs recall@200
  ("one book left out") goes into the run's counters. The grouping, pattern and rule constants are
  part of the level's prompt hash; bump `knowledge_theme_names.OUTPUT_VERSION` when the output changes
  meaning. The links (`scripts/knowledge_links_build.py`, plan 6, E11c) read the graph of the facts
  the themes were built on. Their deterministic validation (`ai/knowledge_link_validation.py`,
  plan 6.5, no model, the last word) calls an edge anchored when its passages (one fragment's read
  together) name its object and the passage or its section path its subject; on the strict relations
  (`causes`, `symptom_of`, `affects`, `interacts`, the safety relations) an unanchored edge is rejected, on the others it is
  kept, labelled, and never closes a path. Every relation rejects a denied or absent object, a
  reversed `causes`, an `interacts` worded as a synergy and a `contains` read backwards (a nutrient
  that "contains" a food, a product that "contains" a preparation); the phrases are part of the level's hash. The dreams must pass the same
  arguments to `check_edges`: it looks the KGE scores up by the same validated graph.
  The literature-based discovery (`ai/knowledge_lbd.py`: the closed
  A-B-C patterns P, K, S, N, M, W over the validated graph, the themes' rules' predictions, the
  novelty filter against facts and the index's co-mentions, sparse products; `ai/knowledge_lbd_holdout.py`:
  the hidden-books evaluation, whose figures go into the run's counters) ranks by the learned
  link prediction (KGE, `ai/knowledge_kge.py`; `RANKING_MEASURES["all"]`, the user's decision of
  2026-12-07, Adamic-Adar before it; the learned ranker of E11b,
  `ai/knowledge_lbd_ranker.py`, is only measured by `scripts/evaluate_lbd.py`), the robust
  candidates first (a path survives leaving out any book). The code builds the candidate's chains
  (plan 2026-12-12, `ai/knowledge_link_chains.py`): whole paths from the product to the condition, every edge
  anchored; never let the model assemble a mechanism from loose links (47% of the hypotheses did not join
  their ends). A general term (`GENERAL_PRODUCTS`, catalog products included) that only another product
  carries counts only with a second chain (`holds`); a harmful property (`HARMFUL_TERMS`) never links. `KNOWLEDGE_LINKS_MODEL` writes only the hypotheses and
  connections: it picks one to three numbered chains and words them, two samples per candidate and two
  more when they are not both valid and in agreement, at a fixed temperature and 512 thinking tokens
  (without thinking the rates hold but the statements read false: read a sample, do not trust the rates), kept only in the run's
  language and naming no catalog entity besides its chains'. Every pair with a valid sample is published;
  the chat labels how many samples agree (the user's decision D1: never filter by agreement) and lists by
  robustness, specific chain, agreement and methods (`knowledge_view._LINKS_ORDER`); the model is no
  longer asked for a plausibility (2026-12-16, C6: it never told true pairs from others). A pair with
  one chain gets one answer first and shows no agreement (X2). Chain-of-Verification at temperature 0,
  for the hypotheses only, is a signal, never decisive. The prompt is fixed and one file per language:
  the bandit and the automatic rewriting of its strategy section (D17) were removed on 2026-12-13, the
  section joined the prompt on 2026-12-16, the table of prompt variants stays only as history. The precautions (kind
  `precaution`, migration `056`), safety conflicts and research gaps are worded by the code from the
  interactions of W (not from its warnings) and the products' existing warnings (quoted verbatim, origin
  `warning`, unless they only say the product may cause the condition); a gap's terms are properties
  and constituents; the themes' `unsafe` rules give none. A run carries the published
  model items whose saved chains and statement pass a new sample's checks on the new graph (`rechecked`;
  their status from later index windows, check 6),
  explores untried candidates (the connections: every one left, round-robin across products, `NEW_CONNECTIONS` None, no limit; decided 2026-12-07) and keeps at most `MODEL_ITEMS_MAX` hypotheses plus every connection that still derives. At answer time the links'
  safety conflicts marked `report` about a recommended product in one of the
  report's conditions join the report's warnings (`knowledge_report.load_report_conflicts`).
  The dreams (`scripts/knowledge_dreams_build.py`, loop in `scripts/knowledge_dreams_flow.py`, logic in `ai/knowledge_dreams.py`, `ai/knowledge_dream_tribunal.py` and `ai/knowledge_dream_population.py`, plan
  2026-12-08, migrations `061`, `062`) are an endless loop, always last in the learning pool: it dreams free
  hypotheses with `KNOWLEDGE_DREAMS_MODEL` (vLLM qwen3.5-4b, thinking on, 1,024 tokens) from seeds drawn
  from the facts, dossiers, themes and links and the population, structures them, annotates them with the
  tribunal (`tribunal()`: cited facts, the links' anchoring, safety edges, rediscovered uses, votes of the
  dossiers, the themes and the links, KGE, LBD), merges
  near duplicates and ranks them by Elo. The tribunal only annotates (the user's decision D11: the
  strict validation rules come later from the user); the judge prompts exist but the loop never calls
  them. A Thompson bandit over strategy × temperature is rewarded by a new item the tribunal calls
  `plausible` whose pair is neither in the links nor already in the archive (`BANDIT_REWARD`, in the level's
  hash), every strategy kept above `EXPLORATION_FLOOR`. Since plan 2026-12-12 it starts only on
  coherent levels (the active links built on the active facts, dossiers and themes, `coherent_levels`); the archive (every
  hypothesis since the last reset) is what the dedup reads and each epoch carries and publishes, while
  the working population, the parents and the cut need `PLACEMENT_MATCHES` matches first; the
  structuring picks catalog names from a closed list; `juxtaposed` and `safety_flag` are labels only
  (a flagged item is listed lower in the chat, never removed); the slots are fed as one continuous
  flow (`Flow`), and the database connection is used only by the loop's thread. The loop yields to any other job of the host agent (stop file reason `yield`, requeued
  after them); a stop, pause or yield abandons the requests in flight (`_gather`, no retries) so it
  ends in seconds. A restarted host agent takes a running build over from its job file (`adopt`) and publishes an epoch every `EPOCH_HOURS`; the first epoch of a language waits for the
  admin's review (the review file the build writes in `aiWork/`, then `python -m scripts.knowledge_dreams_build
  --publish N`). Each hypothesis's questions are `question` items with the hypothesis's fragments as
  sources, for the search signal H; `safety_concern` items never enter a report (D6, until reviewed).
  Bump `knowledge_dreams.OUTPUT_VERSION` when the stored output changes meaning. The web app reads
  `knowledge_runs` for the admin's learning control (`/api/learning`, `ai/learning_control.py`,
  rules in `core/learning.py`) and, for every chat, only the active runs' items and sources
  (`ai/knowledge_view.py`, `/api/knowledge/…`; a request is recognized locally, never by the model;
  pages carry the run or index generation and answer `KNOWLEDGE_STALE` after a republication); the build always runs on the host, started, stopped and paused for
  local reports by the LLM host agent (`/knowledge…` through the orchestrator relay, outside its
  change lock, never waiting for the build), never in the web process. At answer time
  (`ai/knowledge_report.py`, plan 8.1) a message without a dictionary condition is first routed to
  the closest published condition dossier (cosine ≥ `ROUTE_MIN_COSINE`), the AI only for what
  remains; the report's condition dossiers go into the report prompt as a labelled, uncitable
  synthesis, for every report model, local or in the cloud, whole or split into parts that the
  batches take in turn
  (`report_batches.partition_with_knowledge`); the facts' conflicts of the report's conditions and
  products are appended to its warnings by the application. Nothing derived is ever evidence.
- Bioactive substances (the substances level, plan 2026-12-15, migration `095`): `scripts/knowledge_substances_build.py`
  (logic in `ai/herb_substances.py`, storage and readers in `ai/herb_substance_repository.py`, what the chat
  shows in `ai/herb_substance_view.py`) asks `KNOWLEDGE_SUBSTANCES_MODEL` (a DeepSeek model of the catalog; with the
  microbes, the only levels that may use a cloud model, because they are told only catalog names; the key is checked at the level's
  start, not at the app's) for up to 10 substances per product of the covered categories (`CATEGORIES`), with
  their content, 40 products per request, and then for each distinct substance's Romanian name and
  activities (a closed list of five, `core.herb_categories.TopProperty`), 50 per request. Everything is
  asked once (`SAMPLES = (1,)`, the user 2026-12-18; a run made earlier, asked twice, keeps answers of 2 and
  its data is read the same): every substance and every activity counts, whatever its number of answers, and
  the score is a sum of geometric means of the ranges (`central_amount`). The chat shows no "n of 2" label. The model gives each amount's
  basis and the plant's essential-oil yield; the code converts to percent of the catalog product
  (`product_range`). The cache `herb_substance_answers` holds the validated raw answer per product or
  substance and sample, keyed by what the model saw: never a merged or judged value. One control row in
  Romanian (`level_languages`), data without a language. The run's tables and its edges in `kg_edges`
  (`origin = 'model'`, under the substances run, no fact) are written in one transaction; no reader of a
  facts graph sees those edges. The links and the dreams (not the facts, dossiers or themes) join them at read
  (`knowledge_model_edges.read_model_edges`, plan 2026-12-18; both languages are rebuilt from the run's rows
  with the language's names, so the stored edges are not read, and a change of the rule reaches a published
  run; every activity of a substance makes a `property` edge): `LbdEdge.origin = "model"`, no fact, no
  passage, never validated, never in `known_pairs`, weight 1.0 (`MODEL_ANSWER_WEIGHT` per answer, at most 1.0),
  dropped where the sources already say the same. A model edge is never evidence: a `contains` edge may be the middle step of pattern K (the last
  step, the use for the condition, always comes from the sources), a `property` edge only feeds the KGE, and a
  links item with such a step carries the label `model_composition` (`modelComposition`, a fixed badge).
  `evaluate_lbd --model-edges` measures with and without them. A new substances run outdates the links and the dreams. The
  level's hash holds both prompts, `OUTPUT_VERSION` and the covered products' lines (the learning snapshot
  reads `catalog_hash`), so a catalog change outdates it and the next run asks only the changed products.
  In the chat the top by an activity ("top 20 plante antibacteriene") is recognized by
  `explicit_herb_top` only in the full source scope (the administrator) and sets `top_property`; never let
  the classifier model set it. It is one top over every covered product, never per category. The top of the
  active substances ("top 100 substante active", for everyone, plan 2026-12-21-top-substante-active-pe-categorii)
  first asks the product category ("Toate" is 1, then `HERB_CATEGORIES`): the question is pending as
  `MessageRouting.top_active_substances` with `top_clarification` "category", its reply is read only by
  `explicit_herb_top` (before the products' top branches, whose list is numbered differently), and
  `MessageClassifier` never tells the model that it is pending. A category limits the products counted and the
  number sent afterwards (`top_substance_category`); names, activities and grades stay those of the whole run. The
  "Composition" section of a product's dossier is attached when the dossier is read
  (`dossier_composition`, like the warnings), for everyone, with the activity labels only in the full
  scope: a dossier stores none of it, so the substances never outdate the dossiers. Every text that shows this data
  says it is a model's unverified knowledge, content and not efficacy, and a laboratory concentration is
  never worded as a dose. Dr. Duke's amounts (plan 2026-12-24-cantitati-din-surse-publice-pentru-substante,
  migration `117`) go over the model's after `fold_synonyms` (`ai/source_contents.merge_duke`, logic in
  `ai/duke_contents.py`, tables loaded by `scripts/load_duke.py` and read by `herb_substance_repository.read_duke`):
  `herb_substance_contents.origin` is `model` or `duke`, a substance only Dr. Duke gives enters only when the run
  already has it with activities, a product keeps its ten largest amounts, and the hash of the archive
  (`source_files`) is part of `catalog_hash`, so a new archive outdates the level while an empty one leaves the hash
  as it was. No archive loaded: the phase is skipped. The essential-oil products' plants are the reviewed list
  `essential_oil_sources`; a change of it is a migration plus a bump of `OUTPUT_VERSION`. Never put the archive in
  the repository.
- Microorganisms of the substances (the microbes level, plan 2026-12-18, migration `100`): `scripts/knowledge_microbes_build.py`
  (logic in `ai/substance_microbes.py`, storage in `ai/substance_microbe_repository.py`, the chat's panel and top
  in `ai/substance_microbe_view.py`, the request sending shared with the substances in `scripts/knowledge_cloud.py`)
  asks `KNOWLEDGE_MICROBES_MODEL` (a DeepSeek model, `deepseek-flash`) once for each published
  substance, 40 per request, with only the English names, which bacteria, fungi and viruses it acts against and
  a score 0-10 (0 instead of a list when it has no such activity). The raw answer is cached per substance in
  `herb_substance_answers` (kind `microbes`); a name becomes a link (`substance_microbe_effects`) only when it
  matches the `microorganisms` catalog exactly by name or alias after normalization, the others are counted
  (`names_unmatched`, with the most frequent in the counters). The run records the substances run it asked about
  (`substances_run_id`), so new substances outdate it; a change of the microorganism catalog changes its prompt hash.
  The microbes are read by nothing else (no graph edge). The chat shows them only to the administrator: a knowledge
  request for the microbes level opens `SubstanceMicrobePanel` (pages from `GET /api/substance-microbes`) and
  "Top 10 substante active impotriva <microorganism>" answers deterministically (`top_microbe`), the score-0
  entries left out. Both are labelled as a model's unverified knowledge, never evidence. "Detalii despre
  <microorganism>" (administrator only, `explicit_details` then `ConversationService._route_microbe_details`,
  data from `ai/microbe_details.py`) answers in one text message with the catalog sheet and aliases, the phages (of a
  bacterium, or the sheet and bacteria of a phage), the facts, the catalog conditions that name it, the links'
  counts and last every substance of the microbes level as the top lists them; a name that is no catalog microorganism goes on as
  before. There is a quick suggestion for it in the administrator's group of `Composer.tsx`.
  "Detalii despre <substanta>" (plan 2026-12-21-detalii-despre-substanta.md, same recognizer, tried after the
  microorganism; administrator only, `ConversationService._route_substance_details`, data from `ai/substance_details.py`)
  answers in one text message with what the substances, microbes, facts and links runs hold about one substance: its
  names, PubChem identifier, activities with grades, the facts' edges on its `constituent:` nodes, the links' counts, its
  pairs with microorganisms, cancers and inflammatory conditions (the formulas' readers, no thresholds, tested without
  effect in a line of their own) and last the products that hold it, as `list_substance_content_top` lists them. A name that is
  also a catalog product gets the product's card in a second message. It reads only: no migration, no level aged.
  `ai/node_details.py` holds the facts' and links' reads both details share.
- ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md, migration `115`): the
  "ChEMBL" tab of the administration page (`ai/chembl_download.py`, client `integrations/chembl.py`, routes
  `/api/admin/chembl…`, admin only) downloads the whole `drug_indication` table and the molecules' names on a
  thread of the web process, not in the learning pool, one at a time by a database advisory lock, and replaces
  the four `chembl_*` tables in one transaction; only ChEMBL's identifiers leave the machine. It asks no model,
  belongs to no level and ages none. "Detalii despre <substanta>" reads them (`ai/chembl_indications.py`,
  matched by name at read time): in a substance's sheet, and, for a product of `PRODUCT_CATEGORIES` that is no
  substance, in a message before its card (`ConversationService._route_product_indications`). Phase 4 counts
  as approved only with a DailyMed, ATC, EMA or FDA reference. Trade names and research codes are never
  names. It is not a source of the study check (the user's decision: it found 2 of 82 report pairs). The data
  is CC BY-SA 3.0: the block names it, and none of it goes into tracked files, not even as examples.
- Second pass of the microbes level and the antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md, migration `105`):
  after the substances, the same run asks `KNOWLEDGE_MICROBES_MODEL` for each catalog bacterium, fungus and virus (25 per
  request, `id=1 | Staphylococcus aureus (bacterium)`, prompt `ai/prompts/microbe_substances_system.md`) which natural
  substances act against it, with a score 0-10; the cache kind is `microbe_substances`, the names are matched
  exactly (`substance_key`) against the published substances and stored in `microbe_substance_subjects` and
  `microbe_substance_effects` (names copied, like migration 101). Both passes are read through one function,
  `read_links` in `ai/substance_microbe_repository.py` (the higher score for a pair both found), used by the panel,
  the top, the details and the formula (`held_links` keeps score > 0 and substances a product of the substances level holds). A size N
  asks N substances and N microorganisms; the card counts both as one unit. The third phase, `evidence` (plan
  2026-12-19-dovada-pubmed-pentru-l9.md, extended by 2026-12-23-mai-multe-surse-in-dovada-perechilor.md, migration
  `116`, `ai/pair_evidence.py`, `ai/pair_evidence_search.py`, `_check_pairs` in the build): every pair with a score from
  either pass is searched in PubMed (`NCBIClient.count`; 3 requests a second without `NCBI_API_KEY`) as
  `"<substance>"[Title/Abstract] AND ("<microorganism>"[Title/Abstract] OR its aliases)`, in Europe PMC
  (`EuropePMCClient.lookup`, `TITLE_ABS`, the whole index) and in ClinicalTrials.gov (`ClinicalTrialsClient.lookup`,
  only trials with evidence), each at its own limiter; the result count with the first 3 identifiers goes to
  `pair_source_evidence` (`condition_source_evidence` for conditions), one row per pair and source, outside any run
  (asked of a source again after 180 days or when its search changes). A source that does not answer is left out and
  named in the counters (`evidence_sources_unavailable`); when none answers the phase fails
  (`KNOWLEDGE_EVIDENCE_SOURCE_UNAVAILABLE`). A run that finished the phase has `pairs_checked` in its counters, and
  only then `read_links` drops the scored pairs no source found a result for (`any_supported`): a run from before the
  phase reads as before. A result naming both is a gate, never a confirmation (it may test an oil that merely holds the
  substance), and the chat's label says so (`microbe_top_notice_evidence`); entries show `articole științifice: N` (the three sources added up, after the score and before the laboratory
  mention) in every message that lists pairs (`_scored_line`: the five formulas, the tops, the substance's details; no
  link to a source's own page, the user 2026-12-23), and the number is the button that opens in a
  new tab the page of every article of the pair (`frontend/lib/pairArticles.ts`, asked live, stored nowhere, 200
  per source). The formulas order a substance's microorganisms by score times the sum of the sources' counts. The
  sources cost nothing and write no cost row. PubChem phase (plan 2026-12-19-l9-din-pubchem, migration `109`, run after
  the PubMed evidence): `scripts/knowledge_pubchem.py` (`read_pubchem`; client `integrations/pubchem.py`, pure logic
  `ai/pubchem_effects.py`, storage `ai/pubchem_repository.py`) stores PubChem's answers outside the runs
  (`pubchem_compounds`, `pubchem_weights`, `pubchem_reads`, `pubchem_assay_reads`, `pubchem_measurements`; asked again
  after 180 days or with a new catalog hash) and a run's pairs in `pubchem_effects` (state `effect` with a score from
  the median concentration, or `none`: tested without effect). `read_links` / `read_condition_links` merge them: a
  measured pair bypasses the PubMed gate and takes the concentration's score, a `none` pair gets score 0 (out of the
  formulas and tops), a model pair PubChem did not measure is `untested` (still gated); the marker is
  `measure_label`, shown beside the score. A run that finished the phase has `pubchem_checked` in its counters.
  Cancers use the reviewed `cancer_cell_lines`; inflammation stays the model's. The other forms of a structure count
  only for a pair the substance's own compound has no test for, and the label says so. "Cerceteaza formula antibacteriana /
  antifungica / antivirala" (administrator only, `explicit_microbe_formula`; it asks no percent, all the catalog's
  microorganisms of the kind count, 2026-12-18) and `ai/microbe_formula.py` answers without a model, listing by name the
  microorganisms without data. It counts substances, not products. Since 2026-12-26 (user) the formula is the
  substances nothing replaces: `plan_formula` takes only a substance with at least one exclusive microorganism (a pair
  with a score, no other substance of the whole database has one for it), ordered by the number of exclusive ones, then by
  how many it acts against in all, then by key; each lists all the microorganisms it acts against, and a microorganism
  only substances with no exclusive one reach stays uncovered (the summary says covered against with data). `MIN_MICROBES`
  is 1 and `MIN_SCORE` 0 (every pair with a score counts; they were 3 and 5 before). The old search for the shortest lists
  (`shortest_lists`, BACT x NOTA index) was removed. The answer shows per substance its count, the exclusive count ("doar
  aceasta substanta"), mean score and
  the 3 products that hold most of it (Latin name, percent), never the microorganisms' names; a number sent afterwards
  (`top_substance_choices` with `top_substance_formula`, `_route_formula_substance`) computes the formula again and
  lists, numbered, the microorganisms that substance acts against with their scores, then its top of products.
  Nothing is stored. "Cerceteaza formula antiinflamatoare / anticancerigena" (plan
  2026-12-19-formule-antiinflamatoare-si-anticancerigena.md, migration `107`) is the same computation over catalog
  conditions: the targets are the reviewed list `condition_formula_targets` (376 cancers, 524 inflammatory conditions
  that name no infection; never asked of a model, a change of it bumps the microbes' `OUTPUT_VERSION`), and the links come
  from the microbes' phase `condition_substances` (25 conditions per request, asked once and only per condition, prompt
  `ai/prompts/condition_substances_system.md`, cache kind `condition_substances`, tables
  `condition_substance_subjects` / `condition_substance_effects`, written by `write_conditions`), gated by the evidence
  phase in `pubmed_condition_evidence` (the condition's English name). `read_condition_links` returns them in the shape
  of the microorganisms' links; the answer adds that the scores are laboratory results and no treatment
  (`condition_formula_notice`). A microbes run from before the pass answers "not built".
- Cost of the cloud requests (the substances and the microbes, plan 2026-12-18, migration `104`): `CloudBuild.send` writes one
  row of `knowledge_cloud_costs` per paid request, before the answer is validated (so an invalid answer counts;
  a refused one, HTTP 4xx/5xx, does not; an answer without `usage` only raises `unpriced_requests`). The prices,
  the peak hours (Monday-Friday 01:00-04:00 and 06:00-10:00 UTC, off-peak is half, Chinese holidays ignored) and
  the cost function are constants in `ai/cloud_cost.py`: when DeepSeek changes its prices change them there, the
  stored rows keep their sums. A model without a price stops the level at its start. Euro uses the ECB reference
  rate read at each start of the substances or the microbes (the last saved rate if the ECB does not answer; rows left without
  euro are completed at the next start). The table has no foreign key to `knowledge_runs`; the rows of runs
  that existed before it are estimates (`estimated`, no cache detail). The admin's level column shows the
  total per level (`costEur`); the public learning notice never does.
- Targets of the bacteriophages (plan 2026-12-18, migration `103`, no level): `microorganism_targets`
  (phage, bacterium; both foreign keys check the kind) and the phage-only columns `habitats`, `note`,
  `lifecycle` (`temperate` or `unknown`, never "lytic") of `microorganisms` come from the reviewed file
  `aiPlans/bacteriofagi-bacterii-tinta.jsonl` (generated by `aiWork/fagi-tinta/build_sql.py`), not from a model,
  and nothing ages or rewrites them. No row was added to `microorganisms` for the bacteria that are not human
  pathogens (their pairs are left out), so `catalog_hash` and the facts are untouched. `ai/phage_repository.py`
  reads them: "Top N substante active impotriva <bacterie>" gets a second block of the phages that attack it
  (single-host first, temperate last, the same N, labelled a verified list of names, not evidence; bullets, not
  numbers, so a number still picks a substance), and a phage name in that request answers with its bacteria.
  Habitat and note stay in English. `supplements` and `other_products` of the file are not stored.
- Source ingestion (plan 2026-12-14): the "Surse & Documente" card of the administration page. The web app
  (`ai/ingestion_control.py`, rules in `core/ingestion.py`, routes `/api/admin/sources…`) only fills
  `var/ingest/<batch>/` and reads its state; `scripts/ingest_sources.py`, run on the host by the LLM
  host agent (`/ingest…`), is the only writer into `documents/ro`, and only of finished texts. One
  batch at a time; `batch.json` belongs to the app and `state.json` to the process, never write the
  other's. One scanned source and one with a text layer are read at the same time, each in a
  child process (`--read`), because PyMuPDF is not thread-safe (two scanned ones do not fit on the
  GPU); every process calls `run_at_full_speed`, or Windows halves its speed: a child reports through its pipe and never writes
  `state.json` or `speeds.json`. Sources added while the process runs are marked `uploading` in
  `batch.json` and enter `run` only once complete; the process reads `batch.json` again after it
  wrote `finished`, and the app queues before it looks at that flag: keep this order, or a source
  added at the last moment is lost. `shutdownAsked` (batch) and `shutdownDone` (state) make a
  request to shut the computer down good for one time only. The ingestion only records it: the host
  agent shuts Windows down after the process ended, because everything started from `.venv` runs at low
  integrity (the project folder carries that label) and Windows refuses its shutdown. For the same reason
  the process cannot write outside the project: the agent copies the merged PDFs into
  `INGEST_MERGED_PDF_DIR` (`save_merged_pdfs`), and nothing else may assume such a write. Ingestion and learning exclude each other under one lock in the agent, and the chat is
  closed meanwhile (`503 INGESTION_IN_PROGRESS`; `GET /api/learning-notice` carries `kind`, never a
  book's name). Names from the browser never become paths in the container, and the place is checked
  again on the host. The name of a source is never shortened and no path is refused for its length
  (the user's firm rule, 2026-12-14): the only limit is Windows' 255 characters per name. The process
  calls the functions of `merge_book_pdfs`, `extract_pdf_markdown`,
  `clean_documents.SingleFileCleaner` and `translate_en_to_ro`, whose `progress`/`checkpoint`
  callbacks may raise to stop them: keep them called between pages and segments. Cleaning one file
  needs the corpus's word counts (a book alone corrects almost nothing), and a lost number is an
  error, never a warning. `INGEST_MERGED_PDF_DIR` is read only on the host and has no default: never
  write the path in the code. The agent's `GET /corpus` hashes the sources on the host (seconds
  through Docker's mount); the index's "to reindex" message compares it with `documents`. Nothing here
  starts the index. README section "Adding sources from the interface".
- Study check (plans 2026-12-09, 2026-12-10, 2026-12-22, migrations `067`-`069`, `113` and `114`,
  `ai/study_validation.py`, stage `checking_studies` between `validating` and `rendering_pdf`):
  per product and condition, articles from Europe PMC (`integrations/europe_pmc.py`) and, when
  `NCBI_API_KEY` is set, from PubMed (`integrations/ncbi.py`, the key only in POST bodies), each at
  10 requests a second at most, and from ClinicalTrials.gov (`integrations/clinical_trials.py`,
  one request a second) only the trials with evidence: posted results, judged by their own prompt
  (`study_validation_trial_system.md`), or `RESULT`/`DERIVED` articles, read through PubMed. The
  fourth source is EMA (`integrations/ema.py`, one request a second, `EMA_ENABLED`): from its two
  JSON lists, the herbal monographs of the HMPC and the centrally authorised medicines with the same
  active substance. Both "well-established use" and "traditional use" validate (user's decision
  2026-12-22). A monograph is read only to the end of section 4.1, where the code marks each
  indication `[well-established use]` or `[traditional use]` (the PDF's two column headers misled the
  model), with its own prompt (`study_validation_ema_system.md`); an EMA document is keyed
  `EMA:<id>`. All are judged one by one by the local vLLM model `STUDY_VALIDATION_MODEL`, and the report shows only
  the relevant ones. One source's failure never stops the others; an article is keyed by its PMCID,
  else `PMID…`, a trial by its NCT ID. It never fails a report; the panel's cancel button skips
  only the check. Its cache key is the judging model, the condition ID and the product ID
  (migration `068`, user's decision 2026-12-10), plus the report language for the summaries: a known
  key asks neither source nor the model, so the model never sees the recommendation's wording. Nothing
  expires, the registry's searches and EMA's lists included (user's decision 2026-12-22): the admin
  empties a source's cache. A prompt change does not redo
  stored findings: delete their `study_pairs` rows. No condition name in its logs: a source searched
  by GET is hidden from the `httpx` log (`rate_limit.hide_address`). It is not clinical validation.
- Studies inside the hypotheses (plan 2026-12-26, `ai/hypothesis_studies.py`,
  `scripts/knowledge_studies.py`): the links and the dreams, only when their run was started with
  `--studies`, check each plant - condition pair of their hypotheses with Europe PMC, PubMed and
  ClinicalTrials.gov through the report's study check and its cache (no EMA). An article counts only
  when `STUDY_VALIDATION_MODEL` passes it and `llamacpp-qwen3.6:35b-a3b` (thinking off) confirms it
  (`study_confirmation_system.md`, saved as findings under that model's name); the 4B alone failed the
  plan's gate. The second check stops vLLM and runs on llama-server, before the links' vectors and at
  the dreams' epoch changes. Read at request time, never stored on the items, never given to a model
  or a report.
- Model output is re-validated in `ai/report_validation.py`: recommendations citing fragments that
  do not exist are dropped, and a partially valid report is labelled as partial in chat and PDF.
  Citation checking is not clinical validation — never imply that it is.
- Prompts are Markdown files loaded at runtime via `core/language.py::read_prompt`: the variant for
  Romanian `ai/prompts/<name>.md`, for English `ai/prompts/<name>_en.md` next to it, with the same JSON keys
  and citation rules. Edit both variants together. Every system prompt is written in English (the
  facts' one is still Romanian until its re-extraction is scheduled): the Romanian variant states
  the output language and diacritics explicitly and keeps its examples in Romanian. JSON field
  names sent to a model are English; the report's are mapped back to the internal section names by
  `report_validation.from_model_keys`. Changing a prompt changes the hash of the results built
  with it (positive tops, prohibitions, product safety, knowledge caches), which are then rebuilt.
- Embeddings are `Qwen/Qwen3-Embedding-4B`, 2560 dimensions: the index is built through the local
  `vllm-embed` server on the GPU (fp8), questions are embedded by the host Ollama
  (`qwen3-embedding:4b-q8_0`) on the CPU, and an Ollama failure stops the semantic signal with
  `SEMANTIC_MODEL_UNAVAILABLE` (`SEMANTIC_MODEL_NOT_PULLED` when the model is not installed). The
  startup warm-up search runs without the semantic signal, so readiness never depends on Ollama,
  and loads no model. It stays loaded after a question (`keep_alive` -1), in the web app as in the
  scripts; in the web app it leaves only when another model needs the RAM (one model per memory)
  or a Colibri report stops Ollama. Before
  a semantic search the chat loads that model through `POST /api/embedding-model/load` when
  `GET /api/embedding-model` says it is not loaded, with a temporary indicator. No other model is
  understood by the code.
- Ollama loads: every local Ollama model the app uses is loaded by the LLM host agent through the
  orchestrator (`backend/ai/ollama_loading.py`, `VllmRuntime.load_ollama_model`, agent
  `POST /ollama/load`): Colibri's server is stopped first (never the agent itself), a stopped
  Ollama is started, and the model is loaded with its requests' options. Not during a Colibri
  report; not in native runs or the scripts, where Ollama loads on the first request.
- One model per memory (web app only): `num_gpu` 0 means RAM, anything else VRAM. Before a load
  the agent unloads the Ollama models in that memory (and those in RAM when the new model spills
  there), and before a VRAM load `VllmRuntime` stops the idle vLLM report server. A model in use
  is never pushed out: the running report's Ollama model is `protect`ed, and a chat load into
  memory held by a running local report, `vllm-embed` or `vllm-translate` answers `busy`; the chat
  shows a waiting notice and asks again every 3 s (`GET /api/{embedding,classifier}-model`).
  Colibri keeps its own rules (stopped before any Ollama load; no load during its report). A
  llama.cpp report holds both memories: its chat loads answer `busy` too.
- GPU: before every vLLM start `llm-orchestrator` asks the LLM host agent to unload the host Ollama
  models that hold GPU memory (`size_vram > 0`) and refuses the start with `OLLAMA_GPU_BUSY` if they
  are still loaded after 30 s. The orchestrator never calls Ollama itself.
  Before an Ollama report with another model the app asks the same agent endpoint. The app never
  calls Ollama's admin API, nor the agent directly: every agent call goes through the orchestrator's
  `/host-agent/<path>` relay (`LLM_HOST_AGENT_URL` is set on the orchestrator only). Every Ollama request sends
  `keep_alive` -1 by default (`OLLAMA_KEEP_ALIVE_SECONDS`), so these unloads are what frees the GPU.
  Exception: in the web app the classifier (`MEDICAL_CONDITION_AI_LOCAL_MODEL`) is loaded before a
  message's first call and released after its last (`ai/classifier_model.py`, the agent's
  `POST /ollama/release`); `/api/classify` answers `loadClassifierModel` so the chat can say why.
- Colibri (`colibri-qwen3.8-flash-next:125b`) runs on the Windows host, outside Docker, through the host
  agent `src/scripts/llm_host_agent.py` (logon task from `llm_host_agent_startup.ps1`). Before a
  Colibri report the app stops the vLLM containers, has the agent close Ollama entirely (restarted
  through the agent when the job ends, if it ran before) and asks the agent for a RAM/VRAM check; below the thresholds in
  `core/report_models.py` the job waits for the user's decision (`awaiting_resources`). Any report
  with another model stops Colibri first. README section "Colibri report model" has the details.
- llama.cpp (`llamacpp-qwen3.6:35b-a3b`) runs `llama-server` on the Windows host, port 8012, two
  slots, through the same agent (its `LLAMACPP_*` numbers must match the `ReportModelSpec`). Before
  its report every Ollama model leaves, the RAM ones too (with them the experts page out), and the
  vLLM containers and Colibri stop. It stays loaded through cloud reports and stops before another
  local model, a learning level, a vLLM start or an Ollama load on the GPU. README section
  "llama.cpp report model".
- Loaded local models: `GET /api/local-models` (`ai/local_models.py`) shows every visitor the models in
  memory and their RAM/VRAM split, read only through the orchestrator (`/status` and the agent's
  `GET /models`) and cached 3 s for everyone; Colibri's and llama.cpp's splits are estimates. The admin alone
  (`canUnload`; 403 `MODEL_FORBIDDEN` for others) unloads one with `POST /api/local-models/unload`,
  whatever uses it; besides the source ingestion, which starts and
  stops it for the books in English, it is the only path that stops `vllm-translate`. README section
  "Local models window".

## Scoring

One SQL query produces one score per fragment from the signals the user enabled:
`4·P1 + 2·P2 + (K+1)/(K+L) + 2·(K+1)/(K+V)` (condition in title › condition in text › semantic ≥ lexical), the default
of `SEARCH_SCORE_FORMULA` (grammar in `core/score_formula.py`, used by `ai/search.py`); L, V, Q and H are
ranks (RRF) and `K` = `SEARCH_RRF_K`. Q (signal `D`, the facts' questions) counts only when the
formula names it and a published facts run of the language was embedded with the index model; H (signal
`E`, the questions of the published dreams, ticked by default since 2026-12-09) likewise with a published dreams run; otherwise
`effective_signals()` leaves it out, and the results carry the signals actually used. Changing weights or `K` changes retrieval quality —
measure before and after with `scripts/evaluate_retrieval.py --content` against a labelled
baseline, and say plainly that synthetic rankings validate the metric mechanism, not model quality.

The formula is also searched for, never changed by the application: `scripts.build_knowledge` with
`FORMULA_LEVEL` (the formula's job, higher than every level)
(`scripts/knowledge_formula.py`, logic in `ai/search_formula_learning.py`, plan 8.5/8.6) scores the formula in
force and a grid of candidates, plus the weights learned from the reports' citation logs, on the
signals of the 120 labelled queries computed once (a search with a formula that names every signal), and
proposes a better one to the admin through the `search_formula_better` notice, after every
evaluation on all the queries that finds one. The thresholds (+0.01 nDCG@10, at most 0.01 lost on a
subgroup, and the same +0.01 on the unseen fifths of a 5-fold cross-validation of the choice) are
constants of the module; an evaluation on part of the queries (`--size`, the learning card's 20 and 60) is a
probe that proposes nothing. Do not remove the cross-validation or let a probe propose: without them
most proposals were chance (README, "Search formula evaluation"). The admin edits
`SEARCH_SCORE_FORMULA` and `SEARCH_RRF_K` in `.env` and restarts.

## Commits

You are not allowed to commit any files to git

<!-- openwolf:begin -->
# OpenWolf

This project uses OpenWolf for context management. Read and follow .wolf/OPENWOLF.md at session start. Check .wolf/cerebrum.md before generating code. Grep .wolf/anatomy.md for a file's path before reading it (never read the whole index).
<!-- openwolf:end -->
