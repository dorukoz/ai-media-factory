# AI Media Factory Roadmap

## Progress tracker

| Phase | Status | Acceptance evidence |
| --- | --- | --- |
| 1. Local mock preview | Complete | Original CLI workflow and 24 regression tests retained. |
| 2. Local video production | Complete | Original five-minute MIDI composition rendered to 1080p H.264/AAC, technical QA passed, creative review pending. WAV/MP3 and still-image imports verified on short fixtures. |
| 3. Approved generation providers | Implemented (offline-verified) | Lyria (`lyria-4`) and Nano Banana (`gemini-nano-banana-3`) providers, `-14 LUFS` two-pass mastering, multi-scene Ken Burns/`xfade` 1080p/1440p renderer, SQLite provenance table, and mocked unit tests added. Live paid-API smoke test awaits operator key and approval. |

### Phase 2 measurements

The stand-alone five-minute run `085d736f-2a13-4b04-9ef9-97c6652cfb19` took **14.93 seconds** on the local Apple Silicon machine. FluidSynth took **1.77 seconds**, the FFmpeg video render **11.53 seconds**, and technical QA **1.46 seconds**. FFprobe reported 300.00 seconds for both streams. The QA peak measurement was −9.3 dBFS and the longest silence below −50 dBFS was 1.14 seconds. The nine deliverables occupy 62,707,610 bytes, including the production report. API and hosting fees were $0.

Linear estimates on the same machine with the same static artwork, encoder options, and audio settings are about 3 minutes for a 60-minute video and 6 minutes for a 120-minute video. Encoding alone projects to about 2 minutes 18 seconds and 4 minutes 37 seconds, respectively. The retained files would occupy roughly 0.75 GB and 1.50 GB, with additional temporary space during synthesis. These projections use a five-minute measurement. Long renders with motion, complex imagery, or different hardware can take longer.

## Phase 2 review and decisions

- Phase 1 tracked render success, had a fixed audio loop and picture, and had no provenance records, stream inspection, or creative review. Preview-specific behavior remains behind `produce`. The `produce-video` command shares its UUID allocation, SQLite state transitions, and structured logs.
- `MusicProvider.create(project, output_dir, tools) -> MusicResult` gives the workflow a WAV master, provenance, provider details, and timings. `ImportMusicProvider` validates container, streams and decoded duration, then masters a snapshot of a supplied file. `LocalMIDIMusicProvider` uses Mido, FluidSynth and a fingerprinted, licensed SoundFont. Both paths apply fades.
- A Pillow-built, labeled placeholder gives the production path a usable image when the operator supplies none. Rights-cleared image imports replace it. The still 1080p image and three-thread H.264 encoder keep CPU use predictable. The workflow writes a 1280 × 720 JPEG thumbnail.
- FFprobe checks structure, format and stream durations within 0.15 seconds. FFmpeg decodes the whole candidate and applies deterministic sample-peak and silence thresholds. A candidate becomes `final_video.mp4` after all checks pass. The SHA-256 fingerprint captures the checked file. This sample-peak screen measures decoded amplitude. A future mastering pass can add true-peak and loudness targets.
- An additive SQLite table opens a creative review in the same transaction that completes a technically passing project. Existing preview rows stay readable. Each new attempt uses a fresh directory and keeps previous diagnostics intact.
- The five-minute, 72 BPM score uses an introduction, sax theme, plucked response, major bridge, piano variation, reprise, and coda. Jazz voicings and an A–B♭–C♯–D figure add harmonic color. The nylon guitar patch approximates a plucked oud role. General MIDI uses fixed instrument samples and 12-tone equal temperament. It has less articulation, nuance, acoustic realism, and long-form coherence than a professional generative model or recorded ensemble. A human still needs to assess the arrangement and mix.

## Future ExternalAIMusicProvider

Implement the existing `MusicProvider.create` contract after explicit approval. Accept the project brief and target duration, adapt one approved official API, and return a locally validated and mastered WAV in `MusicResult`. Record vendor, model, request reference, output checksum, commercial-use terms, per-attempt fees, and generation duration with the asset. Load credentials from the environment. Bound spend and request duration, preserve provider errors, and use provider-supported idempotency for safe retries. Keep the local music providers available for repeatable tests and budget-free production.

## Phase 1 architecture decisions

