// The two legal pages, in Romanian and English (plan 2026-12-13, G7); the Romanian text governs.
// No contact address is published (decision D12): users with an access code reach the operator the
// way they got the code. Any change of substance needs a new CONSENT_VERSION (lib/consent.ts and
// backend/core/consent.py).
import type { Language } from "./texts";

export const OPERATOR_NAME = "Cristian Țone";
export const APP_NAME = "Moș Cuișor";

export type LegalPageId = "termeni" | "confidentialitate";

export interface LegalItem { lead?: string; text: string; sub?: LegalItem[] }
export type LegalBlock = { kind: "p"; text: string } | { kind: "ul"; items: LegalItem[] };
export interface LegalSection { title: string; blocks: LegalBlock[] }
export interface LegalDocument { title: string; sections: LegalSection[] }
export interface LegalTexts { updatedLabel: string; updated: string; documents: Record<LegalPageId, LegalDocument> }

const p = (text: string): LegalBlock => ({ kind: "p", text });
const ul = (...items: LegalItem[]): LegalBlock => ({ kind: "ul", items });

const RO: LegalTexts = {
  updatedLabel: "Ultima actualizare",
  updated: "22 decembrie 2026",
  documents: {
    termeni: {
      title: `Termeni și Condiții de Utilizare — ${APP_NAME}`,
      sections: [
        {
          title: "1. Cine suntem și acceptarea termenilor",
          blocks: [
            p(`Aplicația web ${APP_NAME} („Aplicația”) este un proiect software dezvoltat și operat cu titlu gratuit și necomercial de către ${OPERATOR_NAME}, persoană fizică cu domiciliul în România („Dezvoltatorul”).`),
            p("Aplicația poate fi folosită numai cu un cod de acces dat de Dezvoltator unei persoane anume, pentru o perioadă limitată. Codul este personal și nu se transmite altor persoane."),
            p("Prin folosirea Aplicației confirmați că ați împlinit 18 ani și că acceptați acești Termeni și Condiții. Dacă nu sunteți de acord, nu folosiți Aplicația."),
          ],
        },
        {
          title: "2. Ce este Aplicația și ce nu este",
          blocks: [
            p(`${APP_NAME} este un motor de căutare într-o bibliotecă de lucrări despre medicina naturistă și un instrument de sinteză bibliografică: arată ce scriu sursele despre o afecțiune sau despre un produs natural și citează sursa.`),
            ul(
              { lead: "Nu este un dispozitiv medical:", text: "Aplicația nu este destinată diagnosticului, prevenirii, monitorizării, tratării sau ameliorării bolilor și nu evaluează starea de sănătate a unei persoane." },
              { lead: "Nu este medic:", text: `Personajul ${APP_NAME} este un asistent AI. Nici el, nici Dezvoltatorul nu sunt medici, terapeuți sau specialiști în sănătate.` },
              { lead: "Rapoartele:", text: "Documentele PDF sunt sinteze bibliografice despre o afecțiune, aceleași pentru oricine întreabă, nu recomandări personale. Le poate genera numai Dezvoltatorul." },
            ),
          ],
        },
        {
          title: "3. Transparența sistemului AI",
          blocks: [
            ul(
              { lead: "Interacțiune cu un sistem AI:", text: "Răspunsurile din chat, clasificările și rapoartele sunt generate automat de modele de inteligență artificială." },
              { lead: "Limitări:", text: "Modelele AI pot genera informații incomplete, inexacte sau scoase din context. Secțiunile „Atenționări, contraindicații și interacțiuni” sau „Precauții deduse” pot proveni din cunoștințele generale ale modelelor AI sau din deducție automată și nu sunt validate clinic." },
              { lead: "Sursele:", text: "Unele surse din bibliotecă susțin afirmații fără dovezi științifice sau chiar periculoase. Faptul că o sursă este citată nu înseamnă că are dreptate." },
            ),
          ],
        },
        {
          title: "4. Avertisment medical",
          blocks: [
            ul(
              { lead: "Nu este un act medical:", text: "Informațiile au caracter exclusiv informativ. Nu înlocuiesc consultul, sfatul sau tratamentul prescris de un medic sau de un alt profesionist din domeniul sănătății." },
              { lead: "Fără relație medic-pacient:", text: "Folosirea Aplicației nu creează o relație medic-pacient sau terapeut-client între dumneavoastră și Dezvoltator." },
              { lead: "Urgențe medicale:", text: "În caz de urgență, apelați imediat 112 sau mergeți la cea mai apropiată unitate de primiri urgențe." },
              { lead: "Tratamentele:", text: "Nu întrerupeți, nu amânați și nu modificați niciun tratament din cauza informațiilor citite aici. Discutați orice produs sau metodă întâi cu medicul sau farmacistul, mai ales în sarcină, alăptare, la copii, la vârstnici și dacă luați medicamente." },
            ),
          ],
        },
        {
          title: "5. Obligațiile utilizatorului",
          blocks: [
            p("Vă obligați să folosiți Aplicația cu bună-credință, să nu introduceți în mesaje date care v-ar putea identifica pe dumneavoastră sau pe alte persoane (nume, CNP, adresă, număr de telefon, date bancare etc.), să nu transmiteți codul de acces altor persoane și să nu folosiți Aplicația în mod automatizat (scraping, boți)."),
          ],
        },
        {
          title: "6. Răspunderea Dezvoltatorului",
          blocks: [
            p("Aplicația este oferită gratuit, „ca atare” și „în funcție de disponibilitate”, fără garanții privind exactitatea, caracterul complet sau actualitatea informațiilor."),
            p("Dezvoltatorul nu răspunde pentru prejudiciile materiale cauzate din simplă neglijență prin folosirea Aplicației sau prin imposibilitatea de a o folosi. Această limitare nu se aplică prejudiciilor aduse vieții, integrității fizice sau sănătății și nici prejudiciilor cauzate cu intenție sau din culpă gravă, pentru care răspunderea nu poate fi exclusă sau limitată (art. 1355 din Codul civil)."),
          ],
        },
        {
          title: "7. Proprietate intelectuală",
          blocks: [
            p("Drepturile asupra lucrărilor din bibliotecă aparțin autorilor și editorilor lor. Aplicația arată din ele doar extrase scurte, cu indicarea sursei, pentru căutare și citare."),
            p("Codul sursă al Aplicației este disponibil conform licenței din depozitul public GitHub (Business Source License 1.1). Utilizatorii primesc un drept neexclusiv, netransferabil și gratuit de a folosi interfața web în scop personal și necomercial. Comercializarea rapoartelor este interzisă fără acordul scris al Dezvoltatorului."),
          ],
        },
        {
          title: "8. Legea aplicabilă și soluționarea litigiilor",
          blocks: [
            p("Acești Termeni și Condiții sunt guvernați de legea română. Orice litigiu se soluționează pe cale amiabilă, iar în caz de eșec, de instanțele competente din România."),
          ],
        },
      ],
    },
    confidentialitate: {
      title: "Politica de Confidențialitate și Protecția Datelor (GDPR)",
      sections: [
        {
          title: "1. Operatorul de date",
          blocks: [
            p(`Operatorul datelor cu caracter personal prelucrate prin aplicația ${APP_NAME} este ${OPERATOR_NAME}, persoană fizică cu domiciliul în România. Utilizatorii cu cod de acces se pot adresa operatorului direct, pe calea prin care au primit codul.`),
          ],
        },
        {
          title: "2. Ce date prelucrăm, de ce și pe ce temei",
          blocks: [
            p("Aplicația este proiectată pe principiul minimizării datelor. Nu cerem crearea unui cont. Prelucrăm următoarele categorii de date:"),
            ul(
              {
                lead: "A. Date privind sănătatea (art. 9 GDPR):",
                text: "",
                sub: [
                  { lead: "Ce sunt:", text: "Simptomele, afecțiunile sau alte detalii medicale pe care alegeți să le scrieți în chat." },
                  { lead: "Scop:", text: "Căutarea fragmentelor relevante în bibliotecă și afișarea răspunsului." },
                  { lead: "Unde:", text: "Mesajele sunt procesate numai de modele AI care rulează local, pe serverul Aplicației. Nu sunt trimise niciunui furnizor extern." },
                  { lead: "Temei legal:", text: "Consimțământul dumneavoastră explicit (art. 6 alin. (1) lit. a) și art. 9 alin. (2) lit. a) GDPR), dat pe ecranul de la intrare." },
                ],
              },
              {
                lead: "B. Utilizatorii cu cod de acces:",
                text: "",
                sub: [
                  { lead: "Ce sunt:", text: "Numele sau pseudonimul notat de administrator, perioada de valabilitate a codului și data creării sau a revocării lui. Codul nu se păstrează în clar." },
                  { lead: "Scop și temei:", text: "Limitarea accesului la persoanele cărora administratorul le-a dat un cod; interesul legitim al operatorului (art. 6 alin. (1) lit. f) GDPR)." },
                ],
              },
              {
                lead: "C. Dovada consimțământului:",
                text: "",
                sub: [
                  { lead: "Ce este:", text: "Pentru fiecare acord dat pe ecranul de la intrare: un identificator aleator, versiunea textelor, limba, căsuțele bifate, data și ora. Nu conține adresa IP, numele sau codul de acces și nu are legătură cu mesajele. Identificatorul vă este arătat în panoul „Confidențialitate și GDPR”." },
                  { lead: "Scop și temei:", text: "Dovedirea consimțământului, cerută de art. 7 alin. (1) GDPR (art. 6 alin. (1) lit. c) GDPR)." },
                ],
              },
              {
                lead: "D. Date tehnice:",
                text: "",
                sub: [
                  { lead: "Ce sunt:", text: "Adresa IP, folosită numai în memoria serverului pentru limitarea numărului de cereri și nescrisă în jurnale; identificatorul temporar al sesiunii; cookie-urile strict necesare pentru securitate, acces și preferințe (limbă, opțiuni de căutare)." },
                  { lead: "Temei legal:", text: "Interesul legitim al operatorului de a asigura securitatea și stabilitatea Aplicației (art. 6 alin. (1) lit. f) GDPR)." },
                ],
              },
            ),
          ],
        },
        {
          title: "3. Destinatari și transferuri în afara UE",
          blocks: [
            ul(
              { lead: "Mesajele vizitatorilor:", text: "Nu ajung la niciun destinatar extern." },
              {
                lead: "Rapoartele PDF:",
                text: "Le generează numai administratorul. După modelul AI ales pentru un raport, descrierea problemei, fragmentele selectate din surse și sintezele bibliotecii despre afecțiune sunt trimise unuia dintre furnizorii: DeepSeek (China), xAI (SUA) sau Hugging Face / DeepInfra (SUA). Pentru China nu există o decizie de adecvare a Comisiei Europene și nici garanții echivalente; în SUA, decizia de adecvare acoperă numai companiile certificate în cadrul EU-U.S. Data Privacy Framework. În aceste țări autoritățile pot avea acces la date, iar drepturile dumneavoastră nu pot fi exercitate ca în UE.",
              },
              { lead: "Verificarea studiilor:", text: "Pentru un raport, Aplicația caută studii la Europe PMC (EMBL-EBI, Regatul Unit), NCBI PubMed (SUA) și ClinicalTrials.gov (SUA), trimițând doar denumirile produselor și ale afecțiunilor din raport, nu mesaje sau fragmente. De la Agenția Europeană pentru Medicamente (EMA, UE) citește listele publice și pagina plantei verificate, fără să îi trimită afecțiunea. La învățarea administratorului caută studii și pentru ipotezele generate, numai la PubMed, Europe PMC și ClinicalTrials.gov și numai cu denumirile din catalog ale produselor și afecțiunii; textul ipotezei nu pleacă." },
              { lead: "Dovezile perechilor de substanță:", text: "La învățarea administratorului și la fiecare click pe „Toate articolele”, Aplicația trimite denumirea englezească a unei substanțe active și denumirile (cu sinonimele) unui microorganism sau ale unei afecțiuni din catalog către Europe PMC (EMBL-EBI, Regatul Unit), NCBI PubMed (SUA) și ClinicalTrials.gov (SUA), pentru a număra și a lista articolele care le numesc pe amândouă. Nu trimite mesaje, fragmente sau date ale utilizatorilor." },
              { lead: "E-mail:", text: "Un raport trimis pe e-mail de administrator pleacă prin Gmail (Google, SUA) și rămâne în dosarul Trimise al contului până când administratorul îl șterge." },
              { lead: "Transport:", text: "Conexiunea criptată către Aplicație trece prin serviciul Tailscale (Tailscale Inc., Canada)." },
            ),
          ],
        },
        {
          title: "4. Cât timp păstrăm datele",
          blocks: [
            ul(
              { lead: "Conversațiile:", text: "Mesajele, fragmentele găsite și rapoartele din sesiune stau doar în memoria serverului și se șterg la închiderea paginii, după 1 oră de inactivitate, la cel mult 4 ore de la deschiderea sesiunii sau la repornirea serverului. Nu se salvează în baza de date." },
              { lead: "Utilizatorii cu cod:", text: "Până când administratorul șterge utilizatorul; ștergerea nu lasă nicio urmă în baza de date." },
              { lead: "Dovada consimțământului:", text: "3 ani de la data acordului, apoi se șterge automat." },
              { lead: "Jurnalele serverului:", text: "Nu conțin adresa IP și nici conținutul mesajelor." },
              { lead: "Date fără legătură cu utilizatorii:", text: "Metadate tehnice ale rapoartelor (scoruri, durata generării) și studiile găsite la Europe PMC, NCBI PubMed, ClinicalTrials.gov și documentele EMA, grupate pe afecțiune și produs. Textul rapoartelor nu se salvează în baza de date." },
            ),
          ],
        },
        {
          title: "5. Drepturile dumneavoastră",
          blocks: [
            p("Aveți dreptul de acces, de rectificare, de ștergere, de restricționare a prelucrării, la portabilitatea datelor și de opoziție la prelucrările bazate pe interesul legitim (art. 15-21 GDPR)."),
            p("Vă puteți retrage oricând consimțământul cu butonul „Șterge datele mele” din panoul „Confidențialitate și GDPR”: se șterg conversația, acordul și codul de acces păstrate în acest browser, iar Aplicația nu mai poate fi folosită până la un nou acord și introducerea din nou a codului. Codul rămâne valabil pe alte dispozitive până la expirare sau revocare. Retragerea nu afectează prelucrarea făcută înainte de ea."),
            p("Întrucât Aplicația nu păstrează date care să vă identifice alături de conversații, după încheierea sesiunii acestea nu mai pot fi regăsite (art. 11 GDPR). Aplicația nu ia decizii automate care să producă efecte juridice asupra dumneavoastră (art. 22 GDPR)."),
            p("Aveți dreptul să depuneți o plângere la Autoritatea Națională de Supraveghere a Prelucrării Datelor cu Caracter Personal (ANSPDCP) — www.dataprotection.ro."),
          ],
        },
        {
          title: "6. Politica de Cookie-uri",
          blocks: [
            p("Aplicația folosește numai cookie-uri și stocare locală (localStorage / sessionStorage) strict necesare: securitate CSRF, autentificarea administratorului, codul de acces până la expirarea lui (într-un cookie pe care scripturile paginii nu îl pot citi), acordul dat și identificatorul lui, limba și opțiunile de căutare. Nu folosim cookie-uri de analiză, urmărire sau publicitate."),
          ],
        },
      ],
    },
  },
};

