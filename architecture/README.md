# Architecture Diagrams

The architecture diagrams in this folder are **draw.io** files.

Open the `.drawio` files in [diagrams.net](https://app.diagrams.net) (File > Open from > Device) or in the draw.io desktop app. The tabs at the bottom are the pages of a diagram: the flow first, then its details. The text of every box is also its tooltip, and the **Attachments** page, where there is one, lists the files and hashes of the review.

All but the `l0`, `l1`, `l2`, `facts-and-graph`, `knowledge-graph`, `links-temporary-graph` and `source-ingestion` diagrams were converted on 2026-12-13 from the former XMind 8 workbooks, text unchanged; their review dates are the ones written in them.

## Available Diagrams

- [chatbot-external-connections.drawio](chatbot-external-connections.drawio) — the chatbot's connections to external services.
- [final-report-generation.drawio](final-report-generation.drawio) — the final report generation flow.
- [fragment-search-and-scoring.drawio](fragment-search-and-scoring.drawio) — fragment search and scoring.
- [hybrid-index-generation.drawio](hybrid-index-generation.drawio) — the hybrid index generation flow (the index level of the learning), step by step. Checked against the code on 2026-12-13.
- [l0-index-learning.drawio](l0-index-learning.drawio) — the index level of the learning, the search index: from the admin's start to the published generation, with what a stop or a failure leaves behind. Checked against the code on 2026-12-13.
- [l1-product-rankings.drawio](l1-product-rankings.drawio) — the rankings level of the learning, which products the sources recommend for which condition: local rules, the local model for the rest, verification, publication and the scores of the tops. Checked against the code on 2026-12-13.
- [l2-product-safety.drawio](l2-product-safety.drawio) — the safety lists level of the learning, the safety list of every product: the local model's answers in both languages, their check, the filters and the publication. Checked against the code on 2026-12-13.
- [facts-and-graph.drawio](facts-and-graph.drawio) — the facts level of the learning, facts and questions from the fragments: the local model's claims with their sentences, the checks, the vectors, the facts and their graph. Checked against the code on 2026-12-13.
- [knowledge-graph.drawio](knowledge-graph.drawio) — the graph the facts level builds (`kg_edges`): the kinds of names, the links between them and what a link carries (consolidation version 7, with the numbers of a read-only preview on facts run 139); its second page is a real piece of it. Checked against the code on 2026-12-14.
- [links-temporary-graph.drawio](links-temporary-graph.drawio) — the copy of the facts' graph that the links level changes in memory: the links it leaves out, the co-mentions added for the KGE training, and a real example. Checked against the code on 2026-12-14; the choice of the ranking (KGE or Adamic-Adar, only the KGE builds its graph) was added on 2026-12-20.
- [local-ai-models.drawio](local-ai-models.drawio) — every local AI model the app uses (llama.cpp, vLLM, Colibri) and who starts and stops it today: `llm-orchestrator` (the Docker side), `VllmRuntime` in the app and `llm_host_agent` on Windows. Three pages: models and orchestration, model lifecycle, contracts and rules (with the window that shows every visitor the loaded models and their RAM/VRAM split, `GET /api/local-models`, and the admin's multilevel learning control, `/api/learning`, whose knowledge build the host agent runs and pauses for local reports). Reviewed against the working tree on 2026-11-26, the knowledge build control on 2026-11-28; the files and their hashes are on its Attachments page.
- [message-classification-plan.drawio](message-classification-plan.drawio) — message classification and routing.
- [natural-product-condition-classification.drawio](natural-product-condition-classification.drawio) — product–condition source classification, local rules and the rankings' local model, semantic cache, positive-only scoring and atomic ranking publication. Three pages cover the execution overview, classification details, and contracts/edge cases; notes and source hashes document the local implementation reviewed on 2026-10-22.
- [source-ingestion.drawio](source-ingestion.drawio) — the administrator's new sources (plan 2026-12-14): from the "Surse & Documente" card of the administration page through the upload, the host process, PaddleOCR, the cleaning and the translation to the published text, with what a stop, a retry or a crash does. One page. Checked against the code on 2026-12-14.


The current asynchronous report flow is documented in [report-generation-background.drawio](report-generation-background.drawio), with separate pages for HTTP admission/polling, job lifecycle and provider configuration. It supersedes the synchronous request lifetime in the earlier report diagram. Architecture diagrams for this project are maintained only in draw.io format.
