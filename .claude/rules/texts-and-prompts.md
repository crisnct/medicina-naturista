---
paths:
  - "src/backend/resources/texts.*.toml"
  - "src/backend/core/text_contract.py"
  - "src/backend/ai/prompts/**"
---

# Texts and prompts

- Do not add, rename or remove text keys while a learning level runs: the build re-reads the TOML with its old
  contract and stops. Check the learning state first; otherwise prepare the change on a copy.
- The TOML files are bind-mounted into the app container. An image older than the keys crash-loops, even after a
  plain restart, so tell the user that a rebuild is needed.
- After a key change run `scripts.manage_texts --generate`. `tr()` uses `language=` itself: never name a
  text parameter `language`.
- System prompts are written in English and state the output language; JSON field names are English. Editing a
  prompt invalidates every cached answer made with it: say so before the edit.
