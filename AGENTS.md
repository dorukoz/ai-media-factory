# Working on AI Media Factory

Keep implementation within the current user-approved phase. Phase 2 is a local, synchronous workflow with MIDI synthesis, rights-cleared imports, technical media QA, and human review.

## Development rules

- Use Python, Pydantic, SQLite, FFmpeg, pytest, and environment variables. Reserve Streamlit for a later dashboard. Keep infrastructure local and single-process while building the initial workflow.
- Keep channel briefs in `channels/` and per-run state in SQLite. Preserve channel snapshots and previous run artifacts when adding features.
- Route production through the CLI and shared project lifecycle. Keep the mock preview working. Use local synthesis or rights-cleared assets for complete videos and record their provenance. Get explicit approval for external providers, paid calls, account creation, uploads, or public publishing.
- Keep credentials out of source, example settings, and logs. Use official APIs for approved integrations. Keep all work within legitimate content production and channel operations. Artificial engagement is prohibited.
- Keep future YouTube uploads private by default and require human approval before uploading. Treat upload and public publishing as separate user decisions.
- Record architectural decisions and unresolved issues in `ROADMAP.md`. Update `README.md` when normal usage changes.

## Verify changes

Run `python -m pytest -q` in the project virtual environment. Keep render fixtures short and use temporary data directories for tests. Check the full production CLI with a five-minute FFmpeg and FluidSynth run for phase acceptance. Report actual results and any verification gaps. Keep creative review pending until a person reviews the output.