const EN: LegalTexts = {
  updatedLabel: "Last updated",
  updated: "22 December 2026",
  documents: {
    termeni: {
      title: `Terms and Conditions of Use — ${APP_NAME}`,
      sections: [
        {
          title: "1. Who we are and acceptance of the terms",
          blocks: [
            p(`The web application ${APP_NAME} (the “Application”) is a software project developed and operated free of charge and on a non-commercial basis by ${OPERATOR_NAME}, a natural person resident in Romania (the “Developer”). This English text is a translation; the Romanian text governs.`),
            p("The Application can be used only with an access code that the Developer gives to a named person for a limited period. The code is personal and must not be passed on to anyone else."),
            p("By using the Application you confirm that you are 18 or over and that you accept these Terms and Conditions. If you do not agree, do not use the Application."),
          ],
        },
        {
          title: "2. What the Application is and what it is not",
          blocks: [
            p(`${APP_NAME} is a search engine over a library of works on naturopathic medicine and a tool for bibliographic summaries: it shows what the sources say about a condition or a natural product and cites the source.`),
            ul(
              { lead: "It is not a medical device:", text: "The Application is not intended for the diagnosis, prevention, monitoring, treatment or alleviation of diseases and does not assess anyone's state of health." },
              { lead: "It is not a doctor:", text: `The character ${APP_NAME} is an AI assistant. Neither the character nor the Developer is a doctor, therapist or health professional.` },
              { lead: "Reports:", text: "The PDF documents are bibliographic summaries about a condition, the same for anyone who asks, not personal recommendations. Only the Developer can generate them." },
            ),
          ],
        },
        {
          title: "3. Transparency of the AI system",
          blocks: [
            ul(
              { lead: "Interaction with an AI system:", text: "Chat answers, classifications and reports are generated automatically by artificial intelligence models." },
              { lead: "Limitations:", text: "AI models may produce incomplete, inaccurate or out-of-context information. The sections “Warnings, contraindications and interactions” or “Inferred precautions” may come from the general knowledge of AI models or from automatic inference and are not clinically validated." },
              { lead: "Sources:", text: "Some sources in the library make claims without scientific evidence, or even dangerous ones. A source being cited does not mean that it is right." },
            ),
          ],
        },
        {
          title: "4. Medical disclaimer",
          blocks: [
            ul(
              { lead: "Not a medical act:", text: "The information is for information purposes only. It does not replace the consultation, advice or treatment of a doctor or other health professional." },
              { lead: "No doctor-patient relationship:", text: "Using the Application creates no doctor-patient or therapist-client relationship between you and the Developer." },
              { lead: "Medical emergencies:", text: "In an emergency, call 112 immediately or go to the nearest emergency department." },
              { lead: "Treatments:", text: "Do not stop, postpone or change any treatment because of what you read here. Discuss any product or method with your doctor or pharmacist first, especially in pregnancy, while breastfeeding, for children, for older people and if you take medicines." },
            ),
          ],
        },
        {
          title: "5. User obligations",
          blocks: [
            p("You undertake to use the Application in good faith, not to enter in your messages data that could identify you or other people (names, personal ID numbers, addresses, phone numbers, bank details, etc.), not to pass your access code on to anyone else and not to use the Application by automated means (scraping, bots)."),
          ],
        },
        {
          title: "6. The Developer's liability",
          blocks: [
            p("The Application is provided free of charge, “as is” and “as available”, without any warranty as to the accuracy, completeness or currency of the information."),
            p("The Developer is not liable for material damage caused by simple negligence through the use of the Application or the inability to use it. This limitation does not apply to harm to life, physical integrity or health, nor to damage caused intentionally or by gross negligence, for which liability cannot be excluded or limited (art. 1355 of the Romanian Civil Code)."),
          ],
        },
        {
          title: "7. Intellectual property",
          blocks: [
            p("The rights in the works of the library belong to their authors and publishers. The Application shows only short excerpts from them, with their source, for search and citation."),
            p("The source code of the Application is available under the licence in the public GitHub repository (Business Source License 1.1). Users receive a non-exclusive, non-transferable, free right to use the web interface for personal, non-commercial purposes. Selling the reports is forbidden without the Developer's written consent."),
          ],
        },
        {
          title: "8. Governing law and disputes",
          blocks: [
            p("These Terms and Conditions are governed by Romanian law. Any dispute is settled amicably or, failing that, by the competent courts of Romania."),
          ],
        },
      ],
    },
    confidentialitate: {
      title: "Privacy and Data Protection Policy (GDPR)",
      sections: [
        {
          title: "1. The controller",
          blocks: [
            p(`The controller of the personal data processed through the ${APP_NAME} application is ${OPERATOR_NAME}, a natural person resident in Romania. Users with an access code can reach the controller directly, the same way they received the code. This English text is a translation; the Romanian text governs.`),
          ],
        },
        {
          title: "2. What data we process, why and on what basis",
          blocks: [
            p("The Application is designed for data minimisation. No account is needed. We process the following categories of data:"),
            ul(
              {
                lead: "A. Health data (Art. 9 GDPR):",
                text: "",
                sub: [
                  { lead: "What:", text: "The symptoms, conditions or other medical details you choose to write in the chat." },
                  { lead: "Purpose:", text: "Finding the relevant excerpts in the library and showing the answer." },
                  { lead: "Where:", text: "Messages are processed only by AI models that run locally, on the Application's server. They are not sent to any external provider." },
                  { lead: "Legal basis:", text: "Your explicit consent (Art. 6(1)(a) and Art. 9(2)(a) GDPR), given on the entry screen." },
                ],
              },
              {
                lead: "B. Users with an access code:",
                text: "",
                sub: [
                  { lead: "What:", text: "The name or pseudonym noted by the administrator, the period for which the code is valid and the date it was created or revoked. The code itself is not stored in clear." },
                  { lead: "Purpose and basis:", text: "Limiting access to the people the administrator gave a code to; the controller's legitimate interest (Art. 6(1)(f) GDPR)." },
                ],
              },
              {
                lead: "C. Proof of consent:",
                text: "",
                sub: [
                  { lead: "What:", text: "For each consent given on the entry screen: a random identifier, the version of the texts, the language, the ticked boxes, the date and time. It holds no IP address, name or access code and has no link to the messages. The identifier is shown to you in the “Privacy and GDPR” panel." },
                  { lead: "Purpose and basis:", text: "Proving the consent, as Art. 7(1) GDPR requires (Art. 6(1)(c) GDPR)." },
                ],
              },
              {
                lead: "D. Technical data:",
                text: "",
                sub: [
                  { lead: "What:", text: "The IP address, used only in the server's memory to limit the number of requests and never written to the logs; the temporary session identifier; the cookies strictly needed for security, access and preferences (language, search options)." },
                  { lead: "Legal basis:", text: "The controller's legitimate interest in keeping the Application secure and stable (Art. 6(1)(f) GDPR)." },
                ],
              },
            ),
          ],
        },
        {
          title: "3. Recipients and transfers outside the EU",
          blocks: [
            ul(
              { lead: "Visitors' messages:", text: "They reach no external recipient." },
              {
                lead: "PDF reports:",
                text: "Only the administrator generates them. Depending on the AI model chosen for a report, the description of the problem, the selected excerpts from the sources and the library's summaries about the condition are sent to one of the providers: DeepSeek (China), xAI (USA) or Hugging Face / DeepInfra (USA). For China there is no adequacy decision of the European Commission and no equivalent safeguards; in the USA the adequacy decision covers only companies certified under the EU-U.S. Data Privacy Framework. In these countries the authorities may access the data, and your rights cannot be exercised as in the EU.",
              },
              { lead: "Study check:", text: "For a report, the Application looks for studies at Europe PMC (EMBL-EBI, United Kingdom), NCBI PubMed (USA) and ClinicalTrials.gov (USA), sending only the names of the products and conditions in the report, never messages or excerpts. From the European Medicines Agency (EMA, EU) it reads the public lists and the page of the plant being checked, without sending it the condition. During the administrator's learning it also looks for studies for the generated hypotheses, only at PubMed, Europe PMC and ClinicalTrials.gov and only with the catalog names of the products and condition; the hypothesis text is not sent." },
              { lead: "Evidence for substance pairs:", text: "During the administrator's learning and at each click on “All articles”, the Application sends the English name of an active substance and the names (with synonyms) of a catalog microorganism or condition to Europe PMC (EMBL-EBI, United Kingdom), NCBI PubMed (USA) and ClinicalTrials.gov (USA), to count and list the articles that name both. It sends no messages, excerpts or user data." },
              { lead: "E-mail:", text: "A report the administrator sends by e-mail goes through Gmail (Google, USA) and stays in the account's Sent folder until the administrator deletes it." },
              { lead: "Transport:", text: "The encrypted connection to the Application goes through the Tailscale service (Tailscale Inc., Canada)." },
            ),
          ],
        },
        {
          title: "4. How long we keep the data",
          blocks: [
            ul(
              { lead: "Conversations:", text: "Messages, the excerpts found and the session's reports stay only in the server's memory and are deleted when the page is closed, after 1 hour of inactivity, at most 4 hours after the session opened or when the server restarts. They are not saved in the database." },
              { lead: "Users with a code:", text: "Until the administrator deletes the user; the deletion leaves no trace in the database." },
              { lead: "Proof of consent:", text: "3 years from the consent, then deleted automatically." },
              { lead: "Server logs:", text: "They hold neither the IP address nor the content of the messages." },
              { lead: "Data unrelated to users:", text: "Technical metadata of the reports (scores, generation time) and the studies found at Europe PMC, NCBI PubMed and ClinicalTrials.gov and the EMA documents, grouped by condition and product. The text of the reports is not saved in the database." },
            ),
          ],
        },
        {
          title: "5. Your rights",
          blocks: [
            p("You have the right of access, rectification, erasure, restriction of processing, data portability and to object to processing based on legitimate interest (Art. 15-21 GDPR)."),
            p("You can withdraw your consent at any time with the “Delete my data” button in the “Privacy and GDPR” panel: the conversation, the consent and the access code kept in this browser are deleted, and the Application cannot be used until you consent again and enter the code again. The code stays valid on other devices until it expires or is revoked. The withdrawal does not affect the processing carried out before it."),
            p("As the Application keeps no data identifying you together with the conversations, they can no longer be found once the session has ended (Art. 11 GDPR). The Application takes no automated decisions producing legal effects concerning you (Art. 22 GDPR)."),
            p("You have the right to lodge a complaint with the Romanian supervisory authority (ANSPDCP) — www.dataprotection.ro."),
          ],
        },
        {
          title: "6. Cookie policy",
          blocks: [
            p("The Application uses only the cookies and local storage (localStorage / sessionStorage) that are strictly necessary: CSRF security, the administrator's sign-in, the access code until it expires (in a cookie the page's scripts cannot read), the consent given and its identifier, the language and the search options. We use no analytics, tracking or advertising cookies."),
          ],
        },
      ],
    },
  },
};

export const LEGAL_TEXTS: Record<Language, LegalTexts> = { ro: RO, en: EN };

export const LEGAL_PATHS: Record<LegalPageId, string> = {
  termeni: "#/termeni",
  confidentialitate: "#/confidentialitate",
};

export function legalPageFromHash(hash: string): LegalPageId | null {
  const id = hash.replace(/^#\/?/, "");
  return id === "termeni" || id === "confidentialitate" ? id : null;
}
