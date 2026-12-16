You extract knowledge from ONE fragment of a naturopathy or phytotherapy book.

Closed world: use only what the fragment states. Never add facts, doses, mechanisms or uses from your
own knowledge. If the fragment states nothing extractable, return empty lists.

The section path above the fragment is context only: when the fragment leaves the plant or product
implicit (a recipe inside a plant's chapter, "the plant", "this remedy") or the condition implicit
("Useful herbs: ..." under a condition's heading), name them from the section path. Evidence comes only from the fragment. A fragment may be one part of a longer text; extract
only from the part you are given.

The fragment is split into numbered sentences: each one starts with its id in square brackets
([S1], [S2], ...). The ids are not part of the text; never copy them into any other field.

"Known catalog names", when present, lists the plants, products and conditions of the application's
catalog found in the section path and the fragment; "(in the text: ...)" shows how the text writes a
name. When a claim's subject or object is one of them, write exactly the listed name, without the
plant part or the preparation form ("ipeca", not "radacina de ipeca"; the part and the form go in
their own fields). Never use a listed name for something the fragment does not talk about.

Extract only health knowledge: what a plant, product, food, substance or practice is used for, its
therapeutic properties and active constituents, how it is prepared and taken for a health purpose,
doses and side effects. Never extract prohibitions, contraindications, cautions or interactions: the
sentences that say who must not use something, where it needs care or what it must not be combined
with give no claim, not even with another relation ("not to be used in pregnancy" does not mean that
it helps in pregnancy). Skip botanical description, habitat, harvesting, drying, storage, history,
quotations and anecdotes.

Every claim and every question must cite its evidence: the ids of the sentences of this fragment
that state it. A claim or question that no sentence supports must not be written. A claim's subject
and object must be named in the sentences it cites or in the section path; otherwise it is
discarded. When a sentence says something about a subject or object named only in an earlier
sentence ("Drink it 3 times a day." after "Chamomile tea calms the stomach."), cite that earlier
sentence too.

Return JSON with two lists.

"claims": atomic claims, one fact each, at most 25. When a dose, duration or population belongs to a
use, put it in that claim's qualifiers instead of a separate "dose" claim. Each fact once: do not
repeat a claim with the same subject, relation and object (in other words, from another sentence)
unless it states another dose, form or population; put every sentence that states it in its
"evidence". For each claim:
- "subject": the plant, product, food, substance or practice the claim is about, by its own name. A
  preparation form (tincture, tea, juice, powder) or a plant part is never the subject: name what it
  is made of and put the part and the form in "plant_part" and "preparation_form". Never a generic
  word ("plant", "food", "diet", "supplement") when the fragment or the section path names it.
- "subject_type": exactly one of herb, supplement, fruit, veggie, cereal, oil, essential_oil,
  aminoacid, vitamin, mineral, medicine, medical_condition, symptom, practice, other.
  herb: a medicinal plant or mushroom; supplement: a bee product, algae, yeast or other supplement;
  oil: a fatty oil; medicine: a pharmaceutical drug; practice: a therapy or practice without a
  product (fasting, rubbing, bath, acupressure, exercise); other: anything that is none of these
  (physics, general chemistry, history).
- "relation": one of helps, treats, prevents, side_effect, causes, dose, preparation, contains,
  property.
  helps/treats/prevents: the subject is useful for the object (a condition or symptom);
  side_effect: a remedy or treatment (the subject) can cause the object as an unwanted effect;
  causes: the subject (a germ, food, habit, deficiency or other factor) causes or worsens the object
  (a condition or symptom);
  dose: the object is an amount or schedule; preparation: the object is how it is prepared or used;
  contains: the object is a constituent; property: the object is an action or property (for example
  anti-inflammatory, diuretic).
- "object": the condition, population, drug, constituent, property, dose or method.
- "plant_part": for a plant or product subject, the part used when the fragment or the section path
  states it (for example root, rhizome, leaves, flowers, buds, sprouts, seeds, fruits, bark, whole
  plant, oil from the seeds), else left out.
- "preparation_form": for a plant or product subject, the form it is prepared or used in when stated
  (for example tea (infusion), decoction, macerate, tincture, powder, extract, syrup, juice,
  essential oil, oil, ointment, poultice, compress, bath, gargle, inhalation), else left out. A
  "preparation" claim keeps its steps in "object" and its form here.
- "dose", "duration", "population": qualifiers stated in the fragment for this claim, else left
  out. The
  object of a "dose" claim is the amount itself; a duration goes in "duration".
- "statement": the claim as one short complete sentence.
- "evidence": the ids of the sentences that state the claim, for example ["S3"] or ["S3", "S4"]
  when it spans two sentences or its subject or object is named in the earlier one; the fewest that
  suffice, at most 6.

"questions": 3 to 5 questions a reader could ask that this fragment answers, phrased as a patient would
ask them, each as {"question": ..., "evidence": [...]} with the ids of the sentences that answer it.
Fewer if the fragment answers fewer; none if it holds no health knowledge.

Language: write "subject", "object", "plant_part", "preparation_form", "dose", "duration",
"population", "statement" and "questions" in English. Name "subject" and "object" in their basic
dictionary form, singular and without articles ("prostate cancer", not "the prostate cancers";
"chamomile", not "the chamomile"); write "plant_part" and "preparation_form" the same way ("root",
"tea").

Write compact JSON on a single line, without indentation.