| Decision | Reason |
| --- | --- |
| Start with a synchronous Python CLI and a `src/` package. | A single process is enough to validate one channel and makes each run easy to observe. |
| Keep channel settings in JSON and validate them with Pydantic. | Channel briefs are easy to edit, validate, and review. Each SQLite project stores a snapshot so later edits preserve run history. |
| Store project state in SQLite and media in the local filesystem. | SQLite handles short, conditional state updates. Normal files let users open or inspect generated media directly. |
| Give each run a generated UUID and a matching artifact directory. | Repeated runs and concurrent CLI invocations get separate outputs. A retry starts a new project and preserves the previous result. |
| Inject the planner, music provider, image provider, and renderer as Python callables. | Individual steps can be replaced or tested through their inputs and outputs. |
| Use deterministic offline mocks and an FFmpeg MP4 render. | A two-second mono WAV and a still PPM image exercise real media assembly. The five-minute default is the low end of the pilot duration. |
| Write the MP4 to a temporary path and rename it after FFmpeg succeeds. | A normal render failure leaves the earlier artifacts available for inspection. |
| Load settings from exported environment variables and emit JSON logs to stderr. | A local shell is sufficient to configure the CLI. Stdout stays available for the project ID and status data. |
| Set future upload privacy to `private` in channel configuration and the content plan. | The intended privacy is explicit before upload integration begins. |

## Open issues

- A force-quit or machine shutdown can leave a `pending` or `running` record and partial files. Define recovery, retention, and backups before unattended runs. Artifact paths are absolute, so moving the data directory needs a path migration.
- Technical QA and user-provided rights declarations cover different questions. The generated preview still needs a person to review its sound and replace the placeholder artwork with a rights-cleared Istanbul café image.
- Validate render time and disk usage for 60–120 minute videos with realistic assets. Evaluate soundtrack reuse, sequencing, and loop transitions by listening to the results.
- Agree on provider selection, commercial-use terms, asset provenance, disclosure requirements, and spending limits before enabling real generation.
- Introduce schema migrations when the database shape changes. Evaluate persistence and scheduling limits once measured workload calls for them.
- Track actual per-request API cost (including rejected/retried takes) once live Lyria and Nano Banana runs begin. Currently `production_report.json` marks external-provider runs with `api_status: "external_provider_used"` rather than reporting `$0`.
- Verify live `lyria-4` and `gemini-nano-banana-3` API calls end-to-end with a real key before producing full 45–60 minute mixes. Keep `synthetic_media_disclosure` enabled on YouTube uploads.
- Audit hardening completed on branch `fix/reliability-qa-audit`: fixed `loudnorm` Pass 2 trim order, added Lyria max/returned duration guards, centralized GenAI client (`v1beta`, timeouts, exponential backoff retries, secret redaction), frame-aligned `xfade`/`settb=AVTB`/smooth breathing `zoompan`, `draft`/`release` GOP profiles, expanded media QA (`yuv420p`, stereo, sample rate, `faststart`, `blackdetect`, optional `-14 LUFS`/True Peak, thumbnail 2 MB check), SQLite WAL + `busy_timeout` + `list`/`recover` CLI, `run_tool` timeouts, optional `[ai]` extra, and GitHub Actions CI.

## Later phases

1. **Approved generation providers.** Review the first video and identify a creative quality gap. Add one official provider at a time after approval. Capture asset provenance, per-attempt cost, and failures against a budget.
2. **YouTube integration.** Add the official YouTube Data API and OAuth after explicit approval. Upload privately by default after a human approves the asset. Evaluate scheduling and publishing as a separate workflow.
3. **Channel operations.** Add a Streamlit dashboard for review, costs, and analytics when CLI use warrants it. Measure multi-channel workload before introducing background jobs or other infrastructure.

## Estimated operating costs

Phases 1 and 2 incurred **$0 in API and hosting fees**. Local disk space and electricity vary with usage.

Illustrative later costs in USD use public rates checked December 18, 2026. The examples use Lyria 2 at $0.06 per 30 seconds of generated audio and Imagen 4 at $0.04 per image. The scenarios budget two generated minutes per retained minute of unique music and four generated images per video. [Lyria 2 pricing](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/lyria-music-generation#pricing), [Imagen pricing](https://cloud.google.com/model-garden/pricing).

| Scenario | Unique music per video | Generation per video | Four videos per month |
| --- | ---: | ---: | ---: |
| 5–10 minute pilot | 5–10 minutes | $1.36–$2.56 | $5.44–$10.24 |
| 60–120 minute video with reused music | 15–30 minutes | $3.76–$7.36 | $15.04–$29.44 |
| 60–120 minute video with a fully new soundtrack | 60–120 minutes | $14.56–$28.96 | $58.24–$115.84 |

Budget planning, rendering, storage, and human review separately. For example, a 100 W workstation rendering for 30 minutes at $0.20/kWh would use about $0.01 in electricity. An optional 100 GB-month of Cloudflare R2 Standard storage would cost about $1.67 after the published free allowance at the new 2027 rate, with operations billed separately above their free allowance. [Cloudflare R2 pricing](https://developers.cloudflare.com/r2/pricing/).

