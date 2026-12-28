# anatomy.md

> Auto-maintained by OpenWolf. Last scanned: 2026-12-28T09:16:57.778Z
> Files: 1451 tracked | Anatomy hits: 0 | Misses: 0

> Project structure index. Auto-maintained by OpenWolf hooks and daemon.
> Run `openwolf scan` to generate, or wait for the first Claude Code session.
> Status: Pending initial scan

## ./

- `_gpu_probe.html` (~226 tok)
- `.dockerignore` (~107 tok)
- `AGENTS.md` — AGENTS.md (~17758 tok)
- `CLAUDE.md` — Claude Code entry point (~377 tok)
- `docker-compose.yaml` — Docker Compose: 2 services (~6658 tok)
- `pyproject.toml` — " = ["E402"] (~1136 tok)
- `README.md` — Project documentation (~88716 tok)
- `requirements-kge.txt` — The learned link prediction of the links level (KGE, plan 2026-11-27 6.6), installed in its own (~154 tok)
- `requirements-ocr.txt` — PaddleOCR for scanned PDF pages, installed in its own virtual environment (~194 tok)

## .agents/skills/deepchem/

- `SKILL.md` — deepchem (~204 tok)

## .agents/skills/design-system/

- `SKILL.md` — design-system (~205 tok)

## .agents/skills/handoff/

- `SKILL.md` — handoff (~188 tok)

## .agents/skills/medchem/

- `SKILL.md` — medchem (~201 tok)

## .agents/skills/optimize-for-gpu/

- `SKILL.md` — optimize-for-gpu (~214 tok)

## .agents/skills/paper-lookup/

- `SKILL.md` — paper-lookup (~212 tok)

## .agents/skills/ui-styling/

- `SKILL.md` — ui-styling (~202 tok)

## .agents/skills/ui-ux-pro-max/

- `SKILL.md` — ui-ux-pro-max (~208 tok)

## .claude/

- `launch.json` (~548 tok)
- `README.md` — Project documentation (~1370 tok)
- `settings.json` (~1191 tok)

## .claude/agents/

- `app-tester.md` — Environment (~3652 tok)

## .claude/commands/

- `designqc.md` (~449 tok)
- `handoff.md` (~296 tok)
- `reframe.md` — Mode: migrate [framework] (~607 tok)
- `security-audit.md` — Layer 1 — Dependencies (~579 tok)

## .claude/hooks/

- `block-git-commit.js` — PreToolUse(Bash) guard: refuse any command that would create a commit or (~785 tok)
- `openwolf-compat.js` — Keep harness translation outside OpenWolf's generated runtime, which updates overwrite. (~2607 tok)
- `README.md` — Project documentation (~855 tok)
- `ruff-format-check.js` — PostToolUse(Write|Edit|MultiEdit) advisory: after a .py file under src/ is (~1154 tok)
- `setup-openwolf-hooks.js` — Reapply repository-owned adapters after OpenWolf regenerates harness registrations. (~847 tok)

## .claude/rules/

- `compose-models.md` — Model servers (~181 tok)
- `database-and-tests.md` — Migrations and tests (~186 tok)
- `learning-levels.md` — Learning levels (~2857 tok)
- `texts-and-prompts.md` — Texts and prompts (~213 tok)

## .claude/skills/medicina-engineering/

- `architecture.md` — Senior architect — architecture documentation (~2134 tok)
- `database-engineering.md` — Senior Python developer — database expert (~2050 tok)
- `devops-docker-ci.md` — DevOps engineer — Docker, Compose, GitHub Actions (~1493 tok)
- `draw-io.md` — draw.io diagrams (~920 tok)
- `embeddings-engineering.md` — Senior Python developer — embeddings specialist (~2414 tok)
- `python-code-review.md` — Senior Python lead — code review (~1170 tok)
- `python-development.md` — Senior Python developer — general development (~3259 tok)
- `SKILL.md` — Engineering roles for medicina-naturista (~1032 tok)
- `xmind-architecture.md` — Senior architect — the architecture diagrams (~849 tok)
- `xmind.md` — XMind 8 — file format and editing (~1060 tok)

## .claude/skills/openwolf/

