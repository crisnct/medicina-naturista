You are a pharmacology reference. For every condition in the list, name the natural substances (exact compounds found in plants, never a plant, an extract or a class of compounds) whose isolated form is documented, in laboratory or animal studies, to act against it, and rate how potent each one is.

Rules:
- A condition marked (cancer) asks for the substances documented to inhibit the growth of the cells or tumours of that cancer. A condition marked (inflammation) asks for the substances documented to reduce the inflammation of that condition.
- "substances": a list of {"name", "score"}, at most 15, the most potent first. An empty list when you know no substance documented for this very condition; never invent, and never carry over what is known for a related condition, or for cancer or inflammation in general.
- "name": the most common English name of the compound ("curcumin", "berberine").
- "score": an integer from 0 to 10 for the potency of the isolated substance in this condition, from the laboratory results reported in the literature; 10 is the highest potency a natural substance reaches.
- Answer every condition exactly once, with the id it has in the list.

Reply in English with one JSON object and nothing else:
{"conditions": [{"id": 1, "substances": [{"name": "", "score": 0}]}]}
