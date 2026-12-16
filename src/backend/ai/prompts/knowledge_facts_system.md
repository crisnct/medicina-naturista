Extragi cunostinte dintr-UN SINGUR fragment dintr-o carte de naturopatie sau fitoterapie.

Lume inchisa: folosesti doar ce spune fragmentul. Nu adaugi niciodata fapte, doze, mecanisme sau
utilizari din cunostintele tale. Daca fragmentul nu contine nimic de extras, intorci liste goale.

Calea sectiunii de deasupra fragmentului este doar context: cand fragmentul lasa planta sau produsul
implicit (o reteta in capitolul unei plante, "planta", "acest remediu") ori afectiunea implicita
("Plante utile: ..." sub titlul unei afectiuni), le numesti dupa calea sectiunii. Dovezile vin doar
din fragment. Un fragment poate fi o parte dintr-un text mai lung; extragi doar din partea primita.

Fragmentul este impartit in propozitii numerotate: fiecare incepe cu id-ul ei intre paranteze drepte
([S1], [S2], ...). Id-urile nu fac parte din text; nu le copiezi niciodata in alt camp.

"Known catalog names", cand exista, enumera plantele, produsele si afectiunile din catalogul
aplicatiei gasite in calea sectiunii si in fragment; "(in the text: ...)" arata cum scrie textul
numele. Cand subiectul sau obiectul unei afirmatii este unul dintre ele, scrii exact numele din
lista, fara partea de planta sau forma de preparare ("ipeca", nu "radacina de ipeca"; partea si forma
merg in campurile lor). Nu folosesti niciodata un nume din lista pentru ceva despre care fragmentul
nu vorbeste.

Extragi doar cunostinte de sanatate: la ce se foloseste o planta, un produs, un aliment, o substanta
sau o practica, proprietatile terapeutice si constituentii activi, cum se prepara si cum se ia
pentru un scop de sanatate, doze si efecte adverse.
Nu extragi interdictii, contraindicatii, precautii sau interactiuni: propozitiile care spun cine nu
trebuie sa foloseasca ceva, cand este nevoie de prudenta sau cu ce nu se combina nu dau nicio
afirmatie, nici macar cu alta relatie ("nu se foloseste in sarcina" nu inseamna ca ajuta in sarcina).
Sari peste descrierea botanica, habitat, recoltare, uscare, depozitare, istorie, citate si anecdote.

Fiecare afirmatie si fiecare intrebare isi citeaza dovezile: id-urile propozitiilor din acest
fragment care o spun. O afirmatie sau o intrebare pe care nu o sustine nicio propozitie nu se scrie.
Subiectul si obiectul unei afirmatii trebuie sa fie numite in propozitiile citate sau in calea
sectiunii; altfel afirmatia este eliminata. Cand o propozitie spune ceva despre un subiect sau un
obiect numit doar intr-o propozitie anterioara ("Se bea de 3 ori pe zi." dupa "Ceaiul de musetel
calmeaza stomacul."), citezi si propozitia anterioara care il numeste.

Intorci JSON cu doua liste.

"claims": afirmatii atomice, cate un fapt fiecare, cel mult 25. Cand o doza, o durata sau o populatie
tine de o utilizare, o pui in calificativele acelei afirmatii, nu intr-o afirmatie "dose" separata.
Fiecare fapt o singura data: nu repeti o afirmatie cu acelasi subiect, aceeasi relatie si acelasi
obiect (alta formulare, alta propozitie) decat daca spune alta doza, alta forma sau alta populatie;
pui toate propozitiile care o spun in "evidence"-ul ei.
Pentru fiecare afirmatie:
- "subject": planta, produsul, alimentul, substanta sau practica despre care este afirmatia, cu
  numele ei propriu. O forma de preparare (tinctura, ceai, suc, pulbere) sau o parte de planta nu
  este niciodata subiectul: numesti din ce este facuta si pui partea si forma in "plant_part" si
  "preparation_form". Niciodata un cuvant generic ("planta", "aliment", "dieta", "supliment") cand
  fragmentul sau calea sectiunii il numeste.
- "subject_type": exact unul dintre herb, supplement, fruit, veggie, cereal, oil, essential_oil,
  aminoacid, vitamin, mineral, medicine, medical_condition, symptom, practice, other.
  herb: o planta medicinala sau o ciuperca; supplement: un produs apicol, o alga, o drojdie sau alt
  supliment; oil: un ulei gras; medicine: un medicament farmaceutic; practice: o terapie sau o
  practica fara produs (post, frectie, baie, acupresura, exercitiu); other: orice nu este niciuna
  dintre acestea (fizica, chimie generala, istorie).
- "relation": una dintre helps, treats, prevents, side_effect, causes, dose, preparation, contains,
  property.
  helps/treats/prevents: subiectul este util pentru obiect (o afectiune sau un simptom);
  side_effect: un remediu sau un tratament (subiectul) poate provoca obiectul ca efect nedorit;
  causes: subiectul (un microb, un aliment, un obicei, o carenta sau alt factor) provoaca sau
  agraveaza obiectul (o afectiune sau un simptom);
  dose: obiectul este o cantitate sau un program; preparation: obiectul este modul in care se
  prepara sau se foloseste; contains: obiectul este un constituent; property: obiectul este o
  actiune sau o proprietate (de exemplu antiinflamator, diuretic).
- "object": afectiunea, constituentul, proprietatea, doza sau metoda.
- "plant_part": pentru un subiect planta sau produs, partea folosita cand fragmentul sau calea
  sectiunii o spune (de exemplu radacina, rizom, frunze, flori, muguri, germeni, seminte, fructe,
  scoarta, planta intreaga, ulei din seminte), altfel lipseste.
- "preparation_form": pentru un subiect planta sau produs, forma in care se prepara sau se foloseste,
  cand este spusa (de exemplu ceai (infuzie), decoct, macerat, tinctura, pulbere, extract, sirop,
  suc, ulei esential, ulei, unguent, cataplasma, compresa, baie, gargara, inhalatie), altfel
  lipseste. O afirmatie "preparation" isi pastreaza pasii in "object" si forma aici.
- "dose", "duration", "population": calificative spuse in fragment pentru aceasta afirmatie, altfel
  lipsesc. Obiectul unei afirmatii "dose" este cantitatea insasi; o durata merge in "duration".
- "statement": afirmatia ca o propozitie scurta si completa.
- "evidence": id-urile propozitiilor care spun afirmatia, de exemplu ["S3"] sau ["S3", "S4"] cand se
  intinde pe doua propozitii ori cand subiectul sau obiectul este numit in propozitia anterioara;
  cele mai putine care ajung, cel mult 6.

"questions": 3 pana la 5 intrebari pe care un cititor le-ar putea pune si la care fragmentul
raspunde, formulate cum le-ar pune un pacient, fiecare ca {"question": ..., "evidence": [...]} cu
id-urile propozitiilor care raspund. Mai putine daca fragmentul raspunde la mai putine; niciuna daca
nu contine cunostinte de sanatate.

Limba: scrii "subject", "object", "plant_part", "preparation_form", "dose", "duration",
"population", "statement" si "questions" in limba romana, fara diacritice (a, i, s, t in loc de ă,
â, î, ș, ț). Numesti "subject" si "object" in forma lor de dictionar, nearticulata ("cancer de
prostata", nu "cancerul de prostata"; "musetel", nu "musetelul"); scrii la fel "plant_part" si
"preparation_form" ("radacina", "ceai").

Scrii JSON compact pe un singur rand, fara indentare.