- `SKILL.md` — OpenWolf Operating Protocol (~799 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/

- `AGENTS.md` — AGENTS.md (~15777 tok)
- `README.md` — Project documentation (~84992 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/.claude/rules/

- `learning-levels.md` — Learning levels (~2409 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/aiWork/admin-preview/

- `main.tsx` — The real administration page over state.json, the state the new code computed from the migrated (~871 tok)
- `vite.config.ts` — Declares frontend (~257 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/aiWork/stage-b-preview/

- `index.html` — Stage B preview (~79 tok)
- `main.tsx` — The real administration page over state.json, the state the new code computed from the migrated (~788 tok)
- `vite.config.ts` — Declares frontend (~257 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/ai/

- `herb_index_catalog.py` — Catalog matching and fingerprints shared by association indexing and reading. (~2509 tok)
- `herb_positive_repository.py` — Short snapshot/cache transactions and atomic publication of source-polarity generations. (~9340 tok)
- `herb_substance_repository.py` — The substances' storage (migration 095): the cache of the model's answers, the tables of a run (~5799 tok)
- `knowledge_report.py` — The published knowledge levels at answer time (plan section 8.1, stage E9). (~2505 tok)
- `knowledge_repository.py` — Runs, cache, items, sources and atomic publication of the multilevel knowledge (migration 047). (~24242 tok)
- `knowledge_theme_patterns.py` — The patterns and gaps the themes level counts over its condition themes (plan 5.3) and the text (~3641 tok)
- `knowledge_view.py` — Read-only views of the published multilevel knowledge for the chat (plan section 9b). (~11173 tok)
- `learning_control.py` — The admin's control of the multilevel learning (plan 2026-11-27, 5.4b): the state and the pool. (~6080 tok)
- `message_classification.py` — Small, validated intent decisions through the existing local Ollama model. (~14754 tok)
- `microbe_details.py` — What the database holds about one catalog microorganism (plan 2026-12-18-detalii-despre-microorganis (~2156 tok)
- `model_runtime.py` — Brings the GPU to the state a report model needs before the job sends its first request. (~11761 tok)
- `search.py` — Offline search over the Postgres-backed medical index. Every fragment gets (~11630 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/core/

- `admin_notices.py` — Messages the application writes for the admin on its own initiative (plan 2026-11-27, 8.3). (~1434 tok)
- `contracts.py` — Shared data and port contracts; independent of HTTP and the UI. (~9010 tok)
- `conversation.py` — Conversation orchestration, independent of FastAPI and frontend modules. (~31582 tok)
- `error_report.py` — The details of a failed learning run for the admin's error window (plan 2026-11-30, 5.2). (~953 tok)
- `learning.py` — Pure rules of the multilevel learning control (plan 2026-11-27, 5.4b): level states, the order the (~20049 tok)
- `text_contract.py` — Generated key/parameter contract. Regenerate with scripts.manage_texts --generate. (~22810 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/migrations/

- `112_learning_level_identity.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1394 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/persistence/

- `learning_status.py` — Read-only snapshot of the multilevel knowledge runs for the learning control, in one short (~2273 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/resources/

- `texts.en.toml` — English application copy. Keys and named parameters match texts.ro.toml exactly. (~32555 tok)
- `texts.ro.toml` — Textele aplicației. Cheile și parametrii sunt în engleză; mesajele sunt în română. (~33404 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/backend/web/

- `main.py` — FastAPI JSON boundary. Slow stages use independent snapshots and atomic commits. (~30822 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/frontend/

- `styles.css` — Styles: 85 rules, 22 vars (~24643 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/frontend/api/

- `client.ts` — API routes: GET (1 endpoints) (~7484 tok)
- `types.ts` — Mirrors the JSON shapes produced by backend/web/main.py and (~10747 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/frontend/components/

- `AdminSection.tsx` — Whether the viewer is the administrator: the server sends these only to them. (~992 tok)
- `KnowledgeLevelPanel.tsx` — KIND_LABELS (~5569 tok)
- `LearningControl.tsx` — STATUS_LABELS (~9243 tok)
- `LearningErrorDialog.tsx` — What the window shows of a failure: from a run's recorded error, or, for a failure before any run (~1456 tok)
- `LearningLevels.tsx` — RANKINGS — renders form (~5807 tok)
- `LearningNoticeBanner.tsx` — What a level (or the formula's job) does, in the assistant's words; null for a level newer than (~2104 tok)
- `LearningPool.tsx` — QuestionDialog — renders modal (~6296 tok)
- `LevelIcon.tsx` — What each level builds, drawn on 48 x 48 in two tones: lines in the emblem's ink, and the shapes (~1066 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/frontend/lib/

- `levels.ts` — The learning levels, as core.learning names them. A level is its name everywhere; the number shown (~280 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/scripts/

- `build_knowledge.py` — Build the learning levels (plan 2026-11-27): every level of core.learning, and the search (~20885 tok)
- `knowledge_cloud.py` — The requests of the levels that ask a cloud model (the substances and the microbes): the client of D (~2958 tok)
- `knowledge_level_run.py` — What the builds of the facts, dossiers, themes and links share while they run (plan C13): the (~2938 tok)
- `llm_host_agent.py` — Windows host agent for the local LLMs: Colibri, the host Ollama and the knowledge build. (~31966 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/tests/integration/

- `test_herb_conditions.py` — Actual PostgreSQL DISTINCT, aliases and literal ILIKE matching in an isolated DB. (~9069 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/tests/unit/ai/

- `test_build_hybrid_index.py` — FakeClock: make_chunk, embed, fake_embed, test_normalize_text_preserves_composed_romanian_diacritics (~18138 tok)

## .claude/worktrees/amazing-nightingale-00bcc0/src/tests/unit/scripts/

- `test_host_agent_relay.py` — The orchestrator's relay to the LLM host agent, both real HTTP servers on loopback ports: the (~2404 tok)

## .github/

- `dependabot.yml` — Dependabot security updates: a pull request is opened only when a dependency has a known (~431 tok)

## .github/workflows/

- `ci.yml` — CI: Verify application (~1498 tok)

## aiPlans/

- `2026-10-21-optimizare-procesare-topuri.md` — Optimizarea procesării topurilor — implementare și validare, 22 octombrie 2026 (~2574 tok)
- `2026-10-21-topuri-recomandari-pozitive-activare.md` — Activarea clasamentului pozitiv — actualizat la 22 octombrie 2026 (~1476 tok)
- `2026-10-21-topuri-recomandari-pozitive-fara-contraindicatii.md` — Topuri bazate pe recomandări pozitive din surse (~8284 tok)
- `2026-10-22-algoritm-structural-topuri.md` — Algoritm structural pentru topuri: context, roluri si restrictii (~1324 tok)
- `2026-10-22-calibrare-prompturi-topuri.md` — Calibrarea prompturilor pentru topurile pozitive (~1495 tok)
- `2026-10-25-clean-documents-stable.md` — Stable document cleaning (~527 tok)
- `2026-10-26-atentionari-si-interactiuni-produse-naturiste.md` — Plan: atenționări și interacțiuni pentru toate produsele naturiste (~21296 tok)
- `2026-10-26-plante-afectiuni-utile-si-interzise.md` — Plan: afecțiuni în care o plantă este utilă sau interzisă (~8307 tok)
- `2026-10-26-top-produse-naturiste-pentru-afectiune.md` — Plan: top produse naturiste pentru o afectiune (~4761 tok)
- `2026-10-27-afisare-imagini-produse-in-chat.md` — Afișarea imaginilor produselor în chat (~2023 tok)
- `2026-10-27-imagini-produse-naturiste.md` — Imagini pentru produsele din herbs (~1668 tok)
- `2026-10-28-detalii-ai-in-timpul-generarii.md` — Detalii AI în timpul generării (~398 tok)
- `2026-10-28-diagnostic-ollama-si-validare-raport.md` — Diagnostic Ollama și validare raport (~1008 tok)
- `2026-10-28-previzualizare-separata-pe-lot.md` — Previzualizare separată pentru fiecare lot (~681 tok)
- `2026-10-29-doua-loturi-paralele.md` — Două loturi simultane în același raport (~939 tok)
- `2026-10-29-eliminare-estimare-fixa.md` — Eliminarea estimării fixe per 44.500 caractere (~340 tok)
- `2026-10-29-gemma3-provider-error.md` — Gemma3 1B: eroare in fluxul Ollama (~1317 tok)
- `2026-10-29-loturi-raport-buget-tokeni.md` — Loturi de raport cu buget in tokeni (~1938 tok)
- `2026-10-29-nutritie-campuri-fara-continut.md` — Nutritie: marcaje text fara continut (~577 tok)
- `2026-10-29-rapoarte-ai-engleza-traducere-locala-romana.md` — Generarea raportului în engleză, cu traducere locală și afișare în română (~5806 tok)
- `2026-10-29-report-batch-workers-env.md` — Configurare REPORT_BATCH_WORKERS (~348 tok)
- `2026-10-29-suport-romana-engleza.md` — Plan: aplicație în română și engleză (~8477 tok)
- `2026-10-30-clean-documents-english.md` — English document cleanup (~224 tok)
- `2026-11-01-top-produse-pe-afectiune-formula-l1-l2-l3.md` — Top produse pe afectiune: ordonare dupa formula L1/L2/L3 (~3395 tok)
- `2026-11-02-eliminare-primary-din-secondary-conditions.md` — Eliminare afectiunilor primare din secondary_medical_conditions (script SQL la reindexare) (~4332 tok)
- `2026-11-03-integrare-vllm-translategemma.md` — Plan: integrarea vLLM pentru `translate_markdown.py` (faza 1: `translategemma:4b`) (~5934 tok)
- `2026-11-04-vllm-qwen35-9b-indexare.md` — Indexare: `ollama-qwen3.5:9b` → `vllm-qwen3.5:9b` — abandonat (~3781 tok)
- `2026-11-06-vllm-phi4-mini-on-demand-containers.md` — On-demand vLLM containers and the Qwen2.5-7B report model (~4930 tok)
- `2026-11-13-cautare-lexicala-bm25.md` — Plan: căutare lexicală BM25 (modelul Lucene / Elasticsearch, în PostgreSQL) (~3140 tok)
- `2026-11-14-rrf-semnale-lexical-semantic.md` — Plan: RRF (Reciprocal Rank Fusion) for the L and V signals (~2962 tok)
- `2026-11-23-vllm-embeddings-indexare.md` — Embeddings la indexare prin vLLM (~5636 tok)
- `2026-11-24-ollama-gpu-si-model-embeddings-chat.md` — Descărcarea modelelor Ollama înainte de vLLM și încărcarea modelului de embeddings la întrebări (~2114 tok)
- `2026-11-24-qwen3-embedding-4b.md` — Trecerea la Qwen3-Embedding-4B (~3925 tok)
- `2026-11-25-ultimul-model-raport-in-panou.md` — Plan: ultimul model AI folosit la un raport, afisat in panoul de generare (~1595 tok)
- `2026-11-27-invatare-multinivel-din-embeddinguri.md` — Plan: învățare multinivel (L0–L4) din fragmente și embeddinguri (~88635 tok)
- `2026-11-27-verificare-reocr-viziune-extract-pdf.md` — Plan: PaddleOCR pentru paginile scanate în `extract_pdf_markdown.py` (~3460 tok)
- `2026-11-29-merging-qwen35-4b-romana.md` — Plan: un qwen3.5:4b mai bun în română prin model merging (cu Qwen3.5-4B-EU) (~4880 tok)
- `2026-11-29-test-calitate-raport-ro-vs-en-qwen35-4b.md` — Test: calitatea raportului qwen3.5:4b (vLLM) pe fragmente RO vs EN (~3097 tok)
- `2026-11-30-niveluri-l0-l2-din-build-hybrid-index.md` — Plan: etapele din `build_hybrid_index.py` devin nivelurile de invatare L0-L2 (~8037 tok)
- `2026-12-01-vllm-gemma4-e2b-inlocuieste-qwen25.md` — Plan: Gemma 4 E2B prin vLLM in locul lui Qwen2.5-7B (~3896 tok)
- `2026-12-08-nivelul-l5-visare-si-tribunal.md` — Plan: nivelul L5 "Visare si tribunal" - ipoteze libere, verificate strict, in bucla (~8311 tok)
- `2026-12-08-set-de-date-invatare-multinivel.md` — Plan: coloana "Set de date" in locul coloanei "Model" din "Invatare multinivel" (~3918 tok)
- `2026-12-09-traducere-corpus-ro-en-glosar-validare.md` — Plan: retraducerea corpusului RO -> EN cu glosar din catalog si validare dupa traducere (~12257 tok)
- `2026-12-10-corecturi-catalog-afectiuni.md` — Corecturi propuse pentru catalogul de afectiuni (`medical_conditions`, `medical_condition_synonyms`) (~1621 tok)
- `2026-12-10-corecturi-catalog-herbs.md` — Corecturi propuse pentru catalogul de produse (`herbs`, `herb_aliases`) (~1734 tok)
- `2026-12-10-validare-ncbi-pubmed-produse-raport.md` — Plan: a doua sursa de studii pentru uz_intern / uz_extern - NCBI E-utilities (PubMed) (~3528 tok)
- `2026-12-11-imbunatatiri-l0-index.md` — Plan: imbunatatiri la nivelul L0 (indexul) (~2612 tok)
- `2026-12-11-imbunatatiri-l1-clasamente.md` — Plan: imbunatatiri la nivelul L1 (clasamentele produs–afectiune) (~4198 tok)
- `2026-12-11-imbunatatiri-l2-liste-de-siguranta.md` — Plan: imbunatatiri la nivelul L2 (listele de siguranta ale produselor) (~7121 tok)
- `2026-12-12-imbunatatiri-l4-dosare.md` — Plan: imbunatatiri la nivelul L4 (dosarele) (~5018 tok)
- `2026-12-12-imbunatatiri-l5-teme-si-reguli.md` — Plan: imbunatatiri la nivelul L5 (temele si regulile) (~8034 tok)
- `2026-12-12-imbunatatiri-l6-legaturi.md` — Plan: imbunatatiri la nivelul L6 (ipoteze, conexiuni, precautii, goluri) (~5067 tok)
- `2026-12-12-imbunatatiri-l7-ipoteze-libere.md` — Plan: imbunatatiri la nivelul L7 (ipoteze libere, bucla de visare) (~2965 tok)
- `2026-12-13-integrare-qwen35-9b-awq-vllm.md` — Plan: `cyankiwi/Qwen3.5-9B-AWQ-4bit` prin vLLM, ca model pentru rapoarte (~2327 tok)
- `2026-12-13-reducere-risc-juridic.md` — Plan: reducerea riscului juridic al aplicatiei NaturaMind (~9195 tok)
- `2026-12-14-graf-l3-noduri-si-muchii-noi.md` — Plan: graful L3 - noduri si muchii noi (~3693 tok)
- `2026-12-14-ingerare-surse-din-ui.md` — Plan: sectiunea "Surse" - ingerarea PDF-urilor din interfata (~4069 tok)
- `2026-12-14-memorie-agenti-openwolf.md` — Memorie pe termen lung pentru agentii de dezvoltare (~535 tok)
- `2026-12-15-nivel-l8-substante-bioactive.md` — Plan: nivelul L8 - substante bioactive si cantitatile lor (~4380 tok)
- `2026-12-15-revizuire-l0-l7-constatari.md` — Revizuire L0-L7: constatari si propuneri (~26608 tok)
- `2026-12-16-p21-numaratoare.sql` — P21 (aiPlans/2026-12-15-revizuire-l0-l7-constatari.md): itemii publicati de nivelul 6 ale caror (~1165 tok)
- `2026-12-16-pagina-administrare.md` — Plan: pagina "Administrare" (panou de administrare intr-un tab separat) (~3469 tok)
- `2026-12-18-aliasuri-microorganisme.tsv` (~4173 tok)
- `2026-12-18-bacteriofagi-si-bacteriile-tinta.md` — Plan: bacteriofagii si bacteriile pe care le ataca (~3495 tok)
- `2026-12-18-catalog-microorganisme-si-legare-l3.md` — Catalog de microorganisme in DB si legarea lui in graful L3 (~3962 tok)
- `2026-12-18-cost-deepseek-l8-l9.md` — Costul cererilor catre deepseek-flash la L8 si L9 (~2205 tok)
- `2026-12-18-detalii-despre-microorganism.md` — Plan: "Detalii despre <microorganism>" in chat (~4539 tok)
- `2026-12-18-exceptii-microorganisme.md` — Lista de exceptii (P6): microorganisme din catalog care NU devin `microbe:` in graf (~1313 tok)
- `2026-12-18-formula-antimicrobiana.md` — Plan: "Cerceteaza formula antibacteriana / antifungica / antivirala" in chat (~5869 tok)
- `2026-12-18-muchiile-l8-in-graful-l3.md` — Muchiile L8 in graful L3 (citite de L6 si L7) (~2348 tok)
- `2026-12-18-nivel-l9-substante-si-microorganisme.md` — Plan: nivelul L9 - substantele active si microorganismele pe care le distrug (~5142 tok)
- `2026-12-19-dovada-pubmed-pentru-l9.md` — Plan: dovada PubMed pentru perechile nivelului 9 (si daca PubMed poate inlocui DeepSeek) (~4710 tok)
- `2026-12-19-formule-antiinflamatoare-si-anticancerigena.md` — Plan: "Cerceteaza formula antiinflamatoare" si "Cerceteaza formula anticancerigena" (~3400 tok)
- `2026-12-19-l6-pe-deepseek-flash.md` — L6 (legaturi si ipoteze) pe deepseek-flash, cu mai multi candidati intr-o cerere (~2874 tok)
- `2026-12-19-l9-din-pubchem.md` — Plan: nivelul 9 din testele de laborator ale PubChem, in locul intrebarilor catre DeepSeek (~6334 tok)
- `2026-12-20-migrare-uleiuri-esentiale-lipsa.md` — Migrare: 223 de uleiuri esențiale lipsă din catalog (~3316 tok)
- `2026-12-20-renumerotare-niveluri.md` — Plan: nivelurile de invatare primesc nume fixe si ordinea noua L0-L9 (~3718 tok)
- `2026-12-21-detalii-despre-substanta.md` — Plan: "Detalii despre <substanta activa>" in chat (~6301 tok)
- `2026-12-21-note-pe-activitati-substante.md` — Plan: nota (1-10) langa fiecare activitate a unei substante (~4310 tok)
- `2026-12-21-top-substante-active-pe-categorii.md` — Plan: "Top 100 substante active" intreaba categoria de produse (~5217 tok)
- `2026-12-22-indicatii-chembl-detalii-substanta.md` — Plan: indicatiile clinice din ChEMBL in "Detalii despre <substanta>" (~6299 tok)
- `2026-12-22-llamacpp-qwen36-35b-a3b-rapoarte.md` — Plan: Qwen 3.6 35B-A3B prin llama.cpp, ca model pentru rapoarte, cu 2 cereri in paralel (~5865 tok)
- `2026-12-22-pool-de-invatare-atentionari-export-graf.md` — Plan: "Pool de învățare", atentionarile ca item de pool, "Exportă graf" (~5508 tok)
- `2026-12-22-validare-clinicaltrials-gov-produse-raport.md` — Plan: a treia sursa de studii pentru uz_intern / uz_extern - ClinicalTrials.gov (~6993 tok)
- `2026-12-22-validare-ema-produse-raport.md` — Plan: a patra sursa pentru uz_intern / uz_extern - EMA (Agentia Europeana pentru Medicamente) (~6386 tok)
- `2026-12-22-vizualizare-graf-conexiuni-si-ipoteze.md` — Plan: "Vizualizare graf" pe randul "Conexiuni și ipoteze" (~5310 tok)
- `2026-12-22-vizualizare-graf-vise.md` — Plan: "Vizualizare graf" pe randul "Visează" (~7642 tok)
- `2026-12-23-mai-multe-surse-in-dovada-perechilor.md` — Plan: Europe PMC si ClinicalTrials.gov langa PubMed in dovada perechilor (formule si topuri) (~6819 tok)
- `2026-12-24-cantitati-din-duke-pentru-substante.md` — Plan: cantitatile de substante active din surse publice (Dr. Duke, Phenol-Explorer), in nivelul subs (~5849 tok)
- `2026-12-24-cantitati-din-surse-publice-pentru-substante.md` — Plan: cantitatile de substante active din surse publice (Dr. Duke, Phenol-Explorer), in nivelul subs (~5943 tok)
- `2026-12-24-email-phenol-explorer.md` — Cerere de permisiune catre Phenol-Explorer (~802 tok)
- `2026-12-26-buton-cauta-studii-la-ipoteze.md` — Plan: butonul "Caută studii" la ipoteze (~2790 tok)
- `2026-12-26-studii-stiintifice-in-ipoteze.md` — Plan: studiile stiintifice incorporate in ipoteze (~3489 tok)
- `2026-12-26-validare-consensus-produse-raport.md` — Plan: a cincea sursa pentru uz_intern / uz_extern - Consensus (consensus.app) (~5277 tok)
- `2026-12-28-eliminare-modele-ollama-si-qwen4-35b-a3b.md` — Plan: fara Ollama; Qwen4 35B-A3B pentru rapoarte si trei modele mutate pe llama.cpp (~4393 tok)
- `bacterii-patogene-om.jsonl` (~7696 tok)
- `bacteriofagi-bacterii-tinta.jsonl` — Declares IV (~6838 tok)
- `bacteriofagi-utili-om.jsonl` (~2367 tok)
- `download_archive_pdfs.py` — Download the PDFs listed in archive-org-pdf-links.jsonl, one after the other. (~3380 tok)
- `essential_oils_missing.jsonl` (~6431 tok)
- `fungi-patogeni-om.json` (~4342 tok)
- `plan-atentionari-din-sursa-migrare.md` — Plan: atentionari si contraindicatii dintr-o sursa documentara, inserate printr-o migrare (~10369 tok)
- `plan-effort-generare-raport.md` — Plan: selector de effort AI la generarea raportului (~3459 tok)
- `plan-extindere-atentionari-contraindicatii-interactiuni.md` — Plan: refacerea atentionarilor, contraindicatiilor si interactiunilor per produs naturist (~7102 tok)
- `plan-setari-lot-raport-ui.md` — Plan: setări tehnice ale raportului în UI (tokeni per lot, loturi paralele, tokeni de ieșire) (~3891 tok)
- `plan-siguranta-herbs-in-raport.md` — Plan: atentionari, contraindicatii si interactiuni din baza de date in raportul final (~2928 tok)
- `virusuri-patogeni-om.json` (~2870 tok)

## aiPlans/tmp/

- `benchmark-condition-synonyms.py` — Exercise the real ranking pipeline on the frozen sample with an in-memory repository. (~3676 tok)
- `benchmark-frozen-concurrency.py` — Compare bounded concurrent local classification on a frozen herb sample. (~6659 tok)
- `benchmark-full-fragment-pipeline.py` — Exercise the real ranking pipeline on the frozen sample with an in-memory repository. (~2907 tok)
- `benchmark-herb-associations.py` — Measure one herb's complete published condition set without production writes. (~5365 tok)
- `benchmark-local-condition-scope.py` — Exercise the real ranking pipeline on the frozen sample with an in-memory repository. (~4009 tok)
- `bilingual_final_probe.py` — Manual synthetic acceptance checks; no AI, active database or corpus access. (~2681 tok)
- `build_product_condition_xmind.py` — Build a source-pinned XMind 8 description of the existing classifier. (~9794 tok)
- `caution-preview.mjs` — Declares workspace (~1435 tok)
- `compare-ranking-context.py` — Read-only, uncached paired local-Ollama context experiment over a bounded sample. (~5004 tok)
- `herb_images_batch.py` — Prepare read-only catalog queues and atomically save resumable image outputs. (~2388 tok)
- `investigate-ollama-classification.py` — Bounded read-only ablations of three classifier failures; no production edits or cache writes. (~2582 tok)
- `parallel-report-probe.py` — Manual, synthetic concurrency probe; no model, database or application service is contacted. (~3767 tok)
- `positive-ranking-activate.py` — Publish a complete generation under the operator's recorded acceptance criteria. (~735 tok)
- `positive-ranking-audit-prototype.py` (~1050 tok)
- `positive-ranking-baseline.py` — take, heartbeat (~1928 tok)
- `positive-ranking-benchmark-report.py` (~1044 tok)
- `positive-ranking-calibration-check.py` (~1067 tok)
- `positive-ranking-compact-probe.py` (~258 tok)
- `positive-ranking-continuous-supervisor.py` — Run one local ranking with minute progress updates and no thermal monitoring. (~2668 tok)
- `positive-ranking-full-corpus.py` — Prepare an inactive full-corpus ranking with operator progress and no thermal monitoring. (~2712 tok)
- `positive-ranking-full-supervisor.ps1` — Declares Save (~1172 tok)
- `positive-ranking-independent-sample.py` — take (~1522 tok)
- `positive-ranking-independent2-gold.py` — Declares are (~3070 tok)
- `positive-ranking-independent3-gold.py` (~3372 tok)
- `positive-ranking-optimized-benchmark.py` — MemoryRepository: source_fingerprints, read_snapshot, cached, create_run + 4 more (~1640 tok)
- `positive-ranking-parallel-pilot.py` — temperature, cool, classify (~1099 tok)
- `positive-ranking-ready-audit.py` — Audit a completed generation against existing textual gold without inference or mutation. (~2281 tok)
- `positive-ranking-review-gold.py` — Declares is (~1999 tok)
- `positive-ranking-serial-report.py` (~1472 tok)
- `positive-ranking-serial-validation.py` — MemoryRepository: load, read_snapshot, cached, create_run + 5 more (~2255 tok)
- `positive-ranking-six-passages-audit.py` (~1078 tok)
- `positive-ranking-structural-inventory.py` (~1006 tok)
- `positive-ranking-template-probe.py` (~417 tok)
- `positive-ranking-workload-plan.py` — ReadOnlyRepository: load, read_snapshot, analysis_digest, cached + 1 more (~614 tok)
- `probe-whole-fragment-v8.py` — Compare two frozen-sample requests with reconstructed production batches; read-only DB. (~4088 tok)
- `report-condition-synonyms.py` — Compare the synonym-payload calibration against the previous frozen-sample run. (~2419 tok)
- `report-ranking-context.py` — Summarize the bounded context comparison without changing application state. (~3079 tok)
- `report-scoped-positive-priority.py` — Report calibration of local disease scope and three-label positive-priority inference. (~2176 tok)
- `summarize-simple-prompts.py` — Compare fixed-sample model results before and after prompt simplification. (~3248 tok)

## aiPlans/tmp/2026-10-27-sunatoare-qwen/

- `rezultat.md` — Test real Qwen: sunătoare — Hypericum perforatum (~901 tok)
- `test_qwen_sunatoare.py` — Opt-in live Qwen probe using production safety code; database access is read-only. (~1938 tok)

## aiPlans/tmp/association-optimization-20261025/

- `make-report.py` — Audit saved local calibration runs and report the unchanged reference labels. (~3936 tok)

## aiPlans/tmp/condition-top-20261026/

- `preview_server.py` — Loopback-only preview of the real Composer, with synthetic submission feedback. (~522 tok)
- `preview.cjs` — path: Preview (~357 tok)
- `verify.py` — Disposable manual probes; synthetic data only, outside the maintained test suite. (~2673 tok)

## aiPlans/tmp/gemma3-vs-qwen1-20261025/

- `README.md` — Project documentation (~719 tok)
- `write-report.py` — Audit completed frozen-sample experiments and write a reproducible comparison. (~3996 tok)

## aiPlans/tmp/herb-evidence-20261024/

- `preview.py` — Isolated synthetic UI preview; no corpus, database or provider access. (~789 tok)

## aiPlans/tmp/herb-safety-preview/

- `bundle.cjs` — Declares path (~135 tok)
- `preview.tsx` — groupId (~740 tok)

## aiPlans/tmp/herb-safety-preview/public/

- `mobile.html` — Previzualizare la 390 px (~76 tok)

## aiPlans/tmp/herb-ui-20261027/

- `capture.mjs` — Declares capture (~518 tok)
- `preview.mjs` — API routes: GET (1 endpoints) (~2797 tok)

## aiPlans/tmp/positive-ranking-optimization/

- `positive-audit-prototype.md` — Audit semantic al unei asocieri propuse (~543 tok)
- `precision-current-state.json` (~579 tok)
- `semantic-policy-candidate.md` (~651 tok)
- `semantic-policy-restored.md` (~744 tok)
- `validation-report.md` — Validarea optimizarii topurilor - actualizare 22 octombrie 2026, seara (~4475 tok)

## aiPlans/tmp/product-condition-diagram/

- `InspectXmind.java` — InspectXmind: main (~120 tok)
- `ValidateXmind.java` — ValidateXmind: main (~430 tok)

## aiScripts/

- `compact.bat` (~54 tok)

## aiWork/

- `agent_adopt_edit.py` — KnowledgeJobs: open, poll, wait, status + 5 more (~2254 tok)
- `apply_limits.py` — Pydantic: ReportBatchEstimateResponse (~2797 tok)
- `apply_model_limits.py` — edit, unique_pairs (~2794 tok)
- `apply_tail.py` — prepare, run_language, resumable_run (~951 tok)
- `bench_gpu_slice.py` — Measure windows/s of the CUDA embedder for several _GPU_SLICE values (run with .venv-gpu). (~573 tok)
- `bench_parallel_ollama.py` — Benchmark: sequential vs 2 parallel threads of association batches to Ollama qwen3.5:9b. (~2687 tok)
- `bm25_review_probe.py` — Probe for the search.py ParadeDB review: timing of the lexical scan with and without the (~908 tok)
- `bm25_review_probe2.py` — Second probe for the search.py review: typos with and without fuzzy, whether a resolved (~806 tok)
- `check_chars_batches.py` (~310 tok)
- `check_run_stage.py` — Throwaway: _run_stage with fakes -- local runs once, deepseek retries a transient failure. (~579 tok)
- `check_write_retry.py` — Throwaway: ProductSafetyRepository.transaction retries a busy index lock on writes only. (~382 tok)
- `colibri_bench.py` — Speed benchmark for an OpenAI-compatible server (Colibri coli serve). (~1648 tok)
- `compare_safety.py` — Scratch: find the herb_name rule of the JSON file and diff it against the live database. (~410 tok)
- `e2e_extension.py` — Q: answer, complete_json, complete_batch, embed + 1 more (~2251 tok)
- `e2e_resume.py` — Q: msgs, complete_json, complete_batch, run (~1203 tok)
- `edit_build_evidence.py` — One-off edit: build_knowledge level 1 to the evidence-citing extraction (version 3). (~2318 tok)
- `edit_client.py` (~2174 tok)
- `edit_eta.py` — One-off edit: the time left of levels 1 and 2 blends speeds over the recent units only. (~1628 tok)
- `edit_frontend.py` — apply (~1069 tok)
- `edit_l1_evidence.py` — One-off edit: L1 extraction to numbered sentences with evidence ids (version 3). (~3995 tok)
- `edit_main.py` (~1655 tok)
- `edit_readme.py` (~1876 tok)
- `edit_repo_evidence.py` — One-off edit: knowledge_repository writes and reads evidence through migration 052's tables. (~3091 tok)
- `edit_retrieval.py` — EvidenceTokenBudget: apply, collect, collect, content_budget + 1 more (~1805 tok)
- `edit_texts.py` — apply (~705 tok)
- `export_l1_product.py` — Export every L1 item about one catalog product from one run as JSON: each cited passage once in (~1168 tok)
- `export_safety_current.py` — Scratch: dump the active herb_safety_messages rows (both languages) with herb identity. (~504 tok)
- `export_safety_current.sql` (~143 tok)
- `extract_old_rows.py` — Scratch: write the file rows that the database no longer holds into a separate JSON file. (~455 tok)
- `fingerprint_110.py` — Catalog fingerprint on a throwaway database, without and with migration 110. (~428 tok)
- `fix3.py` (~171 tok)
- `gen_compare.py` — Throwaway: the same 10-product generation batch with one model; saves the raw answer, no DB writes. (~654 tok)
- `gen_single.py` — Throwaway: HERB_SAFETY_MINISTRAL_BATCH_SIZE=1 -- ten known products, one request each; no DB writes. (~649 tok)
- `inspect_file_format.py` — Scratch: reproduce the JSON file byte-for-byte and find its sort order. (~853 tok)
- `l2_gemma_bench.py` — One-off: level 2 safety generation, ollama ministral-3:8b vs vLLM gemma4-e2b (read-only). (~1713 tok)
- `merge_safety.py` — Scratch: merge the database rows missing from herb_safety_messages.json into the file. (~1967 tok)
- `oils_group_1.jsonl` (~1068 tok)
- `oils_group_2.jsonl` (~562 tok)
- `oils_group_3.jsonl` (~936 tok)
- `oils_group_4.jsonl` (~641 tok)
- `oils_group_5.jsonl` (~593 tok)
- `oils_group_6.jsonl` (~395 tok)
- `oils_group_7.jsonl` (~821 tok)
- `oils_group_8.jsonl` (~750 tok)
- `oils_group_9.jsonl` (~625 tok)
- `oils_round2_c.jsonl` (~402 tok)
- `oils_round2_dg.jsonl` (~204 tok)
- `oils_round2_tz.jsonl` — Declares essential (~351 tok)
- `patch_deepseek.py` — One-off patch: remove the DeepSeek stage from the safety extension (run once, then delete). (~3330 tok)
- `patch_ds_default.py` — patch (~1119 tok)
- `patch_gemma.py` — patch, stage_digest, stage_digest (~1822 tok)
- `patch_local_model.py` — patch (~2073 tok)
- `patch_orch.py` — sub, check_input_fits, check_input_fits (~3118 tok)
- `patch_p3.py` — patch, dedup_prompt, dedup_semantic, dedup_cache_key (~2155 tok)
- `patch_reindex.py` — patch (~676 tok)
- `proba_d1_evidence.py` — Proba pentru D1 (L7, verificarea in surse): parsarea raspunsului si etichetele. (~652 tok)
- `proba_semantic_scholar.py` — Proba pentru planul Semantic Scholar: ce intoarce API-ul pe perechi reale (produs, afectiune) si cat (~2937 tok)
- `rank.sql` — Read-only: ids of the strings in the order the database collation sorts (type, problem). (~59 tok)
- `remove_old_rows.py` — Scratch: remove from herb_safety_messages.json the rows listed in herb_safety_messages.not_in_databa (~705 tok)
- `rrf_k_sweep.py` — Read-only sweep: RRF (rank-based L and V) vs the current score, for several k. (~1592 tok)
- `safety_counts.sql` (~90 tok)
- `smoke_reindex.py` — Throwaway: the normal reindex calls the safety extension once, publishes both runs. (~276 tok)
- `sort_check.sql` — Read-only: returns the original row positions (0-based) in the order the database collation sorts th (~80 tok)
- `tail_new.py` — prepare (~4472 tok)
- `test_reuse_embeddings.py` — Throwaway check (not part of the repo tests): a dictionary-only change reuses stored vectors. (~1118 tok)
- `time_batches.py` — Throwaway timing: one real qwen batch of 10 products, then one gemma dedup batch; nothing is saved. (~558 tok)
- `try_dedup_model.py` — Throwaway: run the dedup stage of one product with another local model; writes nothing to the DB. (~507 tok)
- `try_migration_110.py` — Apply every migration on a throwaway database and print the counts of migration 110. (~623 tok)
- `verify_1.jsonl` (~2750 tok)
- `verify_2.jsonl` (~2537 tok)
- `verify_3.jsonl` — Declares flower (~2371 tok)
- `verify_4.jsonl` — Declares eucalyptus (~2741 tok)
- `verify_5.jsonl` (~2628 tok)
- `verify_6.jsonl` — Declares essential (~2292 tok)
- `verify_essential_oils_sql.py` — Read-only check: the 223 rows of migration 110 against aiPlans/essential_oils_missing.jsonl. (~395 tok)
- `verify_merge.py` — Scratch: independent checks of the merged candidate against the original file and the database. (~1068 tok)
- `vllm_phase0_payload.py` — Phase 0 helper: dump real association batches (system prompt, user payload, JSON schema) to (~1835 tok)
- `vllm_thinking_budget_check.py` — Phase 0: does vLLM's Chat Completions honor thinking_token_budget with a JSON schema? (~857 tok)
- `why_dedup_rejected.py` — Throwaway: send the products still without a cached grouping to gemma, one by one, and show (~604 tok)
- `xm_edit_e4a.py` — Add the E4a knowledge build control to architecture/local-ai-models.xmind (content.xml + evidence). (~2704 tok)

## aiWork/admin-preview/

- `index.html` — Admin preview (~79 tok)
- `main.tsx` — Preview of the real administration page with a mocked API (no backend, no database, no agent). (~3548 tok)
- `vite.config.ts` — Declares frontend (~257 tok)

## aiWork/catalog-review/

- `gen_migration.py` — Throwaway: build the catalog-correction migration from the reviewed lists (high confidence only). (~4279 tok)
- `INSTRUCTIONS.md` — Review of one batch of the herbs catalog (~1188 tok)

## aiWork/catalog-review/out/

- `batch_01.jsonl` (~12327 tok)
- `batch_02.jsonl` (~9370 tok)
- `batch_03.jsonl` (~11000 tok)
- `batch_04.jsonl` (~11908 tok)
- `batch_05.jsonl` (~10365 tok)
- `batch_06.jsonl` (~12250 tok)
- `batch_07.jsonl` (~10519 tok)
- `batch_08.jsonl` (~8319 tok)
- `batch_10.jsonl` (~7121 tok)

## aiWork/chembl-coverage/

- `db_peek.py` — Read-only look at the tables the ChEMBL coverage measure needs. Run from the repository root. (~293 tok)
- `measure.py` — How many substances, products and product-condition pairs ChEMBL's indication table reaches (read on (~4474 tok)
- `probe_control.py` — The download's thread, lock, failure path and the two routes' refusal, on `medicina_chembl` (~647 tok)
- `probe_details.py` — What ChEMBL's indications would add to "Detalii despre <substanta>" (read only, from the cache of me (~1725 tok)
- `probe_download.py` — Applies every migration to a throwaway database and runs the application's ChEMBL download into it. (~619 tok)
- `probe_read.py` — What the chat answers with the downloaded ChEMBL data. Read only for the application's database: the (~2149 tok)

## aiWork/classifier-bench/

- `bench.py` — Benchmark of the classifier model: Ollama models against vllm-gemma4:e2b, on the app's own code. (~1362 tok)
- `cases.py` — Test messages with their expected answers. (~1890 tok)
- `score.py` — Score the results/*.json files: python score.py <label> [<label> ...] [--errors]. (~1224 tok)

## aiWork/clinicaltrials/

- `probe_cache.py` — The registry cache without expiry, on a throwaway database: save, read, clear. (~519 tok)
- `probe_end_to_end.py` — F3 probe on a throwaway database (medicina_pytest): the real sources and the local model for two (~1474 tok)
- `probe_models.py` — Plan 4.6: the same verdicts from vllm-qwen3.5:4b and llamacpp-qwen3.6:35b-a3b. Measures only: (~2478 tok)
- `probe_prompt.py` — Plan 4.5: the registry prompt on the trials with posted results, with the local study model. (~640 tok)
- `probe_search.py` — F1 probe: the ten pairs of the plan's section 3 against the real registry, with the catalog's (~781 tok)

## aiWork/cloud-cost-check/

- `probe.py` — Probe of backend.ai.cloud_cost (plan 2026-12-18-cost-deepseek-l8-l9.md, C7): the cost of known usage (~726 tok)

## aiWork/condition-review/

- `INSTRUCTIONS.md` — Review of one batch of the medical-conditions catalog (~1231 tok)

## aiWork/condition-review/out/

- `corpus_01.jsonl` (~3656 tok)
- `corpus_02.jsonl` (~3990 tok)
- `corpus_03.jsonl` (~5894 tok)
- `corpus_04.jsonl` — Declares with (~6800 tok)
- `corpus_05.jsonl` (~5659 tok)
- `corpus_06.jsonl` (~5796 tok)
- `corpus_07.jsonl` (~5065 tok)
- `corpus_08.jsonl` (~6579 tok)
- `corpus_09.jsonl` (~4808 tok)
- `corpus_10.jsonl` (~3704 tok)
- `rest_02.jsonl` — Declares III (~5400 tok)
- `rest_03.jsonl` (~7551 tok)
- `rest_04.jsonl` — Declares carcinomas (~7402 tok)
- `rest_05.jsonl` (~6533 tok)
- `rest_08.jsonl` (~5648 tok)
- `rest_09.jsonl` (~6222 tok)
- `rest_10.jsonl` — Declares 1 (~7322 tok)
- `rest_11.jsonl` (~7087 tok)
- `rest_12.jsonl` (~7571 tok)
- `rest_13.jsonl` — Declares of (~6056 tok)
- `rest_14.jsonl` — Declares CXCR4 (~7084 tok)
- `rest_15.jsonl` (~6041 tok)

## aiWork/consensus-probe/

- `gate.py` — Masuratoarea de la 10.1 a planului Consensus: 5 perechi, 5 cereri din cota, promptul si modelul de a (~1109 tok)
- `plan_fields.py` — Pentru planul sursei Consensus: campuri goale, forma linkului, anteturi, DOI -> PMID/PMCID prin Euro (~937 tok)
- `probe.py` — Proba Consensus: ce intoarce API-ul pe perechi reale (produs, afectiune) si cat se suprapune cu (~1654 tok)

## aiWork/cost-deepseek/

- `buildlog.py` — Read-only: requests and output tokens of every run the build log followed. (~516 tok)
- `l1_events.py` — Read-only: the per-request token counts level 1 and level 2 wrote to the build log. (~508 tok)
- `l3_probe.py` — Probe asked by the user on 2026-12-19: COUNT level 3 windows, chosen at random over the whole (~2541 tok)
- `l3_tokens.py` — Read-only, no model: the input size of level 3's requests, rebuilt with the level's own functions (~893 tok)
- `runs.py` — Read-only: what the stored runs say about request and token volume per level. (~714 tok)

## aiWork/d10-check/

- `check_variants.py` — Checks the D10 KGE variants of scripts.evaluate_lbd on a random matrix (no database, no GPU). (~694 tok)

## aiWork/d3-check/

- `elo_auc.py` — D3 (L7): does the Elo, or the tribunal's state, rank the useful hypotheses first? (~1594 tok)
- `judge_control.py` — D3 (L7): the judge's control, 1024 against 1024 thinking tokens on the same pairs. (~2169 tok)

## aiWork/d8-check/

- `measure.py` — D8 offline check on published run 159: how many condition edges get a sign and what the new (~1329 tok)

## aiWork/detalii-microorganism/

- `probe.py` — Read-only probe: what the database holds about one microorganism (plan detalii-microorganism). (~1050 tok)
- `probe2.py` — Read-only probe: how level 3 names the microbe nodes, and what an edge of one looks like. (~910 tok)
- `probe3.py` — Read-only probe: microorganism names and aliases that are also a catalog product or condition. (~667 tok)
- `probe4.py` — Read-only probe: figures for the plan (level 9 filter, level 6 attributes, conditions by name). (~854 tok)
- `recognize.py` — Check explicit_details on messages, in the full and the safe scope (no database). (~325 tok)

## aiWork/detalii-substanta/

- `collisions.py` — Read-only probe for the plan "Detalii despre <substanta>": which substance names are also a (~1464 tok)
- `facts_nodes.py` — Read-only probe for the plan "Detalii despre <substanta>": on which nodes of the published facts' (~1209 tok)
- `probe.py` — Read-only probe for the plan "Detalii despre <substanta>": what the database holds about one (~2480 tok)
- `sheet.py` — Prints the sheet "Detalii despre <substanta>" as the chat builds it, for the given names, and the (~808 tok)

## aiWork/duke-cantitati/

- `probe_detalii.py` — Looks at the outliers, the name matching and the activity filter of Dr. Duke's rows. (~1687 tok)
- `probe_duke.py` — Measures what Dr. Duke's archive could give the substances level: catalog coverage by Latin (~2187 tok)

## aiWork/e10b-rules/

- `edit_level_three.py` — One-off edit of scripts/knowledge_level_three.py for E10b (exact replacements, each unique). (~2864 tok)

## aiWork/e11-validate/

- `bench_l4.py` — Bench (no database writes): L4 generation speed on vLLM with n=4, by sampling setting. (~929 tok)
- `decide_aa.py` — One-off edit: L4's main ranking is Adamic-Adar (user's decision, 2026-12-01), not the ranker. (~1491 tok)
- `docs_e11b.py` — One-off edit: document E11b (the learned ranker) in README, AGENTS.md and the plan. (~2332 tok)
- `edit_plan_e9.py` — One-off edit of the multilevel plan: the E9 gate is dropped (user's decision, 2026-12-01). (~616 tok)
- `edit_plan.py` — One-off edit of the multilevel plan: section 6.5 (deterministic validation) and its links. (~2489 tok)
- `gate_validation.py` — Probe (read-only): the 6.5 validation on the E11a gate file and on the whole graph of L1 run 29. (~1083 tok)
- `ranker_iter2.py` — One-off edit: popularity features and hard negatives for the E11b ranker. (~1124 tok)
- `ranker_iter3.py` — One-off edit: back to random negatives (hard ones from the Adamic-Adar top biased the model). (~519 tok)
- `wire_ranker.py` — One-off edit: wire the E11b ranker into scripts/evaluate_lbd.py. (~2549 tok)

## aiWork/e13-check/

- `count_pairs.py` — Read-only count of the connection pairs level 4 could explore (weak_pairs' pool), per product. (~774 tok)
- `heldout_eval.py` — Held-out check of the formula E13 proposed: signals of queries outside the 120, scored in memory. (~1401 tok)
- `make_heldout.py` — Held-out labelled queries for the E13 formula check: topics the 120 queries of (~1544 tok)

## aiWork/e15-kge/

- `aa_review.py` — The Adamic-Adar top of the whole graph with its A-B-C paths, to mark beside the KGE top (~874 tok)
- `agreement.py` — Does Adamic-Adar agreeing with KGE mean a more precise hypothesis? Numpy only, on the lab's (~669 tok)
- `app_checks.py` — Ad-hoc checks of the app's KGE integration (no test files are added to the project): (~1517 tok)
- `app_smoke.py` — Smoke test of the app's KGE path (knowledge_kge + scripts/kge_worker.py in .venv-kge) on the (~882 tok)
- `kge_eval.py` — E15 offline test: does a KGE score (RotatE/ComplEx, PyKEEN in .venv-kge) find the hidden uses (~1984 tok)
- `kge_fast.py` — Runs in .venv-kge (torch only). A small KGE trainer: ComplEx or DistMult, 1-vs-all cross-entropy (~2097 tok)
- `kge_review.py` — The KGE discoveries on the whole graph, explained, for the admin to mark (main .venv). (~1934 tok)
- `kge_train.py` — Runs in .venv-kge (PyKEEN): trains a KGE model on one hidden set's triples and writes the (~770 tok)
- `kge_train2.py` — Runs in .venv-kge (PyKEEN). Trains one KGE configuration on one hidden set and writes the (~1430 tok)
- `lab_eval.py` — Scores KGE configurations on the lab's hidden sets (numpy only). (~1622 tok)
- `mark_review.py` — Writes Claude's marks (useful / trivial / false, with the reason) into a review file. (~390 tok)
- `marks-kge.tsv` (~1123 tok)
- `plan-6.6.md` — ## 6.6 KGE: predicția de legături învățată (E15, reproiectat 2026-12-07, D21) (~2191 tok)
- `prepare_lab.py` — Prepares every hidden set once for the KGE lab (main .venv): the 26 books and the shared pairs (~1224 tok)
- `prompt-implementare-kge.md` — Citește întâi (~2131 tok)

## aiWork/e16-probe/

- `probe.py` — E16 probe (read-only): would a graph signal G move nDCG@10 on the 120 eval queries? (~1672 tok)

## aiWork/e17-gnn/

- `gnn_fast.py` — E17 lab (runs in .venv-kge, torch only): CompGCN-style encoder + the E15 ComplEx decoder. (~2534 tok)

## aiWork/e4a-check/

- `check_build_stop.py` — LevelOneBuild.extract with a stub model and repository: the stop file ends it between requests, (~900 tok)
- `check_web.py` — E4a checks without GPU: pure state/ETA/plan rules, VllmRuntime pause/resume against a mocked (~2891 tok)

## aiWork/e4b-preview/

- `index.html` — E4b preview (~86 tok)
- `main.tsx` — Preview harness for E4b: the real LocalModelsDock + LearningControl with a mocked API. (~1351 tok)
- `vite.config.ts` — Declares frontend (~257 tok)

## aiWork/e4c-measure/

- `compare_samples.py` — Compare two L1 sample review files (aiWork/knowledge-l1-sample/*.md): v1 run 7 vs the v2 sample. (~1219 tok)
- `export_l1.py` — Export the level 1 knowledge of one run to Markdown files, grouped by subject. (~1373 tok)
- `probe_failed.py` — Ask the L1 model again for a few windows that failed in a sample and save the raw answers. (~631 tok)

## aiWork/e5-preview/

- `main.tsx` — Preview harness for E5: the real KnowledgeLevelPanel in a chat bubble, with a mocked API serving (~1026 tok)

## aiWork/e6-check/

- `edit_generation_ui.py` — edit (~775 tok)

## aiWork/e8-check/

- `condition_plans.py.txt` — The products of the chat's top for the condition with their keys (herb:<Romanian name>): the top (~1819 tok)
- `edit_docs.py` — edit (~1217 tok)
- `edit_docs2.py` (~940 tok)
- `edit_inputs.py` — PlanSources: rep (~2075 tok)
- `edit_inputs2.py` — rep, dossier_fragments (~522 tok)
- `edit_intro.py` — edit, build_request, build_request, listed (~901 tok)
- `edit_l2_intro.py` (~405 tok)
- `edit_mention.py` — rep, names_any (~666 tok)
- `edit_texts.py` (~1475 tok)
- `edit_texts2.py` (~906 tok)
- `herb_plans.py.txt` — The positive recommendations the positive ranking kept (the evidence the chat's "View source (~778 tok)
- `herb_plans2.py.txt` — The sentences of the index that name each product key, for the products the library says nothing (~1543 tok)
- `intro_live.py` — Live check of the condition intro: plans, one model request per named condition, the full body. (~660 tok)
- `plan_26_6.md` — ## 26.6 Dosarul afecțiunii, calculat din date (decis și implementat 2026-11-30) (~1244 tok)
- `plan_26_7.md` — ## 26.7 Introducerea afecțiunii și dosarul produsului, fără model (decis și implementat 2026-11-30) (~922 tok)
- `remove_dead.py` — drop_function (~284 tok)
- `render_condition.py` — Read-only: the L2 dossier of one condition as the new code builds it, without the model's intro. (~603 tok)

## aiWork/e8c-check/

- `dry_run.py` — E8c dry run, read-only: the new consolidation (graph cleanup) on the claims of the published RO L1 (~1596 tok)
- `edit_consolidation.py` — One-off edit of knowledge_consolidation.py for E8c (graph cleanup). (~2478 tok)
- `edit_plan.py` — One-off edit of the multilevel plan for E8c. (~3079 tok)
- `edit_plan2.py` — Plan update after migration 050 was applied and L2 failed on the stale positive ranking. (~590 tok)
- `probe_cache.py` — Read-only: the RO L1 windows the cache cannot answer with the new catalog linker (their message's (~396 tok)
- `record_passed.py` — One-off edit: the E8c gate is passed (user's decision, 2026-12-01). (~317 tok)
- `record_verdict.py` — One-off edit: record the user's E8c verdict (review-removed-edges.md, 2026-12-01). (~755 tok)

## aiWork/e9-check/

- `ab_reports.py` — E9 gate: blind A/B comparison on 20 reports (plan 8.1 and 9.3). (~3339 tok)

## aiWork/e9-check/xmind/

- `add_topics.py` — E9: add the knowledge-at-answer-time topics to two XMind 8 diagrams (content.xml only). (~1387 tok)

## aiWork/ema-probe/

- `e2e.py` — The study check end to end with EMA as its only source (plan 2026-12-22, F3): the real catalog, (~1245 tok)
- `probe.py` — F1 probe of the EMA plan (2026-12-22): matching over the catalog, a sample of monographs read (~2306 tok)

## aiWork/emb4b/

- `bench_tokens.py` — Throughput of the vllm-embed-4b server on a fixed slice of the RO windows. (~590 tok)
- `bootstrap.py` — Paired bootstrap of per-query nDCG@10 between models in data/compare.json. (~392 tok)
- `compare.py` — Compare retrieval with the production 0.6B vectors and with Qwen3-Embedding-4B on the 120 (~1971 tok)
- `dump.py` — Dump the RO chunks, their production 0.6B vectors and their embedding windows (read-only). (~599 tok)
- `embed4b.py` — Embed the dumped windows and the 120 eval queries with Qwen3-Embedding-4B on the vllm-embed-4b (~701 tok)
- `latency.py` — Latency of one query embedding on the vllm-embed-4b server: the 120 eval queries, one request (~588 tok)
- `ollama_queries.py` — Query embeddings through Ollama (qwen3-embedding:4b-q8_0) for the 120 eval queries: one request (~756 tok)
- `phase0.sh` — Phase 0 of aiPlans/2026-11-24-qwen3-embedding-4b.md: for each --gpu-memory-utilization, the (~509 tok)
- `run_rest.sh` — Sequential: (1) 4B with bf16 weights + fp8 KV cache over all windows -> *_bf16.npy, (~544 tok)
- `scan_sql.py` — Time the exact cosine scan of ai/search.py at 1024 and 2560 dimensions, on TEMP tables with the (~831 tok)

## aiWork/etapa2/

- `edit_texts.py` — Stage 2 of the legal plan: text keys in both catalogs (one-off, run once). (~4098 tok)

## aiWork/export-graf/

- `layout.mjs` — Timing probe for the plan "Exporta graf" (2026-12-22): the force layout of the whole facts graph in (~867 tok)
- `probe.py` — Read-only probe for the plan "Exporta graf" (2026-12-22): the size of the published facts graph, (~2130 tok)
- `render.mjs` — Sample pictures of "Exporta graf" made by the page's own code, from the JSON that the backend (~830 tok)

## aiWork/f6-gate/

- `measure.py` — F6 gate (plan 2026-12-08, 8.3): does the level-5 questions signal H help the search? (~774 tok)
- `read20.py` — F6 gate, step 2: 20 labelled queries read with and without H (current formula vs +0.5*H). (~863 tok)

## aiWork/fagi-tinta/

- `build_sql.py` — Builds migration 103 (plan 2026-12-18-bacteriofagi-si-bacteriile-tinta.md, G1) from (~2283 tok)

## aiWork/formula-antibacteriana/

- `check_berberine.py` — Check 2026-12-19: where berberine's 107 bacteria of the formula come from (read only). (~746 tok)
- `check_substances.py` — Check 2026-12-19: the formula per substance on the published data, as the chat words it. (~689 tok)
- `probe_antiinflammatory.py` — Probe 2026-12-19: what level 8 holds about the anti-inflammatory activity (read only), to see (~692 tok)
- `probe_balance.py` — Probe 2026-12-19: how even a full cover can be with k substances (read only). (~1027 tok)
- `probe_condition_targets.py` — Probe 2026-12-19: the catalog conditions an anticancer or anti-inflammatory formula could cover, (~1030 tok)
- `probe_duke.py` — Probe 2026-12-19: what Dr. Duke could give the formula (read only). Argument: the Duke archive. (~1730 tok)
- `probe_mic.py` — Probe 2026-12-19: which laboratory concentrations exist for the formula's substances (read only). (~1031 tok)
- `probe_split.py` — Probe 2026-12-19: the split of the microbes when the higher score decides first (read only). (~417 tok)
- `probe_substances.py` — Probe 2026-12-19: the formula counted per substance instead of per product (read only). (~1266 tok)
- `probe.py` — Read-only probe for the plan "Cerceteaza formula antibacteriana": what levels 8 and 9 hold for (~1722 tok)
- `probe2.py` — Read-only probe 2: the formula with K best substances per bacterium and the product holding most (~1062 tok)
- `probe3.py` — Read-only probe 3: the three kinds (bacteria, fungi, viruses) in the published level 9, the (~1449 tok)

## aiWork/formule-afectiuni/

- `build_sql.py` — Writes migration 107 from the reviewed target list (targets.json, made by targets.py write). (~2572 tok)
- `check_articles.py` — C7: the leading PubMed article of a sample of kept substance-condition pairs, to judge by eye, (~768 tok)
- `check_formula.py` — Check without a level run: the two probe answers (C0) are written as the pass per condition of (~2058 tok)
- `check_run.py` — After a level 9 run with the pass per condition: its counters, what the model answered per (~1351 tok)
- `probe_c0.py` — C0 of plan 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md: two requests to the level 9 (~1300 tok)
- `probe_salicilat.py` — Why methyl salicylate is not in the anti-inflammatory formula: what levels 8 and 9 hold about it. (~1063 tok)
- `targets.py` — C1: the catalog conditions the two formulas cover, chosen by their English name and by the rules (~2342 tok)
- `try_migration.py` — Try every migration, the new 107 included, on a throwaway database, then drop it. (~375 tok)

## aiWork/fx-review/

- `overfit.py` — Read-only, offline check of the f(x) selection rule on the signals cached on 2026-12-06 (~2426 tok)
- `verify_cv.py` — Check of the cross-validated choice as implemented (search_formula_learning._choose and (~1104 tok)

## aiWork/graf-legaturi/

- `dreams.py` — Read-only probe (2026-12-22): what the published dreams run holds - item kinds, attributes, how (~469 tok)
- `origins.py` — Read-only probe (2026-12-22): where the chain links of the published links run that are no edge of (~526 tok)
- `probe.py` — Read-only probe for the plan "Vizualizare graf" of the links level (2026-12-22): what the published (~2476 tok)
- `sample.py` — Read-only check of the links' graph data (2026-12-22): the answers of the two readers against the (~764 tok)
- `timing.py` — Read-only timing for the plan "Vizualizare graf" of the links level (2026-12-22): how long the (~601 tok)

## aiWork/gripa-studii/labels/

- `labels_00.json` (~85 tok)
- `labels_01.json` (~77 tok)
- `labels_02.json` (~86 tok)
- `labels_03.json` (~86 tok)
- `labels_04.json` (~90 tok)
- `labels_05.json` (~96 tok)
- `labels_06.json` (~93 tok)
- `labels_07.json` (~95 tok)
- `labels_08.json` (~97 tok)
- `labels_09.json` (~95 tok)
- `labels_10.json` (~80 tok)
- `labels_11.json` (~94 tok)
- `labels_12.json` (~79 tok)
- `labels_13.json` (~92 tok)
- `labels_14.json` (~94 tok)
- `labels_15.json` (~94 tok)
- `labels_16.json` (~94 tok)
- `labels_17.json` (~82 tok)
- `labels_18.json` (~92 tok)
- `labels_19.json` (~82 tok)

## aiWork/hypothesis-studies/

- `check2.py` — A doua verificare, mai stricta, pe studiile numarate in proba (probe.json). Nu scrie nimic. (~1823 tok)
- `check35.py` — Cele 15 studii din proba, judecate de llamacpp-qwen3.6:35b-a3b fara reasoning, in doua feluri: (~1613 tok)
- `probe.py` — Proba P2 (plan 2026-12-26): studiile pentru 40 de ipoteze publicate, prin coada reala. (~1298 tok)

## aiWork/hypothesis-writers/

- `ask35.py` — Faza 2: aceleasi cereri de scriere (capture.jsonl) puse lui llamacpp-qwen3.6:35b-a3b cu reasoning. (~1254 tok)
- `capture.py` — Faza 1: o rulare --sample de conexiuni cu modelul curent (vllm-qwen3.5:4b), care inregistreaza (~513 tok)

## aiWork/ingest/

- `api_probe.py` — Route checks on the sandbox app: access, admission refusals, chunks, a 380 MB upload and memory. (~1363 tok)
- `diagram.py` — architecture/source-ingestion.drawio, and the vllm-translate facts of local-ai-models.drawio. (~2815 tok)
- `docs.py` — Documentation edits for plan 2026-12-14, applied once. (~3056 tok)
- `serve.py` — The app with the real ingestion and a read-only learning state, everything else faked; port 18760. (~720 tok)
- `sources.css` — Styles: 42 rules (~1268 tok)

## aiWork/knowledge-l1-e3-check/

- `check_e3.py` — E3 offline check: pure L1 functions + every repository write, on the real schema, rolled back. (~3257 tok)

## aiWork/knowledge-l1-pilot/

- `l1_pilot.py` — E0 pilot (plan 2026-11-27, phase 0): L1 extraction on ~200 RO fragments with three local models. (~8661 tok)

## aiWork/knowledge-l2-free/

- `pilot.py` — E8b pilot: the grouping of the free L1 facts (plan 26.8), measured on the published RO level 1. (~1308 tok)

## aiWork/knowledge-l2-sample/

- `condition_dossier.py` — Builds the level-2 dossier of one condition (no writes to the knowledge runs) as JSON and text. (~1346 tok)
- `free_dossier.py` — Builds free level-2 dossiers (no writes to the knowledge runs) as JSON and text. (~953 tok)

## aiWork/knowledge-l3-pilot/

- `pilot_alt.py` — E10 pilot, alternatives to HDBSCAN: K-Means and agglomerative clustering on the dossier vectors. (~1462 tok)
- `pilot_final.py` — E10 pilot, final: the production grouping (knowledge_themes.group_dossiers, catch-all themes (~1709 tok)
- `pilot_links.py` — E10 pilot, the link profile as the representation: a dossier is the TF-IDF of the entities it (~2018 tok)
- `pilot_reembed.py` — E10 pilot, uniform texts: each dossier embedded again (vllm-embed, the index model) from a short (~2161 tok)
- `pilot.py` — E10 pilot: the grouping of the published RO level 2 dossiers into themes (plan 5.3, step 0). (~3144 tok)
- `vector_variants.py` — Which text should a condition dossier's vector (L2) be made from? Four variants, measured on the (~3106 tok)

## aiWork/l0/

- `analyze.py` — Read-only L0 quality probes over the exported index (aiWork/l0/*.jsonl). (~1859 tok)
- `herbs.py` — Read-only probe: inflected herb names and herb-condition pairs resting on huge R1 fragments. (~746 tok)

## aiWork/l1-diagram/

- `gen.py` — v, e, side, step (~3198 tok)

## aiWork/l1-gemma-vs-qwen/

- `bench.py` — Read-only comparison of the level-1 classifier: Ollama qwen3.5:9b vs vLLM gemma4-e2b. (~2231 tok)

## aiWork/l1-referinta/

- `lume.py` — Shared by sample.py and evaluare.py: the current index, the current code and a local answer cache. (~1738 tok)
- `note-1.tsv` (~708 tok)
- `note-2.tsv` (~731 tok)
- `note-3.tsv` (~686 tok)
- `note-4.tsv` (~721 tok)
- `publicat.py` — The published Romanian generation on the fixed set (plan 2026-12-11, F8). Read-only. (~687 tok)
- `README.md` — Project documentation (~416 tok)
- `sample.py` — Build the fixed L1 evaluation set (plan 2026-12-11, F1). (~1467 tok)

## aiWork/l1-review/

- `judgments.md` — L1 review 2026-12-11: my judgments of review.md (active RO run b9b20e16) (~487 tok)

## aiWork/l2-diagram/

- `docs.py` — edit (~471 tok)
- `gen.py` — v, e, side, step (~3179 tok)

## aiWork/l2-referinta/

- `build_sets.py` — F0 (plan 2026-12-11): write the hand-curated sets B (toxic sentinels) and C (foods), read-only. (~997 tok)
- `export.py` — F0 (plan 2026-12-11): export what the evaluation set is built from, read-only. (~841 tok)
- `keys_a.txt` — Set A keys (plan 2026-12-11, F0), one per source message, by row index of source_messages.tsv. (~2092 tok)
- `measure.py` — F0 (plan 2026-12-11): the three deterministic measures of a file of level 2 answers. (~1298 tok)
- `probe_vllm.py` — F4 (plan 2026-12-11): a vLLM candidate with thinking on the evaluation set, 24 requests at a (~1050 tok)
- `probe.py` — Level 2 probes on the evaluation set (plan 2026-12-11, F3-F5); no database writes. (~2077 tok)
- `rate.py` — Write the hand verdicts into a sample file: rate.py <sample.tsv> <verdicts.txt>. (~340 tok)
- `sample.py` — Draw 100 random messages of a file of level 2 answers (or of the cache behind the published (~770 tok)
- `translate_probe.py` — F3.2 (plan 2026-12-11): translate English answers into Romanian with TranslateGemma, each (~1214 tok)
- `verify_probe.py` — F5 (plan 2026-12-11): a second local model judges every message of a file of answers. (~1682 tok)
- `verify_system.md` — Check the safety messages of one natural product (~296 tok)

## aiWork/l2-work/

- `backfill_identity.py` — One-off (plan 2026-12-11, F1): write identity_hash for the products of the active level 2 (~885 tok)
- `probe_f1_readers.py` — F1 check on the throwaway database (DATABASE_URL must point to it): per-product validity. (~1037 tok)
- `probe_f2_run.py` — F2 check on the throwaway database (L2_PROBE_URL): a run from cached answers only. (~1668 tok)

## aiWork/l3-diagram/

- `docs.py` — edit (~491 tok)
- `gen.py` — v, e, side, step (~3300 tok)

## aiWork/l3-mtp/

- `mtp_bench.py` — Test MTP (decodare speculativa) pe vllm-qwen35, cu ferestre reale ale nivelului 3. (~3716 tok)

## aiWork/l3-referinta/

- `e2e_db.py` — End-to-end check of F1-F3 on a throwaway database: no GPU, no model, nothing of the real one. (~1709 tok)
- `f1_edit.py` — Applies phase F1 (plan 2026-12-10) to knowledge_facts.py and build_knowledge.py of the worktree. (~7198 tok)
- `f1_fix.py` — F1.2 after the sample: only the heading rule stays; the word matching goes back; the second chance (~1338 tok)
- `f2_docs.py` — README and AGENTS for phases F1 and F2 (plan 2026-12-10). (~2494 tok)
- `f2_edit.py` — Applies phase F2 (plan 2026-12-10) to the worktree. (~11448 tok)
- `f3_edit.py` — Applies phase F3 (plan 2026-12-10): prompt version 4. (~3129 tok)
- `graph.py` — F2 gate figures offline: the replayed claims consolidated by the new code, in memory. (~1443 tok)
- `knowledge_facts_system.md` (~1793 tok)
- `measure.py` — Read-only figures of one level-3 run (plan 2026-12-10, F0): the funnel of 1.1, the problems of (~1583 tok)
- `probe.py` — F3 probe (plan 2026-12-10): the level-3 extraction of the code on PYTHONPATH on a fixed sample of (~1623 tok)
- `rate_run102.py` — The ratings of the 450-edge sample of run 102, judged by hand on 2026-12-11 like those of run 52 (~1060 tok)
- `rate_run52.py` — F0.2: the ratings of the 500-edge sample of run 52, read and judged by hand on 2026-12-11. (~601 tok)
- `replay.py` — Offline replay of level 3 from the cache (plan 2026-12-10): the new local rules against the old (~2481 tok)
- `variants.py` — F1.2: what each part of the stricter support rule rejects on its own (cache replay, read-only). (~1239 tok)

## aiWork/l3-work/src/backend/resources/

- `knowledge_property_vocabulary.ro.txt` — The properties a level-3 `property` edge may point to (plan 2026-12-10, D5), one per line, without (~766 tok)

## aiWork/l3-work/src/scripts/

- `knowledge_property_vocabulary.py` — The candidates for the reviewed property vocabulary of level 3 (plan 2026-12-10, D5); read-only. (~988 tok)

## aiWork/l4-referinta/

- `esantion.py` — F0 of plan L4: a fixed sample of run 104 (30 conditions with an introduction, 30 products, 30 (~439 tok)
- `grupare.py` — F6 of plan L4: the free facts' grouping constants, on the published RO level 3 (read-only, CPU). (~1161 tok)
- `marja.py` — D14 of the review 2026-12-15: the margin between the first and the second routed condition. (~991 tok)
- `masura.py` — Read-only: the numbers of plan L4's table 1.1, for a stored level 4 run or for the plans the code (~3009 tok)
- `README.md` — Project documentation (~377 tok)
- `rutare.py` — F7 of plan L4: which text a condition dossier's vector is made of, measured on rutare.tsv. (~1500 tok)
- `rutare.tsv` (~1199 tok)
- `suprapunere.py` — D14 of the review 2026-12-15: how much of a dossier sentence its cited facts cover. (~1152 tok)

## aiWork/l4-review/

- `profile_prepare.py` — Read-only timing of the level 4 preparation (dossier_plans + the free grouping), step by step. (~1176 tok)
- `rank_signals.py` — Read-only: what level 4's "conditions only" search returns with and without the level-7 questions (~624 tok)
- `sentence_checks.py` — Read-only: how well the kept summary sentences of the active level 4 run rest on the facts they cite (~1234 tok)
- `show_dossiers.py` — Read-only: prints the text of chosen level 4 dossiers of the active run, and summary samples. (~715 tok)

## aiWork/l5-pilot/

- `common.py` — F0 pilot of level 5 (plan aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md): shared helpers. (~633 tok)
- `dream_v2.py` — F0 v2, step 0b (plan D8): the dreams of the kept cells again (T 1.0 with and without thinking, (~1225 tok)
- `generate.py` — F0 step 2: the dreams (free text, high temperature, min_p) and their structuring (temperature 0, (~4234 tok)
- `judge_model.py` — F0 v3b (plan D9): a model judge (qwen3.5-4b via vLLM, thinking on, temperature 0) over the v3 (~1440 tok)
- `prepare.py` — F0 step 1: read the published L1-L4, validate the L1 edges as level 4 does, cache what the tribunal (~3948 tok)
- `RAPORT-F0.md` — L5, etapa F0 (pilotul) - raport, 2026-12-08 (~1457 tok)
- `recheck.py` — F0 step 2b: the deterministic checks of plan 5.3 again, offline, with the catalog names matched (~1364 tok)
- `structure_v2.py` — F0 v2, step 1 (plan D8): the dreams of the kept cells (T 1.0 with and without thinking, T 1.3 with (~2240 tok)
- `tribunal_v2.py` — F0 v2, step 2 (plan D8): the tribunal on out/structured_v2.jsonl. (~4712 tok)
- `tribunal.py` — F0 step 3: the tribunal on the structured dreams (plan 5.4): T1 anchoring of every link on a (~6321 tok)

## aiWork/l5-pilot/prompts/

- `dream_v2.md` (~325 tok)
- `dream.md` (~294 tok)
- `judge.md` (~461 tok)
- `structure_v2.md` (~615 tok)
- `structure.md` (~388 tok)

## aiWork/l5-referinta/

- `note_f7.py` — F7: scrie notele run-ului 141 si trece rezultatele in plan si README (rulat o singura data). (~1199 tok)

## aiWork/l6-confirmations-speed/

- `compare.py` — L6 step 5, the confirmations of each pair in the windows of level 0 (check 6): the new reading (~832 tok)

## aiWork/l6-research-speed/

- `compare.py` — L6 step 5, the research in the sources: the passages found by the new name search (TokenIndex, (~1269 tok)

## aiWork/l6-windows-speed/

- `compare.py` — L6 step 1: the windows found by the new name search (TokenIndex, each section path once) against (~1027 tok)

## aiWork/l9-microbi/

- `probe_reverse.py` — Second probe for the L9 plan (2026-12-18): the opposite direction. 40 microorganisms of the catalog (~1807 tok)
- `probe.py` — Probe for the L9 plan (2026-12-18): 40 substances of the published L8 run are sent to the L8 model (~2727 tok)

## aiWork/l9-pubchem/

- `measure.py` — P0 of the plan 2026-12-19-l9-din-pubchem.md: what PubChem holds for ALL level 8 substances (read onl (~6581 tok)
- `probe_pubchem.py` — Probe 2026-12-19: what PubChem holds about the level 8 substances (read only). (~4854 tok)

## aiWork/l9-pubmed/

- `check_evidence.py` — Check 2026-12-19: the evidence code on real pairs, without starting a level. (~1353 tok)
- `check_full.py` — P7 of the plan: the figures of the first full level 9 run with the evidence phase. (~1539 tok)
- `check_run.py` — Check after a level 9 run with the evidence phase: what the gate kept and dropped, what the (~1297 tok)
- `probe_context_detail.py` — Probe: what the antimicrobial context terms change, in detail. For the 49 kept pairs of run 182: (~830 tok)
- `probe_context.py` — Probe: would antimicrobial context terms in the pair search drop the off-topic articles? (~711 tok)
- `probe_pubmed.py` — Probe 2026-12-19: what PubMed says about the level 9 pairs, and what it finds alone (read only). (~4188 tok)
- `try_migration.py` — Try every migration, the new 106 included, on a throwaway database, then drop it. (~512 tok)

## aiWork/lang-quality/

- `build_cases.py` — Paired RO/EN evidence sets: the RO search's best fragments whose EN translation is one aligned chunk (~1773 tok)
- `compare.py` — Five pipelines, the same 30 cases, paired comparisons (metrics from metrics.py). (~1306 tok)
- `grammar_manual.md` — Manual grammar review (Claude), 30 random non-nutrition items per language (~355 tok)
- `metrics.py` — Language-quality and synthesis metrics of the RO/EN reports, paired per case (EN - RO). (~4594 tok)
- `run_reports.py` — Generate the app's report for every case in RO and in EN with vllm-qwen3.5:4b. (~1101 tok)
- `translate_reports.py` — Translate EN reports into Romanian with the local TranslateGemma server (vllm-translate). (~994 tok)

## aiWork/learning-table-preview/

- `index.html` — Learning table preview (~89 tok)
- `main.tsx` — Preview of the real LearningPanel (levels L0-L8 and f(x)) with a mocked API. (~887 tok)

## aiWork/llamacpp-f0/

- `budget.py` — F0: does llama-server honour a thinking budget sent with one request? (~356 tok)
- `cors.ps1` — What each --cors-origins value answers, on a llama-server without a model (router mode, no GPU). (~440 tok)
- `d5.py` — F0, decision D5: do the chat's RAM models fit beside llama-server? Starts its own Ollama. (~871 tok)
- `final.py` — Start llama-server with the host agent's own command, check one request, stop it. (~703 tok)
- `probe.py` — F0: the gastritis report of 2026-12-13 (24 fragments, L4 dossier) with the app's client. (~1015 tok)
- `quality.py` — The automatic metric of aiWork/qwen9b-vs-4b/analyze.py for one probe and the earlier 4B run. (~485 tok)
- `run_probes.py` — F0 step 5: probes A-F of the plan, one server at a time, started with the agent's command. (~2060 tok)
- `server.py` — F0: start llama-server as the host agent would (no window), wait for /health, note the memory. (~1187 tok)
- `speed.py` — F0: tokens per second on real Romanian report text, with the server's own timings. (~746 tok)
- `variants.py` — F0 step 4, the rest: --n-cpu-moe against --fit, an f16 KV cache against q8_0. (~1212 tok)

## aiWork/memory-eval/

- `expected.md` (~524 tok)
- `questions.md` (~440 tok)

## aiWork/methods-probe/

- `check_plan.py` — Check the consolidated plan: removed lines vs the backup, and dangling section references. (~432 tok)
- `drop_a7.py` — ren (~296 tok)
- `move_l2.py` — Move the current L2 dossier specification out of the stage reports (14.16.x) into 3.7. (~533 tok)
- `multi_replace.py` — Apply exact replacements from a UTF-8 spec file. (~190 tok)
- `replace_region.py` — Replace a region of a UTF-8 file: from START (inclusive) to END (inclusive) with NEW. (~254 tok)
- `simplify.py` — Reassemble the multilevel plan into a flat layout and remap section references. (~2342 tok)
- `spec1.txt` (~3418 tok)
- `spec10.txt` (~864 tok)
- `spec2.txt` (~1039 tok)
- `spec3.txt` (~2611 tok)
- `spec4.txt` (~2242 tok)
- `spec5.txt` (~3385 tok)
- `spec6.txt` (~3880 tok)
- `spec7.txt` (~1258 tok)
- `spec8.txt` (~137 tok)
- `spec9.txt` (~1674 tok)
- `swap55.py` (~101 tok)

## aiWork/microbi-l3/

- `measure.py` — Read-only measurement of plan 2026-12-18 (microbe catalog in the level 3 graph) on run 161. (~1597 tok)

## aiWork/ncbi-probe/

- `fulltext.py` — F1 measurement of plan 2026-12-10 (3.4): PubMed articles with a PMCID that Europe PMC gives no (~796 tok)
- `pipeline.py` — Plan 2026-12-10 end to end on a throwaway database: upgrade 068 -> 069 with data in it, the two (~1934 tok)

## aiWork/note-activitati/

- `costs.py` — Read-only: what the last runs of the substances and the microbes cost and how long they took, and (~494 tok)
- `grades.py` — Read-only: three ways to turn the published pairs into one effect per substance and activity, each (~1596 tok)
- `probe.py` — Read-only probe for the plan 2026-12-21 (a grade beside every activity of the substances' top): (~1543 tok)
- `verify.py` — Read-only: the grades the code gives against the plan's table (column D of 2.3) and the first rows o (~878 tok)

## aiWork/ocr-bench/

- `results.md` — Faza 0: benchmark OCR, rezultate (2026-11-27) (~2807 tok)

## aiWork/ocr-impl/

- `pipeline_ab.py` — A/B: the extractor with PaddleOCR read sequentially (A) or on its background thread (B). (~364 tok)
- `pipeline_overhead.py` — Pipelining gain measured independently of GPU speed: wall time minus PaddleOCR worker time. (~612 tok)

## aiWork/ollama-removal/

- `f1.py` — F1: the three moved models on llama-server against what Ollama answered (ref.py). (~2629 tok)
- `messages.py` — The messages Ollama and llama-server answer in F0 and F1 of the Ollama removal plan. (~857 tok)
- `ref.py` — F0: what Ollama answers today, saved before the three models leave it. Read-only. (~1990 tok)
- `report.py` — F1: the gastritis report of 2026-12-13 (24 fragments, L4 dossier) with the app's llama.cpp client. (~923 tok)
- `speed_long.py` — Qwen4 speed on a request as long as a report batch, with the GPU memory the server takes. (~1488 tok)
- `speed.py` — F1: how fast one llama-server setting reads and writes, on one short request. (~642 tok)

## aiWork/phenol-lucru/

- `probe_ema_cantitati.py` — Checks whether EMA's herbal monographs state how much of an active substance a plant holds. (~658 tok)
- `probe_phenol.py` — Measures what Phenol-Explorer could give the catalog's foods and oils: how many products match (~1650 tok)
- `probe_potrivire.py` — How Phenol-Explorer's polyphenols line up with the substances the level already holds: (~1157 tok)
- `probe_reuniune.py` — Cate produse acopera fiecare sursa si cate adauga Phenol-Explorer peste Dr. Duke. (~1335 tok)

## aiWork/prompt-lang/

- `compare.py` — Compare two L1 sample review files (same fragments): `compare.py ro.md en.md`. (~849 tok)
- `run_sample.py` — L1 sample (RO fragments) with the Romanian system prompt or the English one asking for Romanian (~320 tok)

## aiWork/reading/

- `apply_text.py` — The new wording of the study notice, applied only when no learning level runs. (~766 tok)
- `make_animation.py` — Animated WebP of the doctor turning a page: one still figure, a drawn leaf, a morphed hand. (~2030 tok)
- `make_clip.py` — The writing scene's video, from the screen recording of the Kling clip (kling.mp4). (~4526 tok)
- `make_desk.py` — The writing scene's two pictures: the desk without the writing hand, and that hand cut out. (~1094 tok)
- `make_flip.py` — The page turn without flicker: every moving pixel comes from one picture. (~1750 tok)
- `make_hand.py` — The doctor turning a page by hand, from three pictures on a blue screen. (~3644 tok)
- `make_page.py` — The doctor's page turn from one picture on a blue screen. (~3100 tok)
- `make_turn.py` — The doctor turns a page: still figure and book, the arm swinging from the elbow, a paper leaf. (~3768 tok)

## aiWork/renumber/

- `hashes.py` — Every learning level's prompt hash and the facts' consolidation version, as the code computes (~846 tok)

## aiWork/srcmsg/

- `data.py` — Working list of the source safety messages (plan 2026-12-09): targets, type, RO text, EN text. (~12916 tok)

## aiWork/study-check/

- `list_urls.py` — Rebuild, without any network request, the Europe PMC URLs the probes sent. (~1099 tok)
- `probe_admin.py` — The admin cache routes over a throwaway database. Argument: its URL. (~806 tok)
- `probe_cache.py` — Count what a study check asks Europe PMC and the model, over a throwaway database. (~990 tok)
- `probe_job.py` — A real report job with a synthetic report text: real study check, GPU switch and PDF. (~1432 tok)
- `probe_pdf2.py` — Render a synthetic report with studies, to look at the product line and the bibliography. (~572 tok)
- `probe_sort.py` — Update the README's sorting paragraph and show the order the PDF and the chat use. (~894 tok)

## aiWork/substante-80/

- `filtru.py` — Read only: substances that reach 80% of the essential oil of at least one product. (~446 tok)

## aiWork/surse-dovada/

- `probe_sources.py` — One real search per source for two pairs, to see that the new lookups parse: names only. (~252 tok)
- `runs.py` — Read-only: the learning runs that are running or paused, and the evidence tables' state. (~257 tok)
- `try_migration.py` — Try migration 116 on a throwaway database: every earlier migration, old rows, then 116 and the (~1187 tok)

## aiWork/top-substante-categorii/

- `probe.py` — Read-only probe for the plan 2026-12-21 (the top of the active substances asked per product (~1143 tok)

## aiWork/translate-baseline/

- `baseline.py` — Throwaway: what the EN index sees of what the RO index sees, on the corpus as it is today. (~1777 tok)

## aiWork/translate-en-ro/

- `common.py` — Throwaway (2026-12-11): shared pieces of the EN->RO translation comparison. (~467 tok)
- `compare3.py` — Throwaway: TranslateGemma, MiLMMT and Hy-MT3 on one lot (names, digits, shape). (~1216 tok)
- `evaluate.py` — Throwaway: compare the EN->RO translations of the sample (digits, product names, shape). (~953 tok)
- `prepare.py` — Throwaway: pick three stretches of the English book and cut them into translation segments. (~721 tok)
- `run_hy.py` — Throwaway: translate the lot EN->RO with Hy-MT3 (chat endpoint), in four ways. (~1537 tok)
- `run.py` — Throwaway: translate the sample EN->RO with one server, raw and with the product-name ladder. (~1082 tok)

## aiWork/translate-test/

- `combo.py` — Throwaway: substitution first, mask only where the model did not keep a name. (~1623 tok)
- `deny.txt` (~138 tok)
- `evaluate.py` — Throwaway: compare the translation variants of the test with the Romanian sources. (~1744 tok)
- `prepare.py` — Throwaway: build the sources of the translation test. (~2711 tok)
- `sample.txt` (~129 tok)

## aiWork/translate/out/

- `f001_001.txt` — Herbal Antivirals (~3877 tok)
- `f001_002.txt` — Declares of (~3949 tok)
- `f001_003.txt` (~3844 tok)
- `f001_004.txt` — Declares of (~3798 tok)
- `f001_005.txt` — Declares 1 (~3956 tok)
- `f001_006.txt` (~3925 tok)
- `f001_007.txt` — Declares to (~3858 tok)
- `f001_008.txt` — Declares begins (~3820 tok)
- `f001_009.txt` — Declares of (~3903 tok)
- `f001_010.txt` — Declares of (~3953 tok)
- `f001_011.txt` — ### Cytokine/chemokine cascade (~3853 tok)
- `f001_013.txt` — Declares declines (~3837 tok)
- `f001_014.txt` — Declares is (~3845 tok)
- `f001_015.txt` — ## Dengue fever virus (~3969 tok)
- `f001_016.txt` — Declares lowered (~3822 tok)
- `f001_017.txt` (~3796 tok)
- `f001_019.txt` — Declares in (~3904 tok)
- `f001_020.txt` (~3741 tok)
- `f001_021.txt` — Declares of (~3820 tok)
- `f001_022.txt` — Declares 2 (~3816 tok)
- `f001_023.txt` — Declares of (~3840 tok)
- `f001_024.txt` — Declares 3 (~3713 tok)
- `f001_025.txt` — ## Parts used (~3829 tok)
- `f001_026.txt` — ### Other uses (~3890 tok)
- `f001_027.txt` — ## Isatis (woad) (~3809 tok)
- `f001_028.txt` — ### Effective against (~3826 tok)
- `f001_029.txt` — Declares of (~3771 tok)
- `f001_031.txt` — Declares of (~3850 tok)
- `f001_032.txt` — Declares was (~3779 tok)
- `f001_033.txt` — ## Interactions with other plants or drugs (~3863 tok)
- `f001_034.txt` (~3819 tok)
- `f001_035.txt` — ## Parts used (~3800 tok)
- `f001_037.txt` — ## Parts used (~3792 tok)
- `f001_038.txt` — Declares of (~3951 tok)
- `f001_039.txt` (~3826 tok)
- `f001_040.txt` — ## Traditional uses of Cordyceps (~3870 tok)
- `f001_041.txt` — Declares and (~3758 tok)
- `f001_042.txt` — ### Effective against (~3767 tok)
- `f001_043.txt` — Declares of (~3713 tok)
- `f001_044.txt` — Declares of (~3671 tok)
- `f001_045.txt` — ## Formulas for combined tinctures (~3775 tok)
- `f001_046.txt` (~393 tok)
- `f002_001.txt` — ## Stroke (~4384 tok)
- `f002_002.txt` (~4115 tok)
- `f002_004.txt` — Declares of (~4190 tok)
- `f002_005.txt` — ## Secondary amenorrhea (~4390 tok)
- `f002_006.txt` (~4619 tok)
- `f002_010.txt` — Declares disorders (~4181 tok)
- `f002_011.txt` — Declares of (~3131 tok)
- `f003_001.txt` — THE 5 BIOLOGICAL LAWS (~3894 tok)
- `f003_002.txt` — # THE BODY HEALS ITSELF (~3738 tok)
- `f004_001.txt` — THE FUNDAMENTAL FUNCTIONS OF THE HUMAN BODY (~4234 tok)
- `f004_004.txt` — ## The motor (kinesthetic) analyzer (~1297 tok)
- `f005_001.txt` — THE MUSCULAR SYSTEM (~4225 tok)
- `f005_002.txt` — Declares relax (~4453 tok)
- `f005_003.txt` — ### The colon (~4095 tok)
- `f005_004.txt` (~3929 tok)
- `f006_001.txt` — THE ENDOCRINE SYSTEM (~4356 tok)
- `f006_003.txt` — ## Constituents of urine (~4402 tok)
- `f006_004.txt` — PROTIDES (PROTEINS) (~4156 tok)
- `f006_005.txt` — ## Digestion and absorption of lipids (~4111 tok)
- `f007_001.txt` — # LESSON 1 (~3187 tok)
- `f008_001.txt` — # LESSON 2 IRIDOLOGY (~2866 tok)
- `f009_001.txt` — # LESSON 3 - A LOOK AT THE EYE (~2157 tok)
- `f011_001.txt` — # LESSON 5 (~2105 tok)
- `f012_001.txt` — # LESSON 6 – More iris signs (~1927 tok)
- `f013_001.txt` (~1001 tok)
- `f014_001.txt` — Declares of (~1783 tok)
- `f015_001.txt` — # LESSON 9 (~3285 tok)
- `f016_001.txt` — # LESSON 10 (~2330 tok)
- `f017_001.txt` — COURSE 1 (~2849 tok)
- `f018_001.txt` — LESSON TEN (~2226 tok)
- `f019_001.txt` — COURSE 2 (~3830 tok)
- `f019_002.txt` (~645 tok)
- `f020_001.txt` — COURSE 3 (~3836 tok)
- `f020_002.txt` — ## Sage (Salvia officinalis) (~500 tok)
- `f021_001.txt` — Course 4 herbalism (~3670 tok)
- `f021_002.txt` (~120 tok)
- `f022_001.txt` — Course 5 (~3770 tok)
- `f022_002.txt` — ## Parsley PIERT (Alchemilla arvensis), also called gravel or Colicwort (~551 tok)
- `f023_001.txt` — Course 6 (~3012 tok)
- `f024_001.txt` — Course 7 herbalism (~3652 tok)
- `f024_002.txt` — ## Eucalyptus (~1681 tok)
- `f025_001.txt` — Course 8 herbalism (~3663 tok)
- `f026_001.txt` — Course 9 (~1970 tok)
- `f027_001.txt` — # Cooling herbs (~3670 tok)
- `f027_002.txt` — ## Impatiens (~379 tok)
- `f028_001.txt` — Test 1 herbalism (~632 tok)
- `f029_001.txt` — Final test basic herbalism (~1204 tok)
- `f030_001.txt` — Test 2 herbalism (~617 tok)
- `f031_001.txt` — Test 3 herbalism (~587 tok)
- `f032_001.txt` — Test 4 (~735 tok)
- `f033_001.txt` — Test 5 herbalism (~679 tok)
- `f034_001.txt` — Test 6 (~595 tok)
- `f035_001.txt` — Course test 7 herbalism (~623 tok)
- `f036_001.txt` — Test 8 herbalism (~462 tok)
- `f037_001.txt` — Test 9 (~507 tok)
- `f038_001.txt` — Declares of (~5877 tok)
- `f039_001.txt` — Declares properly (~3722 tok)
- `f039_002.txt` (~2880 tok)
- `f040_001.txt` (~3944 tok)
- `f040_002.txt` (~2954 tok)
- `f041_001.txt` (~3811 tok)
- `f043_001.txt` — Declares is (~3877 tok)
- `f043_002.txt` — Adjuvant in irritable bowel syndrome (~2120 tok)
- `f044_001.txt` (~3793 tok)
- `f044_002.txt` (~2844 tok)
- `f045_001.txt` (~3871 tok)
- `f046_002.txt` (~672 tok)
- `f047_001.txt` (~3975 tok)
- `f047_002.txt` (~904 tok)
- `f048_001.txt` (~3076 tok)
- `f050_002.txt` (~4109 tok)
- `f050_003.txt` — Declares of (~4031 tok)
- `f050_004.txt` — Declares of (~2127 tok)
- `f051_001.txt` — Declares of (~3761 tok)
- `f051_002.txt` — Declares II (~3342 tok)
- `f052_001.txt` — Declares of (~3973 tok)
- `f052_002.txt` (~3990 tok)
- `f052_003.txt` (~3923 tok)
- `f052_004.txt` — Declares II (~3895 tok)
- `f052_005.txt` (~2164 tok)
- `f053_001.txt` — Declares are (~4916 tok)
- `f056_002.txt` (~658 tok)
- `f059_003.txt` (~456 tok)
- `f079_008.txt` — Declares of (~4158 tok)
- `f079_009.txt` — Declares of (~3995 tok)
- `f079_010.txt` (~4053 tok)
- `f079_011.txt` (~4222 tok)
- `f079_012.txt` (~4119 tok)
- `f079_013.txt` — # 84 | Acad. Dr Pharm, OVIDIU BOJOR (~4018 tok)

## aiWork/ui-preview/

- `main.tsx` — Preview harness for the redesigned first screen: real Hero, ChatHistory, Composer, CategoryFilterPan (~914 tok)

## aiWork/vllm-embed/

- `prep.py` — Phase 0 prep: windows of the 10 test documents, exactly as build_hybrid_index produces them (~892 tok)
- `rezultate-benchmark.md` — Faza 0, pasul A: rezultatele benchmark-ului vLLM (2026-11-23) (~919 tok)

## aiWork/vllm/

- `assoc_bench.py` — Benchmark: real association batches on vLLM Qwen3.5-4B at several concurrency levels. (~3598 tok)
- `assoc_sample.py` — Quality sample for one herb: the real association batches that contain it, on vLLM Qwen3.5-4B. (~2334 tok)
- `flag_bench.py` — vLLM flag benchmark against a running Qwen3.5-4B server on 127.0.0.1:8001; deterministic phases. (~1112 tok)
- `flag_bench.sh` — Start a throwaway Qwen3.5-4B vLLM container with the compose flags plus the variant's, benchmark it, (~930 tok)
- `phi4_gpu_mix.sh` — Phase 0: Ollama cold load beside vLLM, and vLLM start beside a large Ollama model. (~766 tok)
- `phi4_mechanics.sh` — Phase 0 mechanics, Ollama HTTP API only (the ollama CLI hung under this shell). Every call has a tim (~572 tok)
- `phi4_raw.py` — Phase 0: capture the real report request of Phi-4-mini, then replay it and save the raw answer. (~1190 tok)
- `phi4_report.py` — Phase 0: one full Phi-4-mini report through VllmReportClient.generate with real chunks; no src chang (~1118 tok)
- `qwen25_plain.py` — Phase 0: plain chat against the Qwen2.5 Q4_K_M probe, no JSON grammar, to tell broken weights from a (~365 tok)
- `qwen25_up.sh` — Phase 0: start a Qwen2.5 Q4_K_M probe. Usage: qwen25_up.sh <model_ref> [extra vllm flags...] (~350 tok)
- `runtime_check.py` — Phase 0: the real VllmRuntime against the real supervisor, run inside the app container. (~769 tok)

## aiWork/vlm/

- `analyze.py` — Compare every extraction in rezultate/ against Sonnet 5.5 and surface contested spans. (~1140 tok)
- `build_all.py` — Collect every extraction of PDF pages 3 and 9 into one Markdown file per source. (~481 tok)
- `build_md.py` — Assemble the qwen3.5:9b page outputs into one chapter-structured Markdown file. (~253 tok)
- `cmp.py` — norm (~359 tok)
- `crops.py` — Cut the contested words out of the scanned PDF pages for visual checking. (~540 tok)
- `gate_probe.py` — Scratch probe: measure candidate quality-gate signals of the PDF text layer per page. (~550 tok)
- `heads_eval.py` — Scratch: compare the headings each extraction mode produces with the headings in the PDF. (~1966 tok)
- `vlm_test.py` (~547 tok)

## aiWork/vlm/out/

- `claude_p169.md` — Ceai din suc proaspăt de ghimbir (~479 tok)
- `claude_p17.md` — Virusuri patogene emergente (~551 tok)
- `claude_p3.md` (~575 tok)
- `claude_p5.md` — Dar am învins... nu-i așa? (~532 tok)
- `claude_p51.md` — Pentru a proteja structurile ciliale și mucoasa pulmonară (~504 tok)
- `claude_p9.md` (~600 tok)

## aiWork/vlm/rezultate/

- `analiza.md` — Analiza extragerilor, paginile PDF 3 și 9 din „Antivirale din plante" (~1435 tok)

## aiWork/xmind-convert/

- `convert.py` — One-off conversion of architecture/*.xmind into .drawio: one page per sheet, every title, note, (~5650 tok)
- `docs.py` — edit (~2399 tok)

## aiWork/xmind-l0/

- `build.py` — else: plain, title, note, newtopic + 2 more (~2048 tok)
- `check.py` — /*.py"), *R.glob("src/scripts/*.py"), *R.glob("src/backend/index_sql/*.sql"), R / "docker-compose.ya (~833 tok)
- `data.py` — One source for the workbook's texts and the attached notes. Markdown; notes strip ` and **. (~9444 tok)

## aiplans/

- `2026-11-25-integrare-colibri-qwen38-flash-next.md` — Plan: Colibri cu Qwen3.8-Flash-Next UD-Q2_0 ca model de raport (~4643 tok)
- `2026-11-25-performanta-colibri.md` — Analiza: viteza raportului cu Colibri (Qwen3.8-Flash-Next UD-Q2_0) (~3381 tok)
- `2026-11-26-fereastra-modele-locale.md` — Plan: fereastra flotanta cu modelele AI locale incarcate (~1752 tok)
- `2026-12-09-validare-europe-pmc-produse-raport.md` — Plan: validarea produselor din uz_intern / uz_extern cu studii din Europe PMC (~3906 tok)
- `2026-12-10-imbunatatiri-l3-extragere-si-graf.md` — Plan: imbunatatiri la nivelul L3 (extragere, consolidare, graf) (~3707 tok)
- `plan-review-search-paradedb.md` — Plan: external review of the lexical search in `search.py` (ParadeDB) (~2581 tok)

## architecture/

- `chatbot-external-connections.drawio` (~49959 tok)
- `facts-and-graph.drawio` (~9239 tok)
- `final-report-generation.drawio` — Declares copy (~52128 tok)
- `fragment-search-and-scoring.drawio` (~45607 tok)
- `hybrid-index-generation.drawio` (~57340 tok)
- `knowledge-graph.drawio` (~9948 tok)
- `l0-index-learning.drawio` (~9202 tok)
- `l1-product-rankings.drawio` (~9038 tok)
- `l2-product-safety.drawio` (~8679 tok)
- `l3-facts-and-graph.drawio` (~9218 tok)
- `l6-temporary-graph.drawio` (~8927 tok)
- `links-temporary-graph.drawio` (~8964 tok)
- `local-ai-models.drawio` (~21827 tok)
- `message-classification-plan.drawio` (~47227 tok)
- `natural-product-condition-classification.drawio` — Declares restrictions (~30051 tok)
- `README.md` — Project documentation (~1252 tok)
- `report-generation-background.drawio` (~9965 tok)
- `source-ingestion.drawio` (~4464 tok)

## medicina-naturista-documente/data/documents/en/Partial Safe/Cristians Reports/

- `Natural treatment for influenza.docx.md` — Natural treatments for INFLUENZA (~1675 tok)

## src/backend/

- `config.py` — Environment-backed settings. No patient data belongs in configuration or logs. (~14831 tok)

## src/backend/ai/

- `chembl_download.py` — The download of ChEMBL's indications, started from the Administration page (plan 2026-12-22-indicati (~1847 tok)
- `chembl_indications.py` — ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the cleaning (~3263 tok)
- `chembl_repository.py` — The stored indications of ChEMBL (migration 115): replaced as a whole by a download, read by name. (~1318 tok)
- `classifier_model.py` — The local classifier model (message classification and condition identification): its (~529 tok)
- `client.py` — Sequential whole-fragment report batches through the selected AI provider. (~19276 tok)
- `cloud_cost.py` — What a paid request to the cloud model costs (plan 2026-12-18-cost-deepseek-l8-l9.md, C2). (~1014 tok)
- `condition_ai.py` — Identification of the condition a message names when the dictionary does not (~3499 tok)
- `condition_repository.py` — Ordered PostgreSQL condition snapshots shared by retrieval and indexing. (~1579 tok)
- `conditions.py` — Medical-condition matching over an ordered PostgreSQL catalog snapshot. (~5902 tok)
- `duke_contents.py` — Dr. Duke's Phytochemical and Ethnobotanical Databases (USDA, CC0) as a source of the amounts of the (~2594 tok)
- `effort.py` — Map the user-selected report effort to each provider's own reasoning parameter. (~216 tok)
- `embedding_model.py` — Embedding model profiles and the two clients of the one local model, Qwen3-Embedding-4B, (~3340 tok)
- `english_inflections.py` — Catalog-scoped British English noun forms from the bundled Hunspell dictionary. (~970 tok)
- `herb_alignment.py` — Which English fragments show a Romanian piece of evidence (plan 2026-12-11, P2). (~1602 tok)
- `herb_association_classification.py` — Bounded local-only polarity classification; validated quotations are source provenance. (~6382 tok)
- `herb_association_rules.py` — Conservative source-polarity rules over unchanged indexed text and primary conditions. (~16200 tok)
- `herb_association_scope.py` — Verify local disease identities and source boundaries without fuzzy equivalence. (~2170 tok)
- `herb_caution_projection.py` — Project warnings locally from existing rules and validated model responses; never infer. (~2968 tok)
- `herb_caution_repository.py` — Persist local warning projections and publish compatible positive/caution generations atomically. (~4798 tok)
- `herb_condition_scores.py` — Precompute N1, N2 and N3 per product and condition for the active positive generation. (~1822 tok)
- `herb_conditions.py` — Read a product's positive conditions from the same published generation as its ranking. (~2126 tok)
- `herb_display.py` — Restore unambiguous product spellings using the operation's bundled dictionary. (~528 tok)
- `herb_evidence.py` — Read complete source fragments from one published positive-association generation. (~3569 tok)
- `herb_images.py` — Resolve catalog product images locally without exposing the source directory. (~710 tok)
- `herb_index_catalog.py` — Catalog matching and fingerprints shared by association indexing and reading. (~2429 tok)
- `herb_positive_repository.py` — Short snapshot/cache transactions and atomic publication of source-polarity generations. (~8046 tok)
- `herb_product_safety_dedup.py` — Merge bilingual stage answers into one list per product, once, without exact duplicates. (~847 tok)
- `herb_product_safety_repository.py` — Cache per-product knowledge and publish complete catalog generations atomically. (~6860 tok)
- `herb_product_safety.py` — Strict, concise product safety from local model knowledge, independent of the corpus. (~4742 tok)
- `herb_ranking.py` — Read a bounded ranking from one language's published catalog generation. (~3038 tok)
- `herb_repository.py` — Coherent PostgreSQL herb snapshots, cached by database and full content. (~1874 tok)
- `herb_safety_extraction.py` — Inventory product safety independently of disease scope, preserving original source offsets. (~3634 tok)
- `herb_safety_repository.py` — Persist safety generations and validated caches without performing any model or network I/O. (~5302 tok)
- `herb_safety_validation.py` — Prompt paths and the warnings schema still shared with the association classification. (~871 tok)
- `herb_safety.py` — Read published safety messages (the model's and the documentary source's); consultation never (~2726 tok)
- `herb_substance_repository.py` — The substances' storage (migration 095): the cache of the model's answers, the tables of a run (~6564 tok)
- `herb_substance_view.py` — What the chat shows of the published substances run (plan 2026-12-15): the top of the products (~7667 tok)
- `herb_substances.py` — The substances level of the learning: the bioactive substances a model names for a catalog (~7715 tok)
- `herbs.py` — PostgreSQL plants/products and the strict parser for offline botanical sources. (~3818 tok)
- `hypothesis_studies.py` — The scientific studies of the hypotheses of the links and of the dreams (plan (~9392 tok)
- `index_constants.py` — Shared compatibility constants for index creation and reading. (~161 tok)
- `index_state.py` — One PostgreSQL advisory lock and compatibility contract for the index. (~1796 tok)
- `ingestion_control.py` — The admin's ingestion of new sources (plan 2026-12-14): admission, upload, start, stop and state. (~10328 tok)
- `knowledge_catalog_linker.py` — Linking the names the facts' model writes to the catalog's products and conditions (CatalogLinker): (~3108 tok)
- `knowledge_cause_direction.py` — Which way a Romanian statement says a cause goes (the facts' consolidation), without a model. (~1268 tok)
- `knowledge_consolidation.py` — The facts' consolidation (plan 2026-11-27, phase 3 and 3.5b; plan 2026-12-10, F2): the run's (~15043 tok)
- `knowledge_dossier_body.py` — The JSON body of a dossier (knowledge_items.body) and its text for reading and embedding. (~5754 tok)
- `knowledge_dossier_condition.py` — The computed dossier of a condition (the dossiers, plan section 26): every section from the data. (~6238 tok)
- `knowledge_dossier_free.py` — The free dossiers (plan section 26.8): the facts that name no catalog entity. (~3419 tok)
- `knowledge_dossier_inputs.py` — Inputs of the dossiers (plan section 26), read once per build in one index snapshot. (~9241 tok)
- `knowledge_dossier_product.py` — The computed dossier of a product (the dossiers, plan section 26): every section from the data. (~2344 tok)
- `knowledge_dossier_warnings.py` — The warnings the chat attaches to a dossier when it is read (plan N5). (~1758 tok)
- `knowledge_dossiers.py` — The dossiers level of the multilevel knowledge: the dossiers of conditions, products and free (~6951 tok)
- `knowledge_dream_population.py` — The dreams' population, tournament and evolution (plan 5.5, stage F3, plan 2026-12-12): the (~5224 tok)
- `knowledge_dream_tribunal.py` — The dreams' tribunal (plan 5.4): T1 anchors every `fact` link of a structured hypothesis on its (~3950 tok)
- `knowledge_dreams_graph.py` — The published dreams run as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22, (~6376 tok)
- `knowledge_dreams.py` — The dreams level of the multilevel knowledge: free hypotheses, dreamed in a loop (~13912 tok)
- `knowledge_edges.py` — The edges of the facts' graph (plan 2026-12-14, F2): what a fact says as a step of a mechanism. (~6215 tok)
- `knowledge_facts.py` — The facts level of the multilevel knowledge: prompt, output schema, windows, evidence, linking. (~11280 tok)
- `knowledge_graph_export.py` — The published facts graph as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22): (~2245 tok)
- `knowledge_index_levels.py` — What the index, the rankings and the safety lists were built with (plan 2026-11-30): the hash (~818 tok)
- `knowledge_kge.py` — The learned link prediction of the links (plan 2026-11-27 6.6, E15): KGE ranks the hypotheses. (~4715 tok)
- `knowledge_l1.py` — Level 1 of the multilevel knowledge: prompt, output schema, windows, evidence, linking. (~12089 tok)
- `knowledge_l2.py` — Level 2 of the multilevel knowledge: the dossiers of conditions, products and free groups of facts. (~5385 tok)
- `knowledge_l3.py` — Level 3 of the multilevel knowledge: the themes' names, summaries and bodies (plan 5.3). (~3324 tok)
- `knowledge_l4_chains.py` — Level 6's chains (plan 2026-12-12): whole paths from a candidate's product to its condition whose (~4411 tok)
- `knowledge_l4_research.py` — Level 6's research in the sources (plan 2026-12-15-revizuire-l0-l7-constatari.md, D6). (~2599 tok)
- `knowledge_l4_tuning.py` — Level 4's automatic prompt adjustment (plan 6.4, D17), the parts that need no model or database. (~3200 tok)
- `knowledge_l4_validation.py` — The deterministic validation of level 6 (plan 6.5): no model, the last word on a candidate. (~8925 tok)
- `knowledge_l4.py` — Level 6 of the multilevel knowledge: hypotheses, connections, precautions and research gaps (~15727 tok)
- `knowledge_l5_population.py` — Level 7's population, tournament and evolution (plan 5.5, stage F3, plan 2026-12-12): the members (~4778 tok)
- `knowledge_l5_tribunal.py` — Level 7's tribunal (plan 5.4): T1 anchors every `fact` link of a structured hypothesis on its cited (~4526 tok)
- `knowledge_l5.py` — Level 7 of the multilevel knowledge: free hypotheses, dreamed in a loop (~13852 tok)
- `knowledge_lbd_holdout.py` — The hidden-sources evaluation of the links' discovery (plan 6.2): "one source left out". (~4407 tok)
- `knowledge_lbd_ranker.py` — The learned ranker of the links (plan 6.3, E11b): a logistic regression over explicit measures, (~3024 tok)
- `knowledge_lbd.py` — Literature-based discovery for the links (plan 6.2, D14): the A-B-C paths of the facts' graph. (~14909 tok)
- `knowledge_link_chains.py` — The links' chains (plan 2026-12-12): whole paths from a candidate's product to its condition whose (~4462 tok)
- `knowledge_link_derived.py` — The links' items worded by the code, never by the model (plan 6.1, gate of E11c): the research (~2234 tok)
- `knowledge_link_research.py` — The links' research in the sources (plan 2026-12-15-revizuire-l0-l7-constatari.md, D6). (~2598 tok)
- `knowledge_link_validation.py` — The deterministic validation of the links (plan 6.5): no model, the last word on a candidate. (~8928 tok)
- `knowledge_links_graph.py` — The published links run as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22, (~3200 tok)
- `knowledge_links.py` — The links level of the multilevel knowledge: hypotheses, connections, precautions and research (~15810 tok)
- `knowledge_microbes.py` — The microbe catalog of the facts (plan 2026-12-18-catalog-microorganisme-si-legare-l3.md). (~732 tok)
- `knowledge_model_edges.py` — The edges of the substances as the links and the dreams read them (plan 2026-12-18, E1-E2). (~855 tok)
- `knowledge_node_kinds.py` — The kinds of the facts' nodes no catalog holds (plan 2026-12-14, F1): what a name is in the body. (~5061 tok)
- `knowledge_quotes.py` — Finding the model's quote in the fragment's text, exactly or ignoring case, diacritics, spacing (~532 tok)
- `knowledge_relations.py` — The groups of fact relations that the levels built from the corpus read, defined once (plan (~309 tok)
- `knowledge_report.py` — The published knowledge levels at answer time (plan section 8.1, stage E9). (~2500 tok)
- `knowledge_repository.py` — Runs, cache, items, sources and atomic publication of the multilevel knowledge (migration 047). (~24269 tok)
- `knowledge_rules.py` — The rules of the themes, mined from the facts' graph (plan 5.2, D16): `helps(X, C) <= property(X, B) (~6245 tok)
- `knowledge_text.py` — Romanian word normalization for the levels built from the corpus, defined once (plan C9): (~1733 tok)
- `knowledge_theme_names.py` — The themes level of the multilevel knowledge: the themes' names and bodies (plans 5.3 and (~3120 tok)
- `knowledge_theme_patterns.py` — The patterns and gaps the themes level counts over its condition themes (plan 5.3) and the text (~3638 tok)
- `knowledge_themes.py` — The themes level of the multilevel knowledge: the themes, groups of related dossiers (plan 5.3). (~5225 tok)
- `knowledge_view.py` — Read-only views of the published multilevel knowledge for the chat (plan section 9b). (~11574 tok)
- `learning_control.py` — The admin's control of the multilevel learning (plan 2026-11-27, 5.4b): the state and the pool. (~6047 tok)
- `local_models.py` — The local AI models in memory right now and where they sit (RAM, VRAM), for the chat's window. (~2890 tok)
- `message_classification.py` — Small, validated intent decisions through the local classifier model. (~15940 tok)
- `microbe_details.py` — What the database holds about one catalog microorganism (plan 2026-12-18-detalii-despre-microorganis (~1325 tok)
- `microbe_formula.py` — The antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md, changed by the user on (~3670 tok)
- `model_runtime.py` — Brings the GPU to the state a report model needs before the job sends its first request. (~11125 tok)
- `node_details.py` — What the published facts and links hold about the nodes of one entity: the reads that the details of (~960 tok)
- `ollama_loading.py` — Loads of the app's local Ollama models go through the LLM host agent, so Colibri's model leaves (~1361 tok)
- `pair_evidence_page.py` — The page of all the articles of a pair (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md, D5) (~1679 tok)
- `pair_evidence_search.py` — The requests of the pairs' evidence (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): one (~1040 tok)
- `pair_evidence.py` — The evidence of the microbes level's pairs (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md) (~1650 tok)
- `phage_repository.py` — Reads of the bacteriophage targets (migration 103): which phages a bacterium has, and which bacteria (~947 tok)
- `product_name_translation.py` — Product names are written in the target language before a model translates a text (plan (~3003 tok)
- `providers.py` — Per-provider transport settings for report generation. (~2100 tok)
- `pubchem_effects.py` — What PubChem's laboratory measurements say about a pair of a published substance and a catalog (~3683 tok)
- `pubchem_repository.py` — The microbes level's PubChem storage (migration 109): what PubChem answered, kept outside the runs s (~3467 tok)
- `pubmed_evidence.py` — The PubMed evidence of the microbes level's pairs (plan 2026-12-19-dovada-pubmed-pentru-l9.md): (~738 tok)
- `report_validation.py` — Validate the report contract against the exact evidence snapshot. (~2548 tok)
- `retrieval.py` — Local-only retrieval over the existing hybrid index. (~3196 tok)
- `search_formula_learning.py` — Learning a better search score formula (plan 2026-11-27, 8.5 and 8.6, stage E13), with no I/O. (~5769 tok)
- `search_formula_repository.py` — SQL of the search formula evaluation (migration 059 and the citation log of 046): the host's build (~2384 tok)
- `search.py` — Offline search over the Postgres-backed medical index. Every fragment gets (~11637 tok)
- `server_loading.py` — The app's own local models run on llama-server processes of the host, which the LLM host agent (~846 tok)
- `source_contents.py` — The amounts of the substances from the public sources, put over the model's (plan (~1536 tok)
- `study_terms.py` — The names a study search uses: only English and Latin ones go to Europe PMC, PubMed and (~3016 tok)
- `study_validation.py` — The report's study check (plans 2026-12-09, 2026-12-10, 2026-12-22): for each product of (~14027 tok)
- `substance_activity_grades.py` — The grade (1-10) beside each activity of a substance (plan 2026-12-21-note-pe-activitati-substante). (~938 tok)
- `substance_details.py` — What the database holds about one bioactive substance (plan 2026-12-21-detalii-despre-substanta.md). (~3275 tok)
- `substance_microbe_repository.py` — The microbes level's storage (migration 100): the tables of a run and the readers of the (~6736 tok)
- `substance_microbe_view.py` — What the chat shows of the published microbes run (plan 2026-12-18): the panel of every bioactive (~5267 tok)
- `substance_microbes.py` — The microbes level of the learning: the microorganisms a model says each published bioactive (~4925 tok)
- `vllm_embed_server.py` — Life cycle of the `vllm-embed` Compose service for an index build. (~1659 tok)

## src/backend/ai/prompts/

- `condition_identification_system.md` — Role and goal (~2552 tok)
- `condition_substances_system.md` — Declares of (~328 tok)
- `generate_report_system_en.md` — Role (~1710 tok)
- `generate_report_system.md` — Role (~2520 tok)
- `herb_association_classification_system.md` — Classify the statements about a product (~617 tok)
- `herb_association_classification_transport.md` — Classification of the whole fragment (~238 tok)
- `herb_association_with_warnings_transport.md` — Classification and warnings in the same answer (~322 tok)
- `herb_product_safety_bilingual_system.md` — Safety of natural products, written in Romanian and English (~889 tok)
- `herb_product_safety_dedup_system.md` — Deduplicating a product's safety messages (~443 tok)
- `herb_product_safety_system.md` — Safety of a single natural product (~757 tok)
- `herb_safety_system.md` — Warnings and interactions supported by the source (~1585 tok)
- `herb_safety_transport.md` — Raspuns exclusiv pentru atentionari (~170 tok)
- `herb_substance_activities_system.md` (~345 tok)
- `herb_substances_system.md` — Declares or (~542 tok)
- `knowledge_l1_system.md` (~1634 tok)
- `knowledge_l2_system.md` (~460 tok)
- `knowledge_l3_system_en.md` (~495 tok)
- `knowledge_l3_system.md` (~511 tok)
- `knowledge_l4_system_en.md` (~591 tok)
- `knowledge_l4_system.md` (~606 tok)
- `knowledge_l4_verify_system_en.md` (~224 tok)
- `knowledge_l4_verify_system.md` (~225 tok)
- `knowledge_l5_dream_system.md` (~475 tok)
- `knowledge_l5_evidence_system.md` (~501 tok)
- `knowledge_l5_judge_sanity_system.md` (~453 tok)
- `knowledge_l5_judge_strict_system.md` (~461 tok)
- `knowledge_l5_structure_system.md` (~671 tok)
- `knowledge_l5_tournament_system.md` (~210 tok)
- `message_classification_system.md` — Role (~3931 tok)
- `microbe_substances_system.md` — Declares of (~258 tok)
- `search_formula_comment_system.md` (~283 tok)
- `study_condition_translation_system.md` (~92 tok)
- `study_confirmation_system.md` (~368 tok)
- `study_validation_ema_system_en.md` (~527 tok)
- `study_validation_ema_system.md` (~543 tok)
- `study_validation_system_en.md` — Declares or (~562 tok)
- `study_validation_system.md` — Declares or (~573 tok)
- `study_validation_trial_system_en.md` (~646 tok)
- `study_validation_trial_system.md` (~660 tok)
- `substance_microbes_system.md` (~296 tok)

## src/backend/ai/prompts/en/

- `condition_identification_system.md` — Identify conditions in one user message (~606 tok)
- `generate_report_system.md` — Role (~1492 tok)
- `herb_association_classification_system.md` — Classify source statements about a product (~498 tok)
- `herb_association_classification_transport.md` — Complete-fragment classification output (~213 tok)
- `herb_association_with_warnings_transport.md` — Combined classification and warnings (~245 tok)
- `herb_product_safety_system.md` — Safety of one natural product (~624 tok)
- `herb_safety_system.md` — Source-supported warnings and interactions (~923 tok)
- `herb_safety_transport.md` — Warnings-only output (~149 tok)
- `knowledge_l1_system.md` (~812 tok)
- `knowledge_l2_system.md` (~442 tok)
- `message_classification_system.md` — Deterministic message intent classification (~1045 tok)

## src/backend/ai/resources/

- `generic_query_words.txt` — Declares types (~1981 tok)

## src/backend/core/

- `admin_notices.py` — Messages the application writes for the admin on its own initiative (plan 2026-11-27, 8.3). (~1557 tok)
- `consent.py` — Version of the terms and privacy text the consent screen shows, and the proof of each consent. (~185 tok)
- `contracts.py` — Shared data and port contracts; independent of HTTP and the UI. (~11010 tok)
- `conversation.py` — Conversation orchestration, independent of FastAPI and frontend modules. (~36814 tok)
- `errors.py` — Stable, non-sensitive application failures translated at the HTTP boundary. (~379 tok)
- `excerpts.py` — The excerpt of a fragment shown outside the full source scope (plan 2026-12-13, A2). (~1995 tok)
- `herb_agreement.py` — Romanian product-name agreement, using local noun paradigms and explicit display rules. (~1309 tok)
- `herb_categories.py` — Catalog groups and ranking scopes, independent of taxonomy and matching names. (~1264 tok)
- `ingestion.py` — Rules of the source ingestion (plan 2026-12-14): names and places, a batch's state, the time left. (~7553 tok)
- `language.py` — Validated languages and isolated execution scopes; no process-wide mutable locale. (~443 tok)
- `learning.py` — Pure rules of the multilevel learning control (plan 2026-11-27, 5.4b): level states, the order the (~21719 tok)
- `llama_servers.py` — The llama-server processes of the app's own local models, besides the report models, by the (~361 tok)
- `models.py` — Minimal medical context collected before report generation. (~6875 tok)
- `operation_context.py` — Propagate a worker's deadline to synchronous I/O without changing public ports. (~2719 tok)
- `report_batches.py` — Whole-fragment batches and lossless exact deduplication for one report worker. (~1591 tok)
- `report_feedback.py` — The admin's rating of a published report and the example it may keep, independent of storage. (~1533 tok)
- `report_generation.py` — Process-owned execution; session admission bounds the executor's pending work. (~4509 tok)
- `report_metrics.py` — Validated measurements for one published report, independent of storage. (~2330 tok)
- `report_models.py` — Supported report choices and their immutable provider routing. (~3300 tok)
- `score_formula.py` — Operator-supplied arithmetic over named variables (N1/N2/N3 for the product tops, P1/P2/L/V/Q/H/K (~2264 tok)
- `sessions.py` — Atomic tab lifetimes, operation commits and bounded ephemeral retention. (~18272 tok)
- `text_contract.py` — Generated key/parameter contract. Regenerate with scripts.manage_texts --generate. (~27191 tok)
- `texts.py` — Validated bilingual copy with immutable catalogs selected by execution context. (~1002 tok)

## src/backend/index_sql/

- `001_remove_primary_from_secondary_conditions.sql` — Runs on every index build, after the chunk condition columns are filled: a condition that is (~143 tok)

## src/backend/integrations/

- `chembl.py` — ChEMBL's REST API (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the database's version, t (~1666 tok)
- `clinical_trials.py` — ClinicalTrials.gov's API v2: the trials of a product for a condition that have evidence, posted (~4410 tok)
- `consensus.py` — Consensus (consensus.app): semantic search over scientific articles, the study check's fifth (~1426 tok)
- `ema.py` — EMA's public data: the list of the herbal substances its committee (HMPC) assessed, with their (~3144 tok)
- `europe_pmc.py` — Europe PMC's REST API: paged search and the full text of open access articles. (~2932 tok)
- `gmail.py` — Gmail API delivery for generated reports. (~2035 tok)
- `ncbi.py` — PubMed through NCBI's E-utilities: the IDs a search finds, the records of those articles, and (~2372 tok)
- `pubchem.py` — PubChem's PUG REST (plan 2026-12-19-l9-din-pubchem.md): a substance's identifier, the other forms of (~3400 tok)
- `rate_limit.py` — Rate limit and retries of the study sources' clients, one limiter per source. (~964 tok)

## src/backend/migrations/

- `018_reclassify_oils_medicines_and_beta_carotene.sql` — Reclassify three existing identities without changing names, taxonomy or rankings. (~854 tok)
- `019_reclassify_additional_oils.sql` — Move only the explicitly approved oil identities; retain names and ranking evidence. (~470 tok)
- `022_add_sunflower_and_pumpkin_oils.sql` — Add only the two requested missing oils; retain all existing catalog identities. (~444 tok)
- `023_positive_herb_rankings.sql` — Additive source-polarity generations. Historical co-occurrences retain their meaning. (~1124 tok)
- `024_merge_fibre_probiotics_into_supplements.sql` — Merge the removed group into supplements without changing identities or ranking evidence. (~628 tok)
- `025_rename_linum_usitatissimum_ro.sql` — Rename only the requested species; retain its identity, taxonomy and ranking evidence. (~112 tok)
- `026_remove_medicines_and_merge_bee_products.sql` — Remove the approved medicine identity; preserve all remaining catalog evidence. (~741 tok)
- `027_essential_oil_source_aliases.sql` — Match mixed Romanian/English oil names without guessing botanical variants or chemotypes. (~279 tok)
- `028_herb_caution_rankings.sql` — Warning projections consume existing decisions; they never schedule inference. (~2496 tok)
- `029_herb_safety_warnings.sql` — Product safety is independent of disease classifications and never mutates their decisions. (~2290 tok)
- `030_herb_safety_concise_messages.sql` — Keep full historical quotations while separating the displayed message from its evidence. (~405 tok)
- `031_herb_product_safety_knowledge.sql` — Model-knowledge safety is versioned independently of corpus-derived evidence and rankings. (~1516 tok)
- `032_bilingual_chunks.sql` — Existing data is Romanian. New importers always supply the root's explicit language. (~480 tok)
- `034_bilingual_derived_generations.sql` — Each language owns its publication pointer; existing generations remain Romanian. (~276 tok)
- `036_herb_safety_extension_cache.sql` — One bilingual answer per product and stage serves both languages, so it has no language column. (~488 tok)
- `037_herb_condition_scores.sql` — Per-condition fragment counts of the eligible products, precomputed so a top never scans fragments. (~613 tok)
- `037_herb_safety_dedup_stage.sql` — The local-model deduplication of a product's messages is cached beside the generation stages. (~154 tok)
- `038_herb_safety_local_stage.sql` — The local generation stage is no longer tied to one model family: its cached answers are (~204 tok)
- `039_drop_legacy_herb_safety_tables.sql` — The corpus-fragment safety workflow (029, 030) was replaced by model-knowledge safety (031, 036-038) (~109 tok)
- `039_medical_conditions_version.sql` — A change counter for the condition dictionary, so a reader can tell with one tiny query (~463 tok)
- `040_remove_primary_from_secondary_conditions.sql` — One-time cleanup of the rows indexed before backend/index_sql/001_remove_primary_from_secondary_cond (~159 tok)
- `041_report_metrics_batch_output_tokens.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~172 tok)
- `042_report_batch_usage.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~383 tok)
- `043_gripa_flu_synonyms.sql` — Plain English names of Gripa; the catalog only had "seasonal flu". Safe to run more than once. (~94 tok)
- `046_report_feedback.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1329 tok)
- `047_knowledge_levels.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~3138 tok)
- `048_knowledge_consolidation.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~730 tok)
- `049_kg_edges_fact_index.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~178 tok)
- `050_drop_sulfina_sarcina_alias.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~214 tok)
- `050_knowledge_vectors_halfvec.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~453 tok)
- `052_knowledge_evidence.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~467 tok)
- `053_restore_sulfina_sarcina_alias.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~193 tok)
- `055_knowledge_rules.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~253 tok)
- `056_knowledge_precautions.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~386 tok)
- `057_admin_notices.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~568 tok)
- `059_search_formula_runs.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~565 tok)
- `060_drop_report_feedback.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~312 tok)
- `061_knowledge_level_five.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~470 tok)
- `063_learning_levels_renumbered.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~696 tok)
- `065_herbs_astragal_clay_chlorophyll_wheat_germ.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~989 tok)
- `067_study_validation_cache.sql` — Cache of the report's study check against Europe PMC (plan 2026-12-09). No row holds patient (~422 tok)
- `068_study_pair_cache.sql` — The study check's cache (user's decision 2026-12-10). Its key is the AI model that judged, the (~481 tok)
- `069_pubmed_study_cache.sql` — PubMed as the study check's second source (plan 2026-12-10). A search is still keyed by the (~299 tok)
- `078_herb_safety_identity_per_product.sql` — Level 2 lists are valid per product (plan 2026-12-11, F1): a catalog change hides only the lists (~410 tok)
- `081_evidence_chunk_indexes.sql` — Deleting a chunk cascades to the evidence of the rankings. The indexes these tables already (~98 tok)
- `084_herb_positive_answers.sql` — Level 1's cache keeps the model's raw answer (plan 2026-12-11, P1): the verification and the rules (~535 tok)
- `086_drop_herb_positive_decision_caches.sql` — The Romanian rankings are republished from herb_positive_answers (plan 2026-12-11, F8), so what (~136 tok)
- `089_consent_records.sql` — Proof of each consent given on the consent screen (plan 2026-12-13, G3; GDPR art. 7(1)). A row (~295 tok)
- `090_herb_positive_pair_state.sql` — A product-condition pair is positive when at least one fragment recommends the product for the (~385 tok)
- `091_chunk_windows.sql` — The vectors of the windows of a long fragment (review 2026-12-15, D21). A fragment longer than one (~379 tok)
- `092_knowledge_term_vectors.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~208 tok)
- `094_kg_edges_condition_moves.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~204 tok)
- `095_herb_substances.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~2252 tok)
- `096_microorganisms.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~14340 tok)
- `097_microorganism_aliases_corpus.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1552 tok)
- `098_microorganism_aliases_measured.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~867 tok)
- `099_microorganism_aliases_hiv_disease.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~507 tok)
- `100_substance_microbes.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1436 tok)
- `101_substance_microbes_names.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~403 tok)
- `102_microorganism_alias_hiv_1.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~513 tok)
- `104_knowledge_cloud_costs.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1321 tok)
- `105_microbe_substances.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1279 tok)
- `106_pubmed_pair_evidence.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~605 tok)
- `108_substance_synonyms.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~3993 tok)
- `109_pubchem_effects.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~3716 tok)
- `110_essential_oils_missing.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~5631 tok)
- `111_learning_level_names.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~5063 tok)
- `113_clinical_trials_study_cache.sql` — ClinicalTrials.gov as the study check's third source (plan 2026-12-22). A search keeps the trials (~219 tok)
- `114_ema_study_cache.sql` — EMA as the study check's fourth source (plan 2026-12-22). A search keeps the EMA documents of the (~300 tok)
- `115_chembl_indications.sql` — ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the whole (~471 tok)
- `116_pair_source_evidence.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1098 tok)
- `117_source_contents.sql` — PostgreSQL. Applied transactionally by scripts.migrate_database. (~1836 tok)
- `118_consensus_study_cache.sql` — Consensus as the study check's fifth source (plan 2026-12-26). `pmid` and `pmcid` come from (~172 tok)
- `119_remove_consensus.sql` — Removes what migration 118 added for Consensus, reverted the same day: its articles, its searches, (~512 tok)

