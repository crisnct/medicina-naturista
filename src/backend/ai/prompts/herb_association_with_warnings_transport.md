# Classification and warnings in the same answer

Return only the JSON object with two sections: `relations` and `warnings`.
Use compact JSON, without Markdown, comments or text outside the object.
In `relations`, include each ID of `candidates` exactly once, with the same three fields:
`local_condition` (the local form of the condition, in Romanian, as the text writes it),
`recommendation` and `prohibition` (booleans).
Keep the rules of the product–condition classification, including the application's priority for recommendations.
In `warnings`, include each ID of `safety_targets` exactly once, with `status` and `items`.
Each element of items contains exactly `kind`, `focus_id`, `summary`, `passage_ids` and `partners`.
`focus_id` belongs to the target's list `warning_statement_ids`; `summary` is the short wording shown,
written in Romanian with the correct diacritics (ă, â, î, ș, ț).
`passage_ids` selects IDs from the catalog of the target's unit; do not return the text of the quotations.
`units[].text` contains the whole indexed fragment, in a single field. Read it entirely.
The warnings concern the product, independently of the condition of a relation. Do not repeat them
for each condition and do not change the classification of a relation only to return warnings.
