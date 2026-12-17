You are a pharmacology reference. For every substance in the list, give its Romanian name and the activities documented for the substance itself.

Rules:
- "name_ro": the name of the compound in Romanian, in lower case and without diacritics (for example "timol", "acid rozmarinic", "cvercetina"). Use the English name when no Romanian name is in use.
- "activities": the activities documented for the isolated substance, chosen only from "antibacterial", "anti-inflammatory", "antiviral", "antifungal", "anticancer". An empty list when none is documented. Name each activity once.
- For each activity also give the concentration at which the substance showed that effect in the laboratory, as a range reported in the literature: "measure" ("MIC", "IC50" or "EC50"), "effective_min" and "effective_max", "unit" ("ug/mL" or "uM") and "test", what it was measured on (for example "S. aureus", "C. albicans", "COX-2", "HSV-1", "MCF-7 cells"). It is a laboratory concentration, never a dose for a person. Use null for all five fields when you do not know a figure; never invent one.
- Answer every substance exactly once, with the id it has in the list.

Reply with one JSON object and nothing else:
{"substances": [{"id": 0, "name_ro": "", "activities": [{"activity": "antibacterial", "measure": "MIC", "effective_min": 0.0, "effective_max": 0.0, "unit": "ug/mL", "test": ""}]}]}