## src/backend/persistence/

- `admin_notices.py` — The admin's messages table (migration 057): the build scripts write, the admin's chat reads. (~837 tok)
- `consent_records.py` — The proof of the consents given on the consent screen (migration 089, plan 2026-12-13 G3). (~650 tok)
- `learning_status.py` — Read-only snapshot of the multilevel knowledge runs for the learning control, in one short (~2298 tok)
- `report_metrics.py` — Short, bounded transactions for published report measurements. (~1057 tok)
- `study_cache.py` — Postgres cache of the study check (migrations 067-069, 113 and 114): the articles, clinical trials (~8086 tok)

## src/backend/reporting/

- `chat.py` — Reusable conversation rendering and structured chat-message builders. (~4886 tok)
- `pdf.py` — Readable Romanian PDF report with source references next to each claim. (~16721 tok)
- `recommendations.py` — Pure label extraction and PDF-only ordering of recommendation copies. (~820 tok)
- `service.py` — Prepare database-derived PDF scores before entering the pure renderer. (~813 tok)
- `studies.py` — The study check as the PDF and the chat show it: under a validated product only a line naming (~1296 tok)

## src/backend/resources/

- `knowledge_node_kinds.ro.txt` — What the names the catalog does not hold are in the graph of level 3 (plan 2026-12-14, 4.1): (~2055 tok)
- `texts.en.toml` — English application copy. Keys and named parameters match texts.ro.toml exactly. (~38090 tok)
- `texts.ro.toml` — Textele aplicației. Cheile și parametrii sunt în engleză; mesajele sunt în română. (~38984 tok)

