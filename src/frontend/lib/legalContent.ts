// The two legal pages, in Romanian only (the law that governs them is Romanian). Fill in the
// operator's name and the contact address below; they are shown as placeholders until then.
export const OPERATOR_NAME = "Cristian Țone";
export const CONTACT_EMAIL = "drcuisor@gmail.com";
export const LAST_UPDATED = "10 decembrie 2026";

export type LegalPageId = "termeni" | "confidentialitate";

export interface LegalItem { lead?: string; text: string; sub?: LegalItem[] }
export type LegalBlock = { kind: "p"; text: string } | { kind: "ul"; items: LegalItem[] };
export interface LegalSection { title: string; blocks: LegalBlock[] }
export interface LegalDocument { title: string; sections: LegalSection[] }

const p = (text: string): LegalBlock => ({ kind: "p", text });
const ul = (...items: LegalItem[]): LegalBlock => ({ kind: "ul", items });

export const LEGAL_DOCUMENTS: Record<LegalPageId, LegalDocument> = {
  termeni: {
    title: "Termeni și Condiții de Utilizare — NaturaMind",
    sections: [
      {
        title: "1. Cine suntem și acceptarea termenilor",
        blocks: [
          p(`Aplicația web NaturaMind („Aplicația” sau „Platforma”) este un proiect software dezvoltat și operat cu titlu gratuit și necomercial de către ${OPERATOR_NAME}, persoană fizică cu domiciliul în România („Dezvoltatorul”).`),
          p("Prin accesarea și utilizarea Aplicației, confirmați că aveți cel puțin 18 ani (sau cel puțin 16 ani și acordul părinților/tutorilor legali) și că acceptați în integralitate acești Termeni și Condiții. Dacă nu sunteți de acord, vă rugăm să nu utilizați Aplicația."),
        ],
      },
      {
        title: "2. Natura serviciului și Transparența AI (EU AI Act)",
        blocks: [
          p("NaturaMind este un instrument informativ bazat pe Inteligență Artificială (AI) și căutare semantică într-o bibliotecă locală de lucrări despre medicină naturistă și terapii complementare."),
          ul(
            { lead: "Interacțiune cu un sistem AI:", text: "Răspunsurile din chat, clasificările și rapoartele PDF sunt generate automat de modele de inteligență artificială." },
            { lead: "Limitări tehnologice:", text: "Modelele AI pot genera ocazional informații incomplete, inexacte sau scoase din context („halucinații”). Secțiunile intitulate „Atenționări, contraindicații și interacțiuni” sau „Precauții deduse” sunt generate din cunoștințele generale ale modelelor AI sau prin deducție algoritmică și nu sunt validate clinic." },
          ),
        ],
      },
      {
        title: "3. Declinarea răspunderii medicale (Clauză esențială)",
        blocks: [
          ul(
            { lead: "Nu este un act medical:", text: "Informațiile furnizate de NaturaMind au caracter exclusiv informativ și educativ. Aplicația nu oferă diagnostic medical, nu recomandă sau prescrie tratamente, nu evaluează starea clinică a unei persoane și nu înlocuiește consultul, sfatul sau tratamentul prescris de un medic sau alt profesionist din domeniul sănătății." },
            { lead: "Fără relație medic-pacient:", text: "Utilizarea acestei Aplicații nu creează o relație de tip medic-pacient sau terapeut-client între dvs. și Dezvoltator." },
            { lead: "Urgențe medicale:", text: "În cazul unei urgențe medicale, apelați imediat numărul unic de urgență 112 sau prezentați-vă la cea mai apropiată unitate de primiri urgențe. Nu ignorați și nu amânați consultul medical și nu întrerupeți niciun tratament medicamentos din cauza informațiilor citite în această Aplicație." },
            { lead: "Asumarea riscului:", text: "Orice decizie luată pe baza informațiilor generate de Aplicație se face exclusiv pe propria răspundere a utilizatorului." },
          ),
        ],
      },
      {
        title: "4. Obligațiile utilizatorului",
        blocks: [
          p("Vă obligați să utilizați Aplicația cu bună-credință și să nu introduceți în mesaje date cu caracter personal care v-ar putea identifica pe dvs. sau pe alte persoane (nume, prenume, CNP, adresă, număr de telefon, date bancare etc.)."),
        ],
      },
      {
        title: "5. Limitarea răspunderii Dezvoltatorului",
        blocks: [
          p("Aplicația este oferită „ca atare” (as is) și „în funcție de disponibilitate” (as available), fără nicio garanție expresă sau implicită privind acuratețea, caracterul complet, actualitatea sau adecvarea informațiilor pentru un anumit scop."),
          p("În limita maximă permisă de legea română, Dezvoltatorul nu poate fi tras la răspundere pentru niciun fel de daune directe, indirecte, accidentale, morale sau patrimoniale (inclusiv vătămări corporale, agravarea unei afecțiuni sau pierderi financiare) rezultate din utilizarea sau imposibilitatea utilizării Aplicației sau a rapoartelor generate."),
        ],
      },
      {
        title: "6. Proprietate intelectuală",
        blocks: [
          p("Codul sursă al Aplicației este disponibil conform licenței specificate în depozitul public GitHub (Business Source License 1.1). Utilizatorii primesc un drept neexclusiv, netransferabil și gratuit de a utiliza interfața web în scop personal și necomercial. Este interzisă utilizarea automatizată (scraping, boți) sau comercializarea rapoartelor generate fără acordul scris al Dezvoltatorului."),
        ],
      },
      {
        title: "7. Legea aplicabilă și soluționarea litigiilor",
        blocks: [
          p("Acești Termeni și Condiții sunt guvernați de legislația din România. Orice litigiu va fi soluționat pe cale amiabilă, iar în caz de eșec, de către instanțele judecătorești competente din România."),
        ],
      },
      {
        title: "8. Contact",
        blocks: [
          p(`Pentru orice întrebări legate de funcționarea Aplicației, ne puteți contacta la adresa de e-mail: ${CONTACT_EMAIL}.`),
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
          p(`Operatorul datelor cu caracter personal prelucrate prin intermediul aplicației NaturaMind este ${OPERATOR_NAME}, persoană fizică, contactabil la adresa de e-mail: ${CONTACT_EMAIL}.`),
        ],
      },
      {
        title: "2. Ce date prelucrăm și de ce (Scop și Temei Legal)",
        blocks: [
          p("Aplicația este proiectată pe principiul minimizării datelor (Privacy by Design). Nu solicităm crearea unui cont de utilizator. Prelucrăm următoarele categorii de date:"),
          ul(
            {
              lead: "A. Date privind starea de sănătate (Categorii speciale — Art. 9 GDPR):",
              text: "",
              sub: [
                { lead: "Ce sunt:", text: "Simptomele, afecțiunile, vârsta, sexul sau alte detalii medicale pe care alegeți să le introduceți în chat sau în profilul de consultație." },
                { lead: "Scop:", text: "Căutarea fragmentelor relevante în biblioteca aplicației și generarea răspunsurilor/rapoartelor informative." },
                { lead: "Temei legal:", text: "Consimțământul dvs. explicit (Art. 6 alin. 1 lit. a și Art. 9 alin. 2 lit. a din GDPR), exprimat înainte de începerea conversației." },
              ],
            },
            {
              lead: "B. Adresa de e-mail (Opțional):",
              text: "",
              sub: [
                { lead: "Ce este:", text: "Adresa de e-mail pe care o introduceți voluntar în chat doar dacă solicitați trimiterea raportului PDF pe e-mail." },
                { lead: "Scop și temei:", text: "Executarea solicitării dvs. (Art. 6 alin. 1 lit. b / lit. a GDPR). Adresa este folosită exclusiv pentru expedierea mesajului prin Gmail API și nu este salvată în baza de date." },
              ],
            },
            {
              lead: "C. Date tehnice și de securitate:",
              text: "",
              sub: [
                { lead: "Ce sunt:", text: "Adresa IP (procesată la nivel de server/rețea pentru limitarea ratei de cereri / prevenirea abuzurilor), identificatorul temporar al sesiunii (X-Tab-Id) și cookie-urile strict necesare pentru securitate, acces (codul primit de la administrator) și preferințe (limbă, opțiuni de căutare)." },
                { lead: "Temei legal:", text: "Interesul legitim al operatorului de a asigura securitatea și stabilitatea platformei (Art. 6 alin. 1 lit. f GDPR)." },
              ],
            },
          ),
        ],
      },
      {
        title: "3. Unde ajung datele dvs. (Destinatari și Transferuri Internaționale)",
        blocks: [
          ul(
            { lead: "Procesare locală:", text: "Căutarea în documente și o parte dintre modelele AI rulează local, pe infrastructura administrată de Dezvoltator." },
            {
              lead: "Furnizori externi de Inteligență Artificială:",
              text: "În funcție de modelul AI selectat pentru generarea raportului (operațiune inițiată de administratorul platformei pentru redactarea raportului), textul întrebării/profilului (fără datele dvs. de identificare, dacă ați respectat instrucțiunea de a nu le introduce) și fragmentele din cărți sunt transmise prin API către furnizori terți de servicii AI, ale căror servere pot fi situate în afara Spațiului Economic European, inclusiv în state terțe.",
            },
            {
              lead: "Verificarea studiilor științifice:",
              text: "După redactarea raportului, Aplicația caută studii publicate la Europe PMC (EMBL-EBI) și NCBI PubMed (Biblioteca Națională de Medicină a SUA). Sunt transmise doar denumirile produselor naturiste recomandate (în engleză și latină) și denumirile și sinonimele afecțiunilor din raport; nu sunt transmise mesajele, profilul de consultație, fragmentele din cărți sau textul recomandărilor. Cererile pornesc de pe serverul Aplicației, nu din browserul dvs., iar studiile sunt analizate de un model AI care rulează local.",
            },
            { text: "Prin bifarea consimțământului la intrarea în aplicație, vă exprimați acordul explicit inclusiv pentru acest transfer internațional de date către state terțe, în conformitate cu Art. 49 alin. 1 lit. a din GDPR." },
          ),
        ],
      },
      {
        title: "4. Cât timp păstrăm datele (Perioada de stocare)",
        blocks: [
          ul(
            { lead: "În memoria volatilă (RAM):", text: "Conversațiile, fragmentele găsite și copia de lucru a rapoartelor PDF din sesiune sunt stocate exclusiv temporar în memoria procesului pe durata sesiunii active. Acestea sunt șterse automat la închiderea paginii/tab-ului, după 1 oră de inactivitate sau la maximum 4 ore de la deschiderea sesiunii, precum și la orice repornire a serverului." },
            {
              lead: "În baza de date (PostgreSQL):",
              text: "Nu salvăm istoricul conversațiilor sau profilurile utilizatorilor. Rapoartele generate sunt salvate în baza de date; ele nu sunt personalizate pentru fiecare utilizator în parte, ci sunt generale pentru o anumită afecțiune și nu conțin datele dvs. Pe lângă rapoarte, sunt păstrate:",
              sub: [
                { text: "Metadate tehnice anonime (hash-uri ale fragmentelor citate, scoruri de relevanță, durata generării) pentru statistici de performanță." },
                { text: "Studiile găsite la Europe PMC și NCBI PubMed și sintezele lor, grupate pe afecțiune și produs natural, fără nicio legătură cu utilizatorul." },
              ],
            },
          ),
        ],
      },
      {
        title: "5. Drepturile dvs. conform GDPR",
        blocks: [
          p("În calitate de persoană vizată, aveți următoarele drepturi: dreptul de acces la date, dreptul la rectificare, dreptul la ștergere („dreptul de a fi uitat”), dreptul la restricționarea prelucrării, dreptul la portabilitatea datelor și dreptul de a vă retrage consimțământul în orice moment (simplul fapt de a închide tab-ul browserului șterge sesiunea curentă)."),
          p("Notă: Întrucât aplicația nu stochează datele dvs. de identificare asociate conversațiilor, după expirarea sesiunii (maximum 4 ore) datele sunt șterse ireversibil, iar identificarea unei sesiuni anterioare nu mai este posibilă tehnic (Art. 11 GDPR)."),
          p(`Pentru exercitarea drepturilor sau orice întrebări privind confidențialitatea, ne puteți scrie la ${CONTACT_EMAIL}. De asemenea, aveți dreptul de a depune o plângere la Autoritatea Națională de Supraveghere a Prelucrării Datelor cu Caracter Personal (ANSPDCP) — www.dataprotection.ro.`),
        ],
      },
      {
        title: "6. Politica de Cookie-uri",
        blocks: [
          p("Aplicația utilizează exclusiv cookie-uri și mecanisme de stocare locală (localStorage / sessionStorage) strict necesare pentru funcționarea tehnică (securitate CSRF, autentificarea administratorului, păstrarea codului de acces până la expirarea lui, într-un cookie pe care scripturile paginii nu îl pot citi, reținerea limbii selectate și a opțiunilor de căutare). Nu folosim cookie-uri de analiză (Google Analytics etc.), urmărire sau publicitate, motiv pentru care nu este necesar un banner separat de acceptare a cookie-urilor de marketing."),
        ],
      },
    ],
  },
};

export const LEGAL_PATHS: Record<LegalPageId, string> = {
  termeni: "#/termeni",
  confidentialitate: "#/confidentialitate",
};

export function legalPageFromHash(hash: string): LegalPageId | null {
  const id = hash.replace(/^#\/?/, "");
  return id === "termeni" || id === "confidentialitate" ? id : null;
}
