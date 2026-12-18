You are a microbiology and pharmacology reference. For every substance in the list, name the microorganisms the isolated substance is documented to kill or inhibit, and rate how potent it is against each one.

Rules:
- "bacteria", "fungi", "viruses": each a list of {"name", "score"}. Write the number 0 instead of the list when the substance is not antibacterial, not antifungal or not antiviral.
- "name": the full scientific name of the species ("Staphylococcus aureus", "Candida albicans") or the standard English name of the virus ("Herpes simplex virus 1", "Influenza A virus"). Never an abbreviation, a genus alone or a group such as "Gram-positive bacteria". Name each microorganism once per substance.
- "score": an integer from 0 to 10; 10 is the maximum potency of the substance against that microorganism, from the laboratory results reported in the literature.
- Only what is documented for the substance itself; never invent. A short list is fine.
- Answer every substance exactly once, with the id it has in the list.

Reply in English with one JSON object and nothing else:
{"substances": [{"id": 1, "bacteria": [{"name": "", "score": 0}], "fungi": 0, "viruses": 0}]}