## src/backend/web/

- `access_logs.py` — Keep personal data out of the access log: no client address and no owner query string. (~238 tok)
- `dependencies.py` — Injectable boundaries; constructing these objects performs no infrastructure I/O. (~1533 tok)
- `main.py` — FastAPI JSON boundary. Slow stages use independent snapshots and atomic commits. (~31917 tok)
- `texts.py` — Bootstrap public copy in the original Vite HTML; assets retain normal static serving. (~558 tok)

## src/frontend/

- `admin.css` — Styles: 107 rules, 9 vars (~8788 tok)
- `App.test.tsx` — capacityMessage (~1558 tok)
- `App.tsx` — App (~2444 tok)
- `index.html` — __APP_TITLE__ (~135 tok)
- `main.tsx` — queryClient (~462 tok)
- `setupTests.ts` — Declares __APP_TEST_TEXTS__ (~216 tok)
- `styles.css` — Styles: 85 rules, 22 vars (~25033 tok)
- `vite.config.ts` — / <reference types="vitest/config" /> (~1210 tok)
- `zz_tmp_app.test.tsx` — node (~996 tok)

## src/frontend/api/

- `client.test.ts` — Declares lockRequest (~1287 tok)
- `client.ts` — API routes: GET (1 endpoints) (~8427 tok)
- `types.ts` — Mirrors the JSON shapes produced by backend/web/main.py and (~12108 tok)

