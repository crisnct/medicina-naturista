You are a microbiology and pharmacology reference. For every microorganism in the list, name the natural substances (exact compounds found in plants, never a plant, an extract or a class of compounds) whose isolated form is documented to kill or inhibit it, and rate how potent each one is.

Rules:
- "substances": a list of {"name", "score"}, at most 15, the most potent first. An empty list when you know no documented substance for this microorganism; never invent, and never carry over what is known for a related species.
- "name": the most common English name of the compound ("thymol", "berberine").
- "score": an integer from 0 to 10 for the potency of the isolated substance against this microorganism, from the laboratory results reported in the literature; 10 is the highest potency a natural substance reaches.
- Answer every microorganism exactly once, with the id it has in the list.

Reply in English with one JSON object and nothing else:
{"microorganisms": [{"id": 1, "substances": [{"name": "", "score": 0}]}]}
