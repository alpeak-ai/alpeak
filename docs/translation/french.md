# Writing Alpeak in French

The app's French should read as if a French-speaking coach wrote it, not as a translation.
Write for someone at the gym, phone in hand, between two sets. This guide covers the server
catalog (`services/api/app/locales/fr/messages.po`), the web catalog
(`apps/web/src/locales/fr/messages.po`), the exercise names and how-tos
(`services/api/app/locales/fr/exercises.json`) and the French public pages
(`apps/web/public/fr/`). The hosted service's website follows the same rules; it lives with
the hosting setup, and its CI runs the same checks on its French pages.

Most of it is checked automatically: `services/api/tests/test_french_style.py` (glossary,
"tu", apostrophes, placeholders, untranslated text, names that can't agree) and
`apps/web/e2e/french-layout.spec.ts` (French text that spills or gets cut off where the
English fits). When a reader finds a new kind of slip, add a rule there so it can't come back.

## Voice

- **"tu", always, never "vous"**: in the app, the coach's replies, the emails and the
  landing page (Thib, 2026-12-05). Alpeak talks to people at the gym, and a screen full of
  "vous" reads stiff and formal. Imperatives in the singular ("Garde le dos plat",
  "Assieds-toi", "Réessaie"), questions with "tu" ("As-tu déjà…", "Peux-tu…"), "ton/ta/tes".
  The style test checks it.
- **The tone to aim for (Thib, 2026-12-05): spoken French, like someone telling a friend.**
  Short sentences, everyday words, no slogans or wordplay. Reference he approved:
  « J’ai créé Alpeak parce que je ne voulais plus m’entraîner à l’aveugle, et que je voulais
  être sûr que mes exercices collaient vraiment à mes objectifs. La semaine parfaite n’existe
  pas : quand la vie s’en mêle, Alpeak ajuste l’entraînement en un clic. Ça fait gagner
  beaucoup de temps, et ça aide à garder le rythme. » This applies everywhere: app, coach,
  emails and landing page. Read each line aloud and ask whether a French person would say it.
- **The coach says "je"; when it means the two of you, it says "on"** ("On reprend en
  douceur"), not "nous". "Nous" is for the company (privacy text, emails).
- **Short and warm.** Translate what the sentence means, not word for word. "Good, you have
  a base to build on" is "Bien, tu as déjà une base", not "une base sur laquelle construire".
- **Plain words** (AGENTS.md rule 9) apply in French too: no "RIR", "1RM", "volume", "deload",
  "superset". Sets, reps and effort read like the usual fitness apps: « 3 séries · 6–12
  répétitions · 2–3 répétitions en réserve », « une répétition de plus en réserve ». Write "max sur une répétition", "séries par semaine",
  "semaine allégée", "enchaîné sans pause".

## The landing page

Marketing copy translated sentence by sentence reads as a translation, however correct. For
the public pages:

- **Write the French from the idea, then check the facts against the English**, not the other
  way round. Keep what each section promises (prices, data, what the app does); headings,
  order of ideas and images can change.
- **Short sentences, concrete verbs.** "Un mois sans t’en servir n’est pas facturé", not "Un
  abonnement de votre côté". If a phrase only makes sense because you know the English
  behind it ("dans votre poche", "taillé pour vous", "suit le rythme de votre vie"), rewrite it.
- **No English triplets or slogans by default.** "Pas de pub, pas de revente, pas
  d’exception" once is fine; three in a row reads like a translated pitch.
- **Talk like a person.** "Ça remplace un coach personnel ?", "Trop facile ? On monte un
  peu la semaine prochaine."
- **The coach is not a man**, and neither is a personal coach: no "le voir", "il" for the
  coach; name Alpeak or ton entraînement, or say "un accompagnement en personne".
- **Same words as the app**: "entraînement" (not "programme" or "plan"), "matériel" (not "équipement"),
  "séance".
- **No gym words (Thib, 2026-12-06).** Most visitors don't lift; they want to get fit.
  "poids", not "charge"; "ce que tu as fait", not "ce que tu as soulevé"; "quand tu pourrais
  encore en faire deux", not "répétitions en réserve"; "séances intenses", not "séances
  lourdes". Name everyday exercises (pompes, fentes, squats, gainage) or the body part, not
  "rowing", "développé", "soulevé de terre", "hip thrust", "squat goblet/bulgare". The
  English pages follow the same rule.
- **No orders, no awkward images**: no "Essaie/Essayez" as a call to action, no "séance en
  chambre" (say "à l’hôtel"), and open source is just "open source", never "lire le code".

The style test fails on the calques found so far; add any new one there.

## One word per idea

| Idea | Write | Not |
| --- | --- | --- |
| training plan | ton entraînement; « programme d’entraînement » when the full name is needed | programme on its own, plan (Thib, 2026-12-08: « Ton entraînement suit ta vie ») |
| one block of weeks (next/last plan) | cycle (« ton prochain cycle », « jusqu’à la fin de ce cycle ») | entraînement (« ton dernier entraînement » reads as one workout) |
| tap (on the screen) | appuie, choisis, ouvre | touche (Thib, 2026-12-08: never) |
| lighter week | semaine allégée | semaine plus légère |
| rep range | fourchette de répétitions | plage |
| the app | l’application, Alpeak | l’app, l’appli |
| membership, Free plan | formule, Gratuit, Coach | abonnement Free |
| privacy notice | politique de confidentialité | avis de confidentialité |
| lose weight (the goal) | perdre du poids, perte de poids | perdre du gras, perte de gras |
| full body (a workout or week that trains every muscle) | tout le corps (« séance pour tout le corps ») | corps entier, full body (Thib, 2026-12-08) |
| fat (what you lose) | gras (« tu perds du gras, pas du muscle ») | graisse |
| get stronger | gagner en force | devenir plus fort |
| kettlebell | un kettlebell | une kettlebell |
| lats | dorsaux | grands dorsaux |
| physio | kinésithérapeute | physio, kiné |
| heaviest single rep | max sur une répétition | répétition unique |
| something to work around | à prendre en compte | à ménager |
| log (a workout) | enregistrer | logger |
| weight on the bar | poids (Thib, 2026-12-06) | charge |

## Grammar traps

- **Gender of the reader.** French adjectives agree with the person ("fatigué" or "fatiguée").
  First, rephrase without gender when it reads naturally: "À bout de forces", "Beaucoup de
  stress", "Je ne sais pas", "Gagner en force". When it doesn't, write both forms with the
  ICU select the server and the web both understand:
  `{form, select, female {Fatiguée} other {Fatigué}}`. The feminine shows when the person said
  they are a woman in their profile; everyone else, and anyone who didn't say, reads `other`.
  Keep it to that exact shape, with no `{placeholder}` inside the branches.
- **Names slotted into a sentence can't agree.** `{exercise}` may be "la pompe" or "le squat",
  so never follow it with a participle ("{exercise} rendu plus facile"). Put the name after a
  colon or after "de": "{day} : version plus facile de {exercise}".
- **Days.** `{day}` is a short date ("jeu. 3 déc."): "le {day}", "du {day} au {new_day}".
- **Typography.** Typographic apostrophe (’), a space before `: ; ? !`, guillemets « like this »,
  decimal comma, "kg" and "min" after a space. On the landing page those spaces are
  non-breaking (U+00A0), so a line never starts with a "?"; the style test checks it.
- **Length.** French runs about 20 to 30% longer. Buttons, tabs, chips and stat labels must fit
  on a phone: shorten the French ("Moy. sur 7 jours", "Rien de prévu") rather than the layout.
