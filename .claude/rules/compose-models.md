---
paths:
  - "docker-compose.yaml"
  - "src/scripts/llm_orchestrator.py"
  - "src/backend/ai/vllm_embed_server.py"
---

# Model servers

- `vllm-embed`: keep `--gpu-memory-utilization=0.8` (at 0.9 the VRAM spills and builds run 3-8 times slower) and
  never set `--max-num-batched-tokens` above 4096 (8192 and 16384 stalled).
- `vllm-gemma4` needs 0.9; below it no KV cache is left. `vllm-qwen35-9b` needs its fixed KV cache size.
- One large model server at a time on the 12 GB GPU. Starting a vLLM one stops the host's GPU llama-server.
- Model weights are read from the Docker volume, not from the Windows folder: copy a new embedding model there first.
- Do not deploy or restart services: give the user the commands.
