# Writing Alpeak in Italian

The app's Italian should read as if an Italian coach wrote it, not as a translation. Write
for someone at the gym, phone in hand, between two sets. This guide covers the server
catalog (`services/api/app/locales/it/messages.po`), the web catalog
(`apps/web/src/locales/it/messages.po`) and the exercise names and how-tos
(`services/api/app/locales/it/exercises.json`). Everything learned on the French (see
[french.md](french.md)) and German ([german.md](german.md)) applies; this page is the Italian
version of it.

Most of it is checked automatically: `services/api/tests/test_italian_style.py` (glossary,
"tu", accents, typography, placeholders, untranslated text) and
`apps/web/e2e/italian-layout.spec.ts` (Italian text that spills or gets cut off where the
English fits). When a reader finds a new kind of slip, add a rule there so it can't come back.

Italian is a preview language (`apps/web/src/i18n/locales.json`): admins try it from Admin >
Languages being translated. It ships when it moves to "shipped".

## Voice

- **"tu", always, never "Lei"**: in the app, the coach's replies and the emails, as Italian
  fitness apps do.
- **Spoken Italian, like someone telling a friend.** Short sentences, everyday words
  ("gambe a pezzi", "ho mille impegni"), no slogans ("Massimizza il tuo potenziale"), no
  wordplay. Read each line aloud and ask whether an Italian would say it.
- **Write from the idea, not line by line from the English.** Then reread the Italian alone,
  as a native reader. A sentence that only makes sense because you know the English behind it
  gets rewritten.
- **The coach says "io"; for the two of you, "noi"** ("Partiamo con calma").
- **Concise, never bossy.** "Se ti iscrivi entro il 31 gennaio", not "Iscriviti entro il
  31 gennaio".
- **No hand-holding, no reassurance, no captions that explain the obvious**, no question
  headline answered with "Sì". Open source is just "Open source", never "il codice".
- **Plain words** (AGENTS.md rule 9): no "RIR", "1RM", "volume", "scarico", "superserie".
  Effort is when to stop ("fermati quando potresti farne ancora 2", "fermati una ripetizione prima"). Write "il massimo che sollevi una volta", "serie a settimana",
  "settimana più leggera", "una dopo l’altra, senza pausa".

## One word per idea

Taken from the wording Italian fitness apps actually show (MyFitCoach, FitNotes, Decathlon
Coach and others, used as evidence for terms only; no text is copied).

| Idea | Write | Not |
| --- | --- | --- |
| the training plan | il tuo programma; "programma di allenamento" in full | piano, scheda |
| one block of weeks | fase ("la prossima fase") | ciclo, blocco, mesociclo |
| one session | allenamento | workout, sessione, seduta |
| set / rep | serie / ripetizioni ("rip." where space is tight) | set, reps |
| weight on the bar | peso | carico |
| rest | recupero | pausa, riposo (between sets) |
| warm-up | riscaldamento, serie di riscaldamento | warm-up |
| lighter week | settimana più leggera | scarico, deload |
| full body | tutto il corpo ("allenamento per tutto il corpo") | full body, total body, corpo intero |
| lose weight (the goal) | Perdere peso | perdere grasso, dimagrimento |
| goals | Perdere peso, Diventare più forte, Aumentare la massa muscolare, Rimettersi in forma | |
| swap / skip | cambiare ("Cambia esercizio") / saltare | rimpiazzare, skippare |
| tap | no verb where possible ("Come si fa"), else "tocca" | clicca |
| log a workout | segnare, registrare | loggare |
| busy | molti impegni, settimana impegnativa, periodo intenso | pieno di impegni (agrees with the reader), settimana piena |
| reps in the tank (effort) | when to stop ("fermati quando potresti farne ancora 2", "fermati una ripetizione prima") | di riserva, in serbo, te ne restano |
| away (planned days) | fuori casa | via |
| a machine someone is using | occupato ("Occupato?") | non libero |
| training history | storico | cronologia |
| Health Connect / Apple Health | Connessione Salute / l’app Salute | Health Connect |
| push / pull / legs days | Spinta / Trazione / Gambe | Tirata |
| "build around" | in base a, su misura per, prima e dopo, nei giorni di | costruire attorno a |
| equipment | attrezzatura; "macchine" for gym machines | equipment, kit |
| at the gym | in palestra | in gym |
| sore muscles | dolori muscolari, indolenzimento | DOMS |
| membership, Free plan | abbonamento, Gratis | membership, Free |
| privacy notice | informativa sulla privacy | privacy policy |
| coach | il tuo coach | allenatore, trainer |

Exercise names: the Italian name where gyms use one (Stacco da terra, Panca piana, Affondi,
Piegamenti, Trazioni, Rematore, Alzate laterali, Lento avanti), the English name where
Italian gyms keep it (Squat, Hip thrust, Plank, Burpee, Face pull).

## Grammar and typography

- **Gender-free about the reader first.** Italian genders the reader often (pronto/pronta,
  stanco/stanca, allenato/allenata, iscritto/iscritta). Reword first: "Hai già fatto pesi?"
  rather than "Ti sei già allenato?", "Tutto pronto" rather than "Sei pronto". When a word
  must agree, the same ICU select as in French works: `{form, select, female {…} other {…}}`.
  "principiante", "atleta" and "fisioterapista" are the same for everyone.
- **Slotted names.** `{exercise}` may be "lo squat" or "la panca piana": put the name after
  a colon, or write a sentence that needs no article for it.
- **Days.** `{day}` is a short date ("gio 3 dic"): "{day}", "dal {day} al {new_day}".
- **Accents.** "è" (is), "È" at the start of a sentence (never "E’"), "perché", "né", "sé",
  "più", "po’" (never "pò"), "qual è" (no apostrophe).
- **Typography.** Typographic apostrophe (com’era, un’altra), quotes “so”, no space before
  `? ! : ;`, decimal comma ("62,5 kg"), a space before "kg" and "min".
- **Length.** Italian runs about 20-25% longer than English. Buttons, tabs, chips and stat
  labels must fit on a phone: shorten the Italian ("Media 7 gg", "Niente in programma"),
  never the font.