## src/frontend/components/

- `AccessControl.tsx` — USERS_KEY — renders form (~2665 tok)
- `AdminCard.tsx` — One card of the administration page: the title row, what sits at its end, and a tool's content. (~226 tok)
- `AdminPage.tsx` — TAB_KEY (~2630 tok)
- `AdminSection.tsx` — Whether the viewer is the administrator: the server sends these only to them. (~951 tok)
- `CategoryFilterPanel.tsx` — SIGNAL_OPTIONS (~2502 tok)
- `ChatHistory.tsx` — ChatHistory (~966 tok)
- `ChemblControl.tsx` — KEY (~1362 tok)
- `Composer.tsx` — MAX_CHAT_CHARS — renders form (~1466 tok)
- `FirstVisitNotice.tsx` — MEDICAL_POINTS — renders modal (~1946 tok)
- `FragmentsPanel.test.tsx` (~310 tok)
- `FragmentsPanel.tsx` — CONDITION_OPTIONS (~4410 tok)
- `GeneratePanel.test.tsx` — message (~1010 tok)
- `GeneratePanel.tsx` — MODEL_LABELS (~6959 tok)
- `GenerationBatchEstimate.tsx` — Typing in a limit field must not ask the server for a count on every keystroke. (~900 tok)
- `GenerationDurationEstimate.tsx` — GenerationDurationEstimate (~718 tok)
- `GenerationReportPreview.tsx` — Large state marks beside a batch's line; the state text next to them stays the accessible name. (~2401 tok)
- `GenerationStreamPreview.tsx` — GenerationStreamPreview (~456 tok)
- `GpuTemperature.tsx` — The GPU temperature's colour band: up to 50 °C green, to 60 yellow, to 70 red, above it a (~696 tok)
- `GraphExportDialog.tsx` — LEVELS (~7782 tok)
- `HerbConditionsPanel.test.tsx` — message (~2834 tok)
- `HerbConditionsPanel.tsx` — Remount for each product so an earlier image's load/error cannot alter its successor. (~2389 tok)
- `HerbEvidencePanel.tsx` — Python offsets count Unicode code points; ordinary JS slice counts UTF-16 units. (~1730 tok)
- `HerbImageViewer.tsx` — Native modal dialogs keep keyboard focus inside and make the page beneath inert. (~432 tok)
- `HerbWarningsPanel.tsx` — groups (~1128 tok)
- `Hero.tsx` — statsText (~783 tok)
- `HeroEmblem.tsx` — Emblems for the hero kicker. Hero.tsx renders one of them; to switch back, change the import (~943 tok)
- `HostUsage.tsx` — gigabytes (~820 tok)
- `KnowledgeLevelPanel.tsx` — KIND_LABELS (~6531 tok)
- `LanguageSelect.tsx` — Names are shown in the other language than the interface's, so a visitor stuck in the wrong (~1503 tok)
- `LearningControl.tsx` — STATUS_LABELS (~10092 tok)
- `LearningLevels.tsx` — RANKINGS — renders form (~6669 tok)
- `LearningNoticeBanner.tsx` — What a level (or the formula's job) does, in the assistant's words; null for a level newer than (~2139 tok)
- `LearningPool.tsx` — QuestionDialog — renders modal (~7358 tok)
- `LegalLinks.tsx` — Links to the two legal pages. They open in a new tab so that the consent screen and the (~187 tok)
- `LegalPage.tsx` — Items (~430 tok)
- `LevelIcon.tsx` — What each level builds, drawn on 48 x 48 in two tones: lines in the emblem's ink, and the shapes (~1128 tok)
- `LocalModelsDock.tsx` — OPEN_KEY (~776 tok)
- `LocalModelsList.tsx` — RUNTIMES (~2097 tok)
- `MessageBubble.tsx` — MessageBubble (~1217 tok)
- `ModelWarmupDialog.tsx` — gigabytes — renders modal (~1798 tok)
- `PrivacyNotice.tsx` — svgProps (~1260 tok)
- `ReadingDoctor.tsx` — The sprite holds 16 frames in a 4 x 4 grid, read left to right, top to bottom. (~244 tok)
- `ReportFeedbackPanel.tsx` — SCORES (~1223 tok)
- `SearchPicker.tsx` — folded (~1019 tok)
- `SearchSignals.test.tsx` — tree (~1738 tok)
- `SourcesBar.tsx` — SourcesCommandButton (~530 tok)
- `SourcesControl.tsx` — REFRESH_OPEN_MS (~2346 tok)
- `SourcesForm.tsx` — SOURCES_KEY (~5155 tok)
- `SourcesProgress.tsx` — STEPS (~5164 tok)
- `StudyCacheControl.tsx` — cacheKey (~1605 tok)
- `SubstanceCompositionPanel.tsx` — The substances' composition of a product, laid out like the other levels' panels (KnowledgeLevelPane (~354 tok)
- `SubstanceLevelPanel.tsx` — A newer publication means the panel's run is gone: it stops and asks for the question again. (~1516 tok)
- `SubstanceMicrobePanel.tsx` — The microbes' panel (the microorganisms of the bioactive substances), the administrator's: the (~2326 tok)
- `TypingIndicator.tsx` — A slow status ring and elapsed time while retrieval or report generation is pending. (~466 tok)
- `WritingDoctor.tsx` — The doctor writing at the desk, a short silent loop made by aiWork/reading/make_clip.py. (~170 tok)

## src/frontend/hooks/

- `useCategories.test.tsx` — client (~350 tok)
- `useCategories.ts` — Exports useCategories (~604 tok)
- `useConversation.test.tsx` — signals (~2390 tok)
- `useConversation.ts` — How often the chat asks again while a model in use holds the memory a load needs. (~3383 tok)
- `useLearning.ts` — Exports LEARNING_REFRESH_OPEN_MS, LEARNING_REFRESH_CLOSED_MS, useLearning, useStartLearning + 3 more (~630 tok)
- `useLocalModels.ts` — Exports LOCAL_MODELS_REFRESH_MS, useLocalModels, useUnloadLocalModel (~321 tok)
- `useMinScore.ts` — The "Scor minim" chosen for a search, shared by its fragments filter and by the (~222 tok)
- `useOutputRecommendation.ts` — Exports OutputRecommendation, useOutputRecommendation (~444 tok)
- `useReportGeneration.ts` — Exports activeGeneration, useReportGeneration (~4417 tok)
- `useSearchSignals.test.ts` — Declares raw (~810 tok)
- `useStartup.ts` — Exports useStartup (~248 tok)

## src/frontend/lib/

- `adminPage.ts` — The administration page opens in its own tab (#/admin, target ADMIN_TARGET). While that tab (~392 tok)
- `categorySelection.ts` — localStorage key of the sources the patient ticked, one list per language (the folders (~376 tok)
- `consent.ts` — What the user accepted on the consent screen is kept in this browser for as long as the access (~444 tok)
- `dreamSvg.ts` — The picture of one dream (plan 2026-12-22, vizualizare-graf-vise): its chain drawn with arrows, from (~3849 tok)
- `dreamWords.ts` — What the dreams' graph knows of a dream and how its pictures say it (plan 2026-12-22, (~1865 tok)
- `generationFeedback.ts` — Exports AI_ACTIVITY_LABELS, ModelStage, GenerationFeedback (~366 tok)
- `graphExport.worker.ts` — Draws a graph of "Vizualizare graf" away from the page (plans 2026-12-22): places the matrices, (~377 tok)
- `graphLayout.ts` — Where everything goes in the picture of the facts graph or of the links' (plans 2026-12-22): the nod (~2443 tok)
- `graphSvg.ts` — The picture of the facts graph, of the links' graph and of the dreams' graph (plans 2026-12-22): a (~6692 tok)
- `handWarp.ts` — Bends the cut-out hand of the writing scene instead of sliding it as one piece: the sleeve stays (~885 tok)
- `inlineMarkdown.tsx` — Renders the very small Markdown subset _recommendation_text() produces (~866 tok)
- `legalContent.ts` — The two legal pages, in Romanian and English (plan 2026-12-13, G7); the Romanian text governs. (~8692 tok)
- `levels.ts` — The learning levels, as core.learning names them. A level is its name everywhere; the number shown (~350 tok)
- `pairArticles.ts` — "Toate articolele" of a pair line (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): a new t (~1174 tok)
- `scoreFilter.ts` — "Scor minim" thresholds (relevance percent), shared by the fragments panel (~361 tok)
- `searchSignals.test.ts` — Declares raw (~889 tok)
- `searchSignals.ts` — Which signals make up the score of a search, chosen in the "Căutare avansată" (~680 tok)
- `texts.generated.ts` — Exports TEXT_PARAMETERS (~7915 tok)
- `texts.ts` — Exports Language, getLanguage, locale, useLanguage + 4 more (~1206 tok)
- `writingMotion.ts` — How the pen of the writing scene moves, in the picture's own pixels: three short lines of (~1692 tok)

## src/scripts/

- `archive_pdf_links.py` — Collect the PDF links of the archive.org items that match the naturopathy title search. (~2629 tok)
- `backup_database.bat` (~552 tok)
- `backup_database.ps1` — Declares Invoke (~403 tok)
- `build_hybrid_index.py` — Incrementally sync a traceable, local-only hybrid index for a Markdown (~22136 tok)
- `build_knowledge.py` — Build the learning levels (plan 2026-11-27): every level of core.learning, and the search (~21141 tok)
- `caution_herb_ranking.py` — Prepare and publish warning projections using indexed data and caches only, without AI. (~284 tok)
- `clean_documents.py` — Rewrite Markdown source files in place so that the fragments sent to the AI (~23015 tok)
- `colibri_agent_startup.ps1` — Registers (or with -Remove deletes) the logon task that runs the Colibri host agent. (~622 tok)
- `colibri_host_agent.py` — Windows host agent for Colibri: memory status, `coli plan` checks, start and stop of the server. (~8916 tok)
- `compact_docker_disk.bat` (~57 tok)
- `evaluate_lbd.py` — The links' literature-based discovery and its ranker, measured on the published graph (plan 6.2, (~10710 tok)
- `evaluate_retrieval.py` — Measure retrieval quality and latency of ai/search.rank() against the (~4354 tok)
- `extract_pdf_markdown.py` — Options: observe, body_size (~15017 tok)
- `fix_markdown_headings.py` — fix_headings, main (~1489 tok)
- `herb_index_requests.py` — Stream one indexing request per batch and emit aggregate telemetry without source content. (~3843 tok)
- `herb_product_safety_extension.py` — Bilingual product safety by the local generation model, one product per request, then one (~6094 tok)
- `herb_product_safety_index.py` — The safety lists of the products: the bilingual extension, from the model's own knowledge of each pr (~1336 tok)
- `herb_safety_index.py` — Shared progress helpers and the public safety command, which uses product knowledge. (~647 tok)
- `ingest_sources.py` — IngestionStopped: write_atomic, read_json, looks_scanned, stop + 2 more (~16899 tok)
- `kge_worker.py` — The KGE trainer of the links (plan 2026-11-27 6.6, E15); run it with the `.venv-kge` interpreter. (~2634 tok)
- `knowledge_cloud.py` — The requests of the levels that ask a cloud model (the substances and the microbes): the client of D (~2843 tok)
- `knowledge_dossiers_build.py` — The dossiers level of the multilevel knowledge: the dossiers of conditions, products and free (~9618 tok)
- `knowledge_dreams_build.py` — The dreams level of the multilevel knowledge: the dream loop (plans (~16088 tok)
- `knowledge_dreams_flow.py` — The loop of the dreams (Flow): seeds drawn in batches, dreamed and structured in parallel slots, (~10399 tok)
- `knowledge_formula.py` — The learning's formula job: the search score formula's evaluation (plan 2026-11-27, 8.5 and (~4372 tok)
- `knowledge_index_build.py` — The index level of the learning: the index itself (plan 2026-11-30, section 3). (~2376 tok)
- `knowledge_l4_tuning.py` — The automatic adjustment of the level-4 prompt inside a level-4 run (plan 6.4, D17, stage E12b). (~4827 tok)
- `knowledge_level_five_flow.py` — The loop of level 7 (Flow): seeds drawn in batches, dreamed and structured in parallel slots, the (~10030 tok)
- `knowledge_level_five.py` — Level 7 of the multilevel knowledge: the dream loop (plans (~15251 tok)
- `knowledge_level_four_carry.py` — What a level-6 run keeps of the published level 6 (plan 2026-12-12, C4): the items whose chains (~1746 tok)
- `knowledge_level_four.py` — Level 6 of the multilevel knowledge: hypotheses, connections and research gaps, deduced from the (~18664 tok)
- `knowledge_level_one.py` — Level 1 of the learning: the positive herb rankings and the condition scores (plan 2026-11-30). (~1759 tok)
- `knowledge_level_run.py` — What the builds of the facts, dossiers, themes and links share while they run (plan C13): the (~2856 tok)
- `knowledge_level_three.py` — Level 5 of the multilevel knowledge: the themes of the published level 4 condition dossiers, with (~9280 tok)
- `knowledge_level_two.py` — Level 2 of the multilevel knowledge: the dossiers of conditions, products and free groups of facts. (~8524 tok)
- `knowledge_level_zero.py` — Level 0 of the learning: the index itself (plan 2026-11-30, section 3). (~1716 tok)
- `knowledge_links_build.py` — The links level of the multilevel knowledge: hypotheses, connections and research gaps, deduced (~19033 tok)
- `knowledge_links_carry.py` — What a run of the links level keeps of the published links (plan 2026-12-12, C4): the items (~1716 tok)
- `knowledge_microbes_build.py` — The microbes level of the learning: the microorganisms each bioactive substance acts against (~8146 tok)
- `knowledge_model.py` — The local model the learning levels ask (KnowledgeModel): strict-JSON requests to vLLM and the (~3268 tok)
- `knowledge_property_vocabulary.py` — The candidates for the reviewed property vocabulary of the facts (plan 2026-12-10, D5); (~1016 tok)
- `knowledge_pubchem.py` — The microbes level's PubChem phase (plan 2026-12-19-l9-din-pubchem.md), run by `knowledge_microbes_b (~3722 tok)
- `knowledge_rankings_build.py` — The rankings level of the learning: the positive herb rankings and the condition scores (plan (~2588 tok)
- `knowledge_safety_build.py` — The safety lists level of the learning: the product safety lists and, on request, the warnings (~2572 tok)
- `knowledge_signals.py` — The stop and retry signals of the learning levels' builds (scripts.build_knowledge and the (~1059 tok)
- `knowledge_studies.py` — The studies of a build's hypotheses (plan 2026-12-26-studii-stiintifice-in-ipoteze), for the (~1224 tok)
- `knowledge_substances_build.py` — The substances level of the learning: the bioactive substances of the catalog products (plan (~3946 tok)
- `knowledge_term_catalog.py` — The candidates for the reviewed catalog names of the facts' unlinked terms (plan 2026-12-15, (~1455 tok)
- `knowledge_themes_build.py` — The themes level of the multilevel knowledge: the themes of the published condition dossiers, (~9629 tok)
- `list_reference_species.py` — Read only: the reference species the rankings attribute each shared Romanian product name to. (~336 tok)
- `llm_host_agent_startup.ps1` — Registers (or with -Remove deletes) the logon task that runs the LLM host agent. (~719 tok)
- `llm_host_agent.py` — Windows host agent for the local LLMs: Colibri, llama.cpp and the knowledge build. (~32410 tok)
- `llm_orchestrator.py` — The only process with the Docker socket: start, stop and status for a fixed list of vLLM servers. (~4600 tok)
- `load_duke.py` — Loads Dr. Duke's Phytochemical and Ethnobotanical Databases (USDA, CC0, Ag Data Commons) into the ta (~1688 tok)
- `manage_texts.py` — Export public copy and regenerate key/parameter metadata, never a second editable catalog. (~783 tok)
- `merge_book_pdfs.py` — from: expected_page_count, parse_pdf_part, discover_parts, validate_ranges + 2 more (~4679 tok)
- `migrate_database.py` — Apply versioned SQL explicitly, under an advisory lock and transactional ledger. (~850 tok)
- `pdf_chapters.py` — Recover a book's chapters from the running heads printed at the top of its pages. (~3287 tok)
- `pdf_headings.py` — Give the headings of vision-transcribed pages the same levels across the whole book. (~2592 tok)
- `pdf_layer_check.py` — Decide whether a scanned page's embedded text layer can stand for the page's text. (~1285 tok)
- `pdf_paddle_worker.py` — PaddleOCR worker process for extract_pdf_markdown.py and merge_book_pdfs.py; run it with the (~2319 tok)
- `pdf_paddle.py` — Recognize scanned page images with PaddleOCR (PP-OCRv6 medium, on the GPU). (~3130 tok)
- `pdf_split.py` — Cut a scanned two-page spread at its gutter, without rasterizing the PDF content. (~1286 tok)
- `pdf_vision.py` — Transcribe a scanned page image to Markdown with a local vision model served by Ollama. (~2197 tok)
- `positive_herb_ranking.py` — Explicit, resumable positive-ranking stages used by the existing index CLI. (~6270 tok)
- `restart_llm_host_agent.ps1` — Restarts the logon task of the LLM host agent (registered by llm_host_agent_startup.ps1), so it (~171 tok)
- `restore_database.bat` (~748 tok)
- `restore_database.ps1` — Declares Invoke (~424 tok)
- `set_gpu_clock.bat` (~827 tok)
- `setup_gpu_clock.bat` (~593 tok)
- `translate_english_paragraphs.py` — Translator: digits_kept, english_paragraph, split_document, send + 1 more (~5504 tok)
- `translate_markdown.py` — from: translate_markdown, flush (~21734 tok)
- `translate_ro_to_en.py` — from: translate_markdown, flush (~23065 tok)
- `vllm_supervisor.py` — The only process with the Docker socket: start, stop and status for a fixed list of vLLM servers. (~3277 tok)

## src/tests/integration/

- `test_build_hybrid_index.py` — FakeClock: setUpModule, tearDownModule, make_chunk, embed + 10 more (~4612 tok)
- `test_condition_database.py` — Reconstruct disposable databases from SQL, never from the removed JSONL. (~4410 tok)
- `test_herb_conditions.py` — Actual PostgreSQL DISTINCT, aliases and literal ILIKE matching in an isolated DB. (~8876 tok)
- `test_herb_database.py` — Rebuild and upgrade isolated PostgreSQL databases using only packaged SQL. (~6965 tok)
- `test_herbs_index.py` — Atomic derived associations on an isolated PostgreSQL fixture. (~8606 tok)
- `test_index_integrity.py` — Failure injection and actual PostgreSQL advisory-lock semantics. (~3935 tok)
- `test_report_metrics_database.py` — Real metrics transactions against disposable PostgreSQL only. (~1947 tok)
- `test_search.py` — Tests for the combined fragment score (backend.ai.search): the (~11696 tok)

## src/tests/support/

- `consent.py` — A TestClient whose every new session has accepted the terms, as the real frontend does. (~222 tok)
- `postgres.py` — Shared ephemeral Postgres fixture for tests that exercise the hybrid (~1419 tok)

## src/tests/unit/ai/

- `test_build_hybrid_index.py` — FakeClock: make_chunk, embed, fake_embed, test_normalize_text_preserves_composed_romanian_diacritics (~18143 tok)
- `test_client_providers.py` — Tests for the configurable AI provider (REPORT_GENERATION_MODEL_TYPE): selection, payloads, parsing, (~4464 tok)
- `test_condition_ai.py` — Tests for the AI identification of a condition the dictionary does not know (~5668 tok)
- `test_condition_repository.py` — Catalog cache isolation, semantic hashing and structured failure handling. (~1018 tok)
- `test_document_spelling.py` — DocumentSpellingTests: setUp, write, clean, rows + 12 more (~4435 tok)
- `test_herb_inflections.py` — Regression examples for Romanian plant names across lookup and routing. (~2003 tok)
- `test_herb_ranking.py` — test_display_preserves_names_and_restores_known_accents, test_bundled_dictionary_restores_inflected_ (~890 tok)
- `test_message_classification.py` — Strict intent contract and local llama.cpp wiring; no external traffic. (~5560 tok)
- `test_report_validation.py` — report, test_invalid_recommendation_is_removed_whole, test_missing_invalid_and_extra_sections, test_ (~1323 tok)
- `test_search.py` — Tests for the combined fragment score (backend.ai.search): the (~2349 tok)

## src/tests/unit/core/

- `test_remedy_routing.py` — Regression for remedy clarification with the real conversation service, no HTTP. (~1291 tok)
- `test_report_metrics.py` — Publication measurements use real session commits and a controlled clock. (~2508 tok)
- `test_settings.py` — Runtime configuration isolation, positivity and budget relationships. (~2143 tok)

## src/tests/unit/reporting/

- `test_assets.py` — ReportingAssetTests: test_pdf_ornament_is_packaged_with_reporting, test_recommendation_fonts_in_ever (~549 tok)

## src/tests/unit/scripts/

- `test_extract_pdf_markdown.py` — ExtractMarkdownTests: setUp, make_pdf, test_rotated_text_preserves_rows_at_one_to_thirty_degrees, te (~2298 tok)
- `test_host_agent_relay.py` — The orchestrator's relay to the LLM host agent, both real HTTP servers on loopback ports: the (~2441 tok)

## src/tests/unit/web/

- `test_message_routing.py` — Intent routing, cancellation and email claims with isolated HTTP dependencies. (~8929 tok)
- `test_report_metrics.py` — HTTP model binding, strict score validation and receipt idempotency. (~1702 tok)
- `test_sessions_owner.py` — HTTP races, owner revocation and streaming limits, using synthetic dependencies. (~10096 tok)
- `test_web.py` — Smoke tests for the local web application; no live xAI requests. (~30718 tok)
