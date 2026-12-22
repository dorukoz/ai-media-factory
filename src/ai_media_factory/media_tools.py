import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


def executable(command: str, variable: str) -> str:
    path = shutil.which(os.path.expanduser(command))
    if path is None:
        raise FileNotFoundError(f"Executable {command!r} was not found. Install it or set {variable}.")
    return str(Path(path).absolute())


def run_tool(*command: str | Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", check=False,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-4000:]
        raise RuntimeError(f"{Path(command[0]).name} exited with code {result.returncode}. {detail}")
    return result


@dataclass(frozen=True)
class MediaTools:
    ffmpeg: str
    ffprobe: str

    def probe(self, path: Path) -> dict:
        result = run_tool(
            self.ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe", "-show_format",
            "-show_streams", "-of", "json", path.resolve(),
        )
        return json.loads(result.stdout)

    def decoded_audio_seconds(self, path: Path) -> float:
        result = run_tool(
            self.ffmpeg, "-v", "error", "-xerror", "-err_detect", "explode",
            "-protocol_whitelist", "file,pipe", "-i", path.resolve(), "-map", "0:a:0",
            "-af", "asetpts=N/SR/TB", "-progress", "pipe:1", "-stats_period", "60", "-f", "null", "-",
        )
        progress = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        microseconds = progress.get("out_time_us", "")
        return int(microseconds) / 1_000_000 if microseconds.isdigit() else 0.0

