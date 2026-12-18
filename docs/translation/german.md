# Writing Alpeak in German

The app's German should read as if a German-speaking coach wrote it, not as a translation.
Write for someone at the gym, phone in hand, between two sets. This guide covers the server
catalog (`services/api/app/locales/de/messages.po`), the web catalog
(`apps/web/src/locales/de/messages.po`) and the exercise names and how-tos
(`services/api/app/locales/de/exercises.json`). Everything learned on the French (see
[french.md](french.md)) applies; this page is the German version of it.

Most of it is checked automatically: `services/api/tests/test_german_style.py` (glossary,
"du", typography, placeholders, untranslated text, gendered words) and
`apps/web/e2e/german-layout.spec.ts` (German text that spills or gets cut off where the
English fits). When a reader finds a new kind of slip, add a rule there so it can't come back.

German is a preview language (`apps/web/src/i18n/locales.json`): admins try it from Admin >
Languages being translated. It ships when it moves to "shipped".

## Voice

- **"du", always, never "Sie"**: in the app, the coach's replies and the emails. Lowercase
  "du/dein", as German apps write it. Imperatives in the singular ("Halte den Rücken gerade",
  "Setz dich", "Versuch es noch mal").
- **Spoken German, like someone telling a friend.** Short sentences, everyday words ("hab",
  "geht’s", "nochmal"), no slogans ("Maximiere dein Potenzial"), no wordplay. Read each line
  aloud and ask whether a German speaker would say it.
- **Write from the idea, not line by line from the English.** Then reread the German alone,
  as a native reader. A sentence that only makes sense because you know the English behind it
  gets rewritten.
- **The coach says "ich"; for the two of you, "wir"** ("Wir fangen locker an"). The "coach is
  working" statuses too, in the app and from the server: "Ich lese deine Nachricht", "Ich denke
  nach", never a passive or a bare verb. "Tut mir leid", never "Sorry".
- **Concise, never bossy.** "Wenn du bis 31. Januar dabei bist", not "Melde dich bis
  31. Januar an".
- **No hand-holding, no reassurance, no captions that explain the obvious**, no question
  headline answered with "Ja". Open source is just "Open Source", never "der Code".
- **Plain words** (AGENTS.md rule 9): no "RIR", "1RM", "Volumen", "Deload", "Superset". Write
  effort as when to stop ("hör auf, wenn du noch 2 schaffen würdest", "hör eine Wiederholung früher auf"), "dein Maximum für eine Wiederholung", "Sätze pro Woche",
  "leichtere Woche", "im Wechsel".

## One word per idea

Taken from the wording German fitness apps actually show (MyFitCoach, Freeletics and others,
used as evidence for terms only; no text is copied).

| Idea | Write | Not |
| --- | --- | --- |
| the training plan | dein Training; "Trainingsplan" when the full name is needed | Plan alone, Programm |
| one block of weeks | Phase ("deine nächste Phase", "Neu in dieser Phase", "Dauer der Phase"): wherever the English "plan" means the current block | Zyklus, Block |
| one session | Workout (das) | Session, Einheit alone |
| set / rep | Satz, Sätze / Wiederholungen ("Wdh." where space is tight) | Set, Reps |
| rep range | Wiederholungsbereich | Rep-Range |
| reps in reserve (effort) | when to stop ("hör auf, wenn du noch 2–3 schaffen würdest", "hör eine Wiederholung früher auf") | in Reserve, übrig, RIR |
| two exercises back to back | im Wechsel ("im Wechsel mit …") | direkt hintereinander, Superset, Supersatz |
| away (travel) | unterwegs | weg (as a label) |
| muscles | Bauchmuskeln, Gesäß, Quadrizeps, Trapezmuskel, Beinbeuger, Latissimus ("Po" only in "your glutes" phrases) | Bauch, Oberschenkel vorn(e), Trapez |
| weight on the bar | Gewicht | Last, Belastung |
| rest | Pause ("Pausenzeit" in settings) | Erholungszeit |
| warm-up | Aufwärmen, Aufwärmsätze | Warm-up |
| lighter week | leichtere Woche | Deload, Entlastungswoche |
| full body | Ganzkörper ("Ganzkörper-Workout") | Full Body |
| lose weight (the goal) | Abnehmen | Fett verlieren, Fettabbau |
| goals | Abnehmen, Stärker werden, Muskeln aufbauen, Fitter werden | |
| swap / skip | tauschen / überspringen | ersetzen, auslassen |
| tap | tippe auf; or no verb ("So geht’s") | berühre, klicke |
| log a workout | eintragen | loggen, protokollieren |
| busy | viel los, keine Zeit | beschäftigt |
| equipment | Ausrüstung; Geräte (gym machines) | Equipment, Kit |
| at the gym | im Fitnessstudio | im Gym |
| sore muscles | Muskelkater | |
| membership, Free plan | Mitgliedschaft, Kostenlos | Abo Free |
| privacy notice | Datenschutzerklärung | Datenschutzhinweis |
| coach | dein Coach (der) | Trainer |

Exercise names: the German name where gyms use one (Kniebeugen, Kreuzheben, Bankdrücken,
Ausfallschritte, Liegestütze, Klimmzüge, Rudern, Seitheben), the English name where German
gyms keep it (Hip Thrust, Face Pull, Plank, Burpees).

## Grammar and typography

- **Gender-free about the reader.** "du" sentences rarely gender the reader; the trap is
  nouns. Never "Anfänger", "Sportler", "Athlet", "Physiotherapeut": write "neu im Training",
  "lass es in der Physiotherapie anschauen", "ärztlich abklären". When a word must agree, the
  same ICU select as in French works: `{form, select, female {…} other {…}}`.
- **Slotted names.** `{exercise}` may be "die Kniebeuge" or "das Bankdrücken": put the name
  after a colon, or write a sentence that needs no article for it.
- **Days.** `{day}` is a short date ("Do., 3. Dez."): "am {day}", "vom {day} bis {new_day}".
- **Typography.** Standard German with ß (Fuß, groß, Spaß). Typographic apostrophe (geht’s),
  quotes „so“, no space before `? ! : ;`, decimal comma ("62,5 kg"), a space before "kg" and
  "min". Nouns are capitalised; "Workout" is neuter.
- **Length.** German runs about 30% longer than English. Buttons, tabs, chips and stat labels
  must fit on a phone: shorten the German ("Ø 7 Tage", "Nichts geplant"), never the font.
