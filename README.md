# AI Media Factory

AI Media Factory is a local Python project for producing music videos. **Bosphorus Sessions** is the initial channel for Turkish-inspired jazz, cozy café jazz, and relaxing instrumentals. The channel brief calls for English metadata, an international audience, and Istanbul imagery.

## Run locally

Use Python 3.11 or later, FFmpeg with the `libx264` and AAC encoders, FFprobe, and FluidSynth with SF3 support. Run commands from the project root. On macOS with Homebrew, install the media tools with `brew install ffmpeg fluidsynth`.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'

mkdir -p "${AMF_DATA_DIR:-.media-factory}/assets"
curl -L --fail -o "${AMF_DATA_DIR:-.media-factory}/assets/FluidR3Mono_GM.sf3" \
  https://raw.githubusercontent.com/musescore/MuseScore/2.1/share/sound/FluidR3Mono_GM.sf3
curl -L --fail -o "${AMF_DATA_DIR:-.media-factory}/assets/FluidR3Mono-notices.md" \
  https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General_License.md

project_id=$(ai-media-factory produce-video --topic 'Rain on the Bosphorus')
ai-media-factory status "$project_id"
```

`produce-video` initializes SQLite automatically and defaults to the channel's five-minute duration. It writes draft metadata, a stereo WAV master, `background.jpg`, `final_video.mp4`, `thumbnail.jpg`, and the QA, production, and provenance reports under `.media-factory/artifacts/<project-id>/`. Local MIDI also saves `composition.mid`. The imported-audio route saves the supplied track's provenance and a new WAV master. The project ID goes to stdout and JSON event logs go to stderr. Use `--duration-seconds 5` for a quick smoke test, `--seed` to reproduce the composition, or `--channel-config` to choose a different brief.

The default soundtrack uses scored MIDI and the MIT-licensed FluidR3Mono GM instrument bank. The workflow verifies the default bank's SHA-256 digest. An alternate instrument bank accepts `--soundfont`, `--soundfont-license`, `--soundfont-source`, and optional `--soundfont-credit`. [MuseScore SoundFont reference](https://musescore.org/en/handbook/3/soundfonts-and-sfz-files), [License and attribution](https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General_License.md).

### AI-generated sessions (Lyria + Nano Banana)

Set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) in your shell and choose the Phase 3 providers explicitly. Local FluidSynth/placeholder and `--music`/`--image` import paths remain unchanged.

```sh
export GEMINI_API_KEY="your-key-here"

ai-media-factory produce-video --topic 'Late Night in Karaköy' \
  --audio-provider lyria \
  --visual-provider nano_banana \
  --reference-audio ./inputs/guitar_riff.wav \
  --duration-seconds 300
```

- **Lyria (`lyria-4`)** generates a cozy, late-night Turkish-inspired café jazz instrumental (no vocals), optionally seeded by a local WAV/MP3 `--reference-audio` (minimum 3 seconds), saves raw output (`lyria_raw.*`), and masters a stereo WAV normalized to `-14 LUFS` (two-pass FFmpeg `loudnorm` with smooth fade-in/fade-out).
- **Nano Banana (`gemini-nano-banana-3`)** generates a 16:9 master Istanbul café-window scene (`scene_01.jpg`), two composition-locked time-of-day/rain variations (`scene_02.jpg`, `scene_03.jpg`), and a 16:9 YouTube thumbnail (`thumbnail.jpg`) with `"BOSPHORUS SESSIONS"` and topic subtitle typography on the upper left.
- **Dynamic rendering:** Multi-scene videos crossfade smoothly (`xfade`) with subtle Ken Burns motion (`zoompan`), optional warm color grading (`--warm-grade`, enabled by default for `nano_banana`), and a title overlay (`--title-overlay` / `--no-title-overlay`, using `drawtext` when available or a Pillow PNG overlay fallback). `nano_banana` defaults to `1440p` (`2560x1440`) high-bitrate H.264/AAC; override with `--resolution 1080p` or `--resolution 1440p`.
- **Provenance & disclosure:** Every generated prompt, model ID, interaction ID, reference hash, SHA-256 digest, and YouTube synthetic-content disclosure note is logged to both `asset_provenance.json` and SQLite (`asset_provenance`). `metadata.json` flags `synthetic_media_disclosure: true` when AI providers are used.

### Bring your own assets

Supply a WAV or MP3 with at least the target duration and optionally a still JPEG, PNG, or WebP. Provide the actual source and license terms or permission for each imported asset. The default image is a labeled café-window illustration.

```sh
ai-media-factory produce-video --topic 'Rain on the Bosphorus' \
  --music ./inputs/track.wav --music-source 'Personal studio recording' \
  --music-license 'Owned by the channel operator' --music-credit 'Your artist name' \
  --image ./inputs/cafe.jpg --image-source 'Personal photo archive' \
  --image-license 'Owned by the channel operator' --image-credit 'Your photographer name'
