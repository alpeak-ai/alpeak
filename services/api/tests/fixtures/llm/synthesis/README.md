# Model reply shapes for the LLM synthesis parser

Each `*.txt` is one raw reply body as `LLMGateway.complete` returns it in `LLMResult.text`
for `Feature.synthesis`. `tests/test_synthesis_llm_path.py` feeds every file through the
real `Synthesizer.finish` (parse → validate → enrich) keylessly, so a parser change that
breaks on a shape real models send fails in CI instead of in the weekly job.

Files prefixed `recorded_` are verbatim replies captured from the live runner
(`LLM_RECORD_DIR=... uv run pytest -m llm tests/integration`, see
`tests/integration/test_llm_live.py::TestLivePeriodicSynthesis`). The others are
hand-written from shapes seen in provider replies (fences, prose, nulls, percent
confidence). When a live run produces a reply shape we don't have yet, copy it here as
`recorded_<provider>_<what>.txt`.
