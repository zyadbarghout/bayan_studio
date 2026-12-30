"""Get a lecture onto this computer, extract its audio, and write subtitled videos."""

import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import imageio_ffmpeg

# Containers every current browser plays; anything else gets a playable copy.
PLAYABLE = {".mp4", ".m4v", ".webm", ".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac"}
Progress = Callable[[float], None]


def _seconds(text: bytes) -> float:
    hours, minutes, seconds = text.split(b":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def ffmpeg(arguments: list[str], progress: Progress, cwd: Path | None = None) -> None:
    """Run ffmpeg. `progress` may raise to stop it."""
    process = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *arguments],
                               stderr=subprocess.PIPE, cwd=cwd)
    duration, tail = 0.0, b""
    try:
        while chunk := process.stderr.read(256):
            tail = (tail + chunk)[-4000:]
            if not duration and (found := re.search(rb"Duration: (\d+:\d+:[\d.]+)", tail)):
                duration = _seconds(found[1])
            if duration and (times := re.findall(rb"time=(\d+:\d+:\d+\.\d+)", tail)):
                progress(min(1.0, _seconds(times[-1]) / duration))
    except BaseException:
        process.kill()
        raise
    finally:
        process.stderr.close()
        process.wait()
    if process.returncode:
        reason = tail.decode(errors="replace").strip().splitlines()
        raise RuntimeError(f"This file could not be read as video or audio ({reason[-1] if reason else 'unknown error'}).")


def fetch(url: str, folder: Path, progress: Progress) -> tuple[Path, str, str]:
    """Download one online video: (file, title, channel)."""
    import yt_dlp

    def hook(status: dict) -> None:
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        progress(status.get("downloaded_bytes", 0) / total if total else 0.0)

    options = {
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "cachedir": False, "retries": 5,
        # H.264 plays in every browser. 720p keeps files small; the sound is the same.
        "format": "bv*[vcodec^=avc1][height<=720]+ba[ext=m4a]/b[ext=mp4]/b/ba",
        "merge_output_format": "mp4", "ffmpeg_location": imageio_ffmpeg.get_ffmpeg_exe(),
        "outtmpl": str(folder / "source.%(ext)s"), "progress_hooks": [hook],
        "js_runtimes": {"deno": {}, "node": {}},  # YouTube needs one; Deno is installed with this program
    }
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url)
            if info.get("_type") == "playlist":
                raise RuntimeError("That link is a playlist. Paste the link of one video.")
            return Path(info["requested_downloads"][0]["filepath"]), info.get("title") or "", info.get("uploader") or ""
    except yt_dlp.utils.DownloadError as error:
        message = str(error).lower()
        if "sign in" in message or "bot" in message:
            reason = "The site wants a sign-in for this video. Download it yourself and add the file here."
        elif "private" in message or "unavailable" in message or "removed" in message:
            reason = "This video is private or no longer available."
        else:
            reason = "The video could not be downloaded. Check the link, or download it yourself and add the file here."
        raise RuntimeError(reason) from error


def playable(source: Path, progress: Progress) -> Path:
    """The file itself when browsers can play it, otherwise an MP4 copy."""
    if source.suffix.lower() in PLAYABLE:
        return source
    target = source.with_name("playable.mp4")
    ffmpeg(["-i", str(source), "-map", "0:v:0?", "-map", "0:a:0", "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(target)], progress)
    return target


def extract_audio(source: Path, target: Path, start: float | None, end: float | None, progress: Progress) -> None:
    """16 kHz mono WAV of the chosen part of the recording."""
    span = [*(["-ss", str(start)] if start else []), *(["-to", str(end)] if end else [])]
    ffmpeg([*span, "-i", str(source), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(target)], progress)


def burn_subtitles(source: Path, subtitles: Path, target: Path, progress: Progress) -> None:
    # Run inside the folder: the subtitles filter cannot take a Windows path with a drive letter.
    # Encoding=-1 lets the text decide its direction; otherwise Arabic and Urdu get their brackets and full stops on the wrong side.
    style = "FontName=Arial,FontSize=20,Outline=2,Shadow=0,MarginV=24,Encoding=-1"
    ffmpeg(["-i", str(source.resolve()), "-vf", f"subtitles={subtitles.name}:force_style='{style}'", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(target.resolve())], progress, cwd=subtitles.parent)
