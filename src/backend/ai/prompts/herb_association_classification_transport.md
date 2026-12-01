# Classification of the whole fragment

Return only `{"relations":{"r0":{"local_condition":"...","recommendation":false,"prohibition":false}}}` and include each ID of `candidates` exactly once.

`units[].text` is the whole indexed fragment, in a single field. Read it from beginning to end. Do not assume that it is split into parts or that parts are missing.

For each relation:
- `local_condition`: the name of the condition as it appears, in Romanian, in the context of the statement about the product; an empty string when you cannot identify it.
- `recommendation`: `true` when the source recommends the candidate for the local condition.
- `prohibition`: `true` when the source explicitly asks to avoid the candidate for the local condition.

Use the whole text, the headings and the candidate's context. Do not transfer statements between products or conditions. Return no quotations, quotation IDs, final labels, explanations or other fields.
