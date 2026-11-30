# Exercise catalog

`seed_exercises.json` is the catalog the planner loads (built by `enrich_full.py`).

## Where it comes from, and what we may use

The base list is [free-exercise-db](https://github.com/yuhonas/free-exercise-db), a
reworking of [wrkout/exercises.json](https://github.com/wrkout/exercises.json). Both carry
the Unlicense, but that only covers what their authors wrote. Checked 2026-11-30:

- **Pictures: not free to use.** wrkout's own CONTRIBUTING.md says the images "have been
  scrapped off the internet, therefore l do not own the copy right for these images and
  would advise against using them in comercial projects". Reverse image search points to
  Bodybuilding.com, whose terms forbid reuse. free-exercise-db's maintainer says they have
  "no idea where the images are from" (yuhonas/free-exercise-db#2). The app ships **no**
  pictures from this source; do not add them back.
- **Instruction text: not free to use.** The dataset's step-by-step text matches
  Bodybuilding.com's exercise pages word for word (e.g. Incline Bench Pull). Every how-to
  is written for this project: `curated_how_to.py`, `how_to_more.py` (2026-11-30, replacing
  the copied text) and the curated entries' own steps. `enrich_full.py` never reads the
  dataset's `instructions`, and `tests/test_exercise_how_to.py` checks every catalog step
  comes from those files. Never copy, shorten or translate another source's text.
- **Facts: fine.** Exercise names, muscles worked, equipment, level, force and mechanic are
  facts, not creative expression. Our movement patterns, Garmin mapping, equipment needs
  and plain names are our own work.

New pictures or text from any other source need a licence that allows commercial use and
AGPL distribution, recorded here with any attribution it requires.
