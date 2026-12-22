import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Protocol

from .assets import AssetInput, AssetProvenance, provenance
from .composition import BPM, write_composition
from .media_tools import MediaTools, executable, run_tool
from .models import ContentProject

SOUNDFONT_NAME = "FluidR3Mono_GM.sf3"
SOUNDFONT_URL = f"https://raw.githubusercontent.com/musescore/MuseScore/2.1/share/sound/{SOUNDFONT_NAME}"
SOUNDFONT_SHA256 = "cfcd66d89e8386823400eca64934b14fbea7bf48ba1f00d21189af1262794ec2"
SOUNDFONT_LICENSE_URL = "https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General_License.md"
SAMPLE_RATE = 44_100


@dataclass(frozen=True)
class MusicResult:
    audio: Path
    provenance: list[AssetProvenance]
    details: dict
    timings_seconds: dict[str, float] = field(default_factory=dict)


class MusicProvider(Protocol):
    def create(self, project: ContentProject, output_dir: Path, tools: MediaTools) -> MusicResult:
        """Produce mastered PCM audio and describe its sources."""


@dataclass(frozen=True)
class ImportMusicProvider:
    asset: AssetInput

    def create(self, project: ContentProject, output_dir: Path, tools: MediaTools) -> MusicResult:
        source = self.asset.path.expanduser().resolve(strict=True)
        if source.suffix.lower() not in (".wav", ".mp3") or not source.is_file():
            raise ValueError("Music input must be a regular WAV or MP3 file.")

        output = output_dir / "music.wav"
        with TemporaryDirectory(prefix=".music-import-", dir=output_dir) as temporary:
            snapshot = Path(temporary) / source.name
            shutil.copyfile(source, snapshot)
            info = tools.probe(snapshot)
            container = info.get("format", {})
            audio = [stream for stream in info.get("streams", []) if stream.get("codec_type") == "audio"]
            if container.get("format_name") != source.suffix.lower()[1:] or len(audio) != 1:
                raise ValueError("Music input must contain one audio stream in a matching WAV or MP3 container.")
            source_duration = tools.decoded_audio_seconds(snapshot)
            if source_duration < project.duration_seconds - 0.05:
                raise ValueError(f"Music input must contain at least {project.duration_seconds} seconds of audio.")
            imported = provenance(
                snapshot, "source_audio", source=self.asset.source, license=self.asset.license,
                credit=self.asset.credit,
            )
            master_audio(tools, snapshot, output, project.duration_seconds)

        return MusicResult(output, [imported], {"provider": "import", "source_duration_seconds": source_duration})


@dataclass(frozen=True)
class LocalMIDIMusicProvider:
    soundfont: Path | AssetInput
    fluidsynth_binary: str = "fluidsynth"
    seed: int = 42

    def create(self, project: ContentProject, output_dir: Path, tools: MediaTools) -> MusicResult:
        synth = executable(self.fluidsynth_binary, "AMF_FLUIDSYNTH_BINARY")
        if isinstance(self.soundfont, AssetInput):
            supplied, path = self.soundfont, self.soundfont.path
        else:
            supplied, path = None, self.soundfont
        font = path.expanduser().resolve()
        if not font.is_file():
            raise FileNotFoundError(f"SoundFont missing at {font}. See the README for the instrument bank setup.")
        with font.open("rb") as stream:
            header = stream.read(12)
        if header[:4] != b"RIFF" or header[8:12] != b"sfbk":
            raise ValueError("The instrument bank must be a valid SF2 or SF3 SoundFont.")

        bank = provenance(
            font, "instrument_bank",
            source=supplied.source if supplied else SOUNDFONT_URL,
            license=supplied.license if supplied else f"MIT ({SOUNDFONT_LICENSE_URL})",
            credit=supplied.credit if supplied else "FluidR3 by Frank Wen; mono conversion by Michael Cowgill",
        )
        if not supplied and bank.sha256 != SOUNDFONT_SHA256:
            raise ValueError("Default SoundFont fingerprint differs from the documented FluidR3Mono bank.")
        synth_version = run_tool(synth, "--version").stdout.splitlines()[0]

        midi = output_dir / "composition.mid"
        music = output_dir / "music.wav"
        started = perf_counter()
        sections = write_composition(midi, project.duration_seconds, self.seed)
        composed_seconds = perf_counter() - started
        with TemporaryDirectory(prefix=".synth-", dir=output_dir) as scratch:
            raw = Path(scratch) / "synth.wav"
            started = perf_counter()
            run_tool(
                synth, "-niq", "-f", os.devnull, "-r", str(SAMPLE_RATE), "-g", "1.55",
                "-T", "wav", "-O", "float", "-F", raw, font, midi,
            )
            rendered_seconds = perf_counter() - started
            started = perf_counter()
            master_audio(tools, raw, music, project.duration_seconds)
            mastered_seconds = perf_counter() - started

        score = provenance(
            midi, "composition", source="Locally generated MIDI score", license="Original project-generated music",
            credit="AI Media Factory",
        )
        return MusicResult(
            music, [score, bank],
            {"provider": "local_midi", "synthesizer": synth_version, "tempo_bpm": BPM,
             "seed": self.seed, "sections": sections},
            {"midi_composition": composed_seconds, "fluidsynth_render": rendered_seconds,
             "audio_mastering": mastered_seconds},
        )


def master_audio(tools: MediaTools, source: Path, output: Path, duration: int) -> None:
    fade_in = min(0.6, duration * 0.1)
    fade_out = min(2.5, duration * 0.24)
    filters = (
        "apad,"
        f"atrim=duration={duration},afade=t=in:d={fade_in:.3f},"
        f"afade=t=out:st={duration - fade_out:.3f}:d={fade_out:.3f}"
    )
    partial = output.with_suffix(".partial.wav")
    try:
        run_tool(
            tools.ffmpeg, "-v", "error", "-y", "-xerror", "-err_detect", "explode", "-protocol_whitelist",
            "file,pipe", "-i", source.resolve(), "-map", "0:a:0", "-af", filters,
            "-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", "2", partial,
        )
        if partial.stat().st_size <= 44:
            raise RuntimeError("Audio mastering produced no samples.")
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)