```

### Review a video

The workflow checks the MP4 with FFprobe and fully decodes its video and audio streams with FFmpeg before renaming the candidate to `final_video.mp4`. The technical report includes durations, codecs, dimensions, stream counts, a file fingerprint, sample-peak screening, and silence thresholds. The WAV master and final audio use smooth fades. A failed attempt leaves a SQLite record and any available reports and intermediate assets. Run the same command again after fixing its error to start a new project directory.

Successful technical checks open a `pending` creative review. After a person watches and listens, record `approved` or `rejected` with an optional note. The status command shows the current decision.

```sh
ai-media-factory review "$project_id" approved --note 'Reviewed arrangement, mix, and artwork.'
```

### Phase 1 preview

`ai-media-factory produce --topic 'Rain on the Bosphorus'` still runs the mock preview. Its local directory holds `plan.json`, a two-second WAV loop, a placeholder PPM image, and the 640 × 360 `video.mp4`. `python -m ai_media_factory` works for all CLI commands.

## Environment

Defaults work with FFmpeg on `PATH`. Export overrides in the current shell. `.env.example` contains sourceable defaults.

| Variable | Default | Purpose |
| --- | --- | --- |
| `AMF_DATA_DIR` | `.media-factory` | Directory for `projects.sqlite3` and `artifacts/`. Relative paths use the current directory. |
| `AMF_LOG_LEVEL` | `INFO` | Standard log level, from `DEBUG` through `CRITICAL`. |
| `AMF_FFMPEG_BINARY` | `ffmpeg` | FFmpeg command name or executable path. |
| `AMF_FFPROBE_BINARY` | `ffprobe` | FFprobe command name or executable path. |
| `AMF_FLUIDSYNTH_BINARY` | `fluidsynth` | FluidSynth command name or executable path. |
| `GEMINI_API_KEY` | *(unset)* | API key for Lyria and Nano Banana (`GOOGLE_API_KEY` accepted as fallback). Never commit real keys or `.env`. |
| `AMF_AUDIO_PROVIDER` | `fluidsynth` | Audio provider: `fluidsynth`, `lyria`, or `import`. |
| `AMF_VISUAL_PROVIDER` | `placeholder` | Visual provider: `placeholder`, `nano_banana`, or `import`. |
| `AMF_LYRIA_MODEL` | `lyria-4` | Configurable Lyria model ID. |
| `AMF_NANO_BANANA_MODEL` | `gemini-nano-banana-3` | Configurable Nano Banana model ID. |

Use `ai-media-factory list [--status running]` to inspect recent runs and `ai-media-factory recover` to mark leftover `running` projects as `failed` after an interrupted process. Install optional AI provider dependencies with `pip install -e '.[ai]'` (included in `.[dev]`).

## Project layout

| Path | Purpose |
| --- | --- |
| `channels/` | Validated JSON channel configurations |
| `src/ai_media_factory/` | CLI, models, settings, storage, pipeline, mock providers, FFmpeg renderer, and JSON logs |
| `tests/` | Unit tests and short local media integration tests |
| `ROADMAP.md` | Progress tracker, architecture decisions, open issues, and cost estimates |
| `AGENTS.md` | Scope and development rules |

## Tests

```sh
python -m pytest -q
```

The tests use temporary data and short media fixtures. Tests that need FFmpeg, FFprobe, or the installed SoundFont and FluidSynth are skipped when those dependencies are unavailable. Use the full `produce-video` command for a separate five-minute end-to-end run.

