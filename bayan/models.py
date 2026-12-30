"""Pinned, checksum-verified downloads of the free models and reference texts.

Everything is fetched once, on first use, into `models/`. Interrupted downloads resume.
"""

import hashlib
import json
import platform
import shutil
import tarfile
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import httpx

from . import DATASETS, MODELS
from .languages import LANGUAGES

HF = "https://huggingface.co"
WHISPER = f"{HF}/Systran/faster-whisper-large-v3/resolve/edaa852ec7e145841d8ffdb056a99866b5f0a478"
COHERE = f"{HF}/handy-computer/cohere-transcribe-2.0-gguf/resolve/c5ee570b152bafdede71a08da15a10526d889209"
COHERE_SMALL = f"{HF}/handy-computer/cohere-transcribe-2.0-nano-gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11"
TRANSLATOR = f"{HF}/tencent/Hy-MT2-7B-GGUF/resolve/0924f827befbb4f3db4cea8a07dc74fa94024662"
SPEAKERS = f"{HF}/nvidia/Nemotron-3-Diarization/resolve/52a432672732425e4c19765b9fec9b5810e6f4ba"
HADITH = f"{HF}/datasets/quranlab/hadith/resolve/1e913787239e31e925377c0a461551d290a67a1a"
QURANENC = "https://quranenc.com/api/v1"
LLAMA_BUILD = "b13368"  # the build published as llama.cpp v1.2.0
LLAMA = {
    ("Windows", "AMD64"): ("win-vulkan-x64.zip", "77549767d85ad0fa04d8c5823394baad7b24ee032e2f444b065c65d51e125a07"),
    ("Linux", "x86_64"): ("ubuntu-vulkan-x64.tar.gz", "cf3808175fe69d93f2b5283a9585638603cb61a7b4e6bb7e03fc2f8994ebddd5"),
    ("Darwin", "arm64"): ("macos-arm64.tar.gz", "615d610946ca893197d29d6fe4fced29db4a65aafc06c6883617902cdf8b066c"),
}
HADITH_COLLECTIONS = ("bukhari", "muslim", "abudawud", "tirmidhi", "nasai", "ibnmajah", "malik", "ahmad", "darimi")

Report = Callable[[str, float], None]  # (what, fraction done)


class File(NamedTuple):
    url: str
    path: Path
    sha256: str | None = None


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download(file: File, what: str, report: Report) -> Path:
    if file.path.exists():
        return file.path
    file.path.parent.mkdir(parents=True, exist_ok=True)
    part = file.path.with_name(file.path.name + ".part")
    done = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "bayan-studio", **({"Range": f"bytes={done}-"} if done else {})}
    with httpx.stream("GET", file.url, headers=headers, follow_redirects=True, timeout=60) as response:
        if response.status_code == 416:  # the partial file is already complete
            pass
        else:
            response.raise_for_status()
            resumed = response.status_code == 206
            done = done if resumed else 0
            total = done + int(response.headers.get("content-length") or 0)
            with part.open("ab" if resumed else "wb") as output:
                for chunk in response.iter_bytes(1 << 20):
                    output.write(chunk)
                    done += len(chunk)
                    report(what, min(1.0, done / total) if total else 0.0)
    if file.sha256 and _sha256(part) != file.sha256:
        part.unlink()
        raise RuntimeError(f"The download of {file.path.name} was damaged. Please try again.")
    part.replace(file.path)
    return file.path


def whisper(report: Report) -> Path:
    folder = MODELS / "whisper-large-v3"
    for name in ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json"):
        download(File(f"{WHISPER}/{name}", folder / name), "speech model", report)
    download(File(f"{WHISPER}/model.bin", folder / "model.bin",
                  "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"), "speech model", report)
    return folder


def cohere(report: Report) -> tuple[Path, Path]:
    folder = MODELS / "cohere-transcribe-2.0"
    large, small = "cohere-transcribe-2.0-Q8_0.gguf", "cohere-transcribe-2.0-nano-Q8_0.gguf"
    return (download(File(f"{COHERE}/{large}", folder / large, "5541edf296d1c2eac72aa299d653ad750dc1161c8986e1a3df560c3f1507d9ca"),
                     "speech model", report),
            download(File(f"{COHERE_SMALL}/{small}", folder / small, "2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89"),
                     "small speech model", report))


def translator(report: Report) -> Path:
    return download(File(f"{TRANSLATOR}/Hy-MT2-7B-Q4_K_M.gguf", MODELS / "hy-mt2-7b" / "Hy-MT2-7B-Q4_K_M.gguf",
                         "9f96256500f3fc1ab4d64336b58f52a949a95ad7516b0c229476eef782f9f77b"),
                    "translation model", report)


def llama_server(report: Report) -> Path:
    installed = shutil.which("llama-server")
    if installed:
        return Path(installed)
    folder = MODELS / f"llama-{LLAMA_BUILD}"
    name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
    found = next(folder.rglob(name), None)
    if found:
        return found
    asset = LLAMA.get((platform.system(), platform.machine()))
    if asset is None:
        raise RuntimeError("Install llama.cpp (llama-server) for this computer, or add a DeepL key in Settings.")
    archive = download(File(
        f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/llama-{LLAMA_BUILD}-bin-{asset[0]}",
        MODELS / asset[0], asset[1]), "translation engine", report)
    # Unpack beside the target and rename, so an interrupted unpack is never mistaken for an install.
    unpacked = folder.with_name(folder.name + ".part")
    shutil.rmtree(unpacked, ignore_errors=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            source.extractall(unpacked)
    else:
        with tarfile.open(archive) as source:
            source.extractall(unpacked, filter="data")
    unpacked.replace(folder)
    archive.unlink()
    return next(folder.rglob(name))


def speaker_model(report: Report) -> Path:
    folder = MODELS / "nemotron-3-diarization"
    for name in ("config.json", "processor_config.json", "model.safetensors"):
        download(File(f"{SPEAKERS}/{name}", folder / name), "speaker model", report)
    return folder


def hadith_arabic(report: Report) -> list[Path]:
    return [download(File(f"{HADITH}/{name}-ar/train-00000-of-00001.parquet", MODELS / "hadith" / f"{name}-ar.parquet"),
                     "hadith texts", report) for name in (*HADITH_COLLECTIONS, "hadeethenc")]


def hadith_translation(language: str, report: Report) -> Path:
    return download(File(f"{HADITH}/hadeethenc-{language}/train-00000-of-00001.parquet",
                         MODELS / "hadith" / f"hadeethenc-{language}.parquet"), "hadith translations", report)


def quran_translation(language: str, report: Report) -> Path | None:
    """The reviewed QuranEnc edition for a language, or None where there is none."""
    key = LANGUAGES[language].quran
    if key is None:
        return None
    bundled = DATASETS / "quran" / "quranenc-saheeh-en.json"
    if language == "en":
        return bundled
    target = MODELS / "quran" / f"{key}.json"
    if target.exists():
        return target
    report("Quran translation", 0.0)
    with httpx.Client(headers={"User-Agent": "bayan-studio"}, timeout=30, follow_redirects=True) as client:
        def fetch(path: str) -> dict:
            response = client.get(f"{QURANENC}/{path}")
            response.raise_for_status()
            return response.json()

        catalogue = fetch(f"translations/list/{language}?localization=en")["translations"]
        edition = next(item for item in catalogue if item["key"] == key)
        with ThreadPoolExecutor(6) as pool:
            chapters = pool.map(lambda number: fetch(f"translation/sura/{key}/{number}")["result"], range(1, 115))
            verses = [{"chapter": int(row["sura"]), "verse": int(row["aya"]), "text": row["translation"]}
                      for chapter in chapters for row in chapter]
    if len(verses) != 6236:
        raise RuntimeError(f"QuranEnc returned {len(verses)} verses for {key}, expected 6236")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.write_text(json.dumps({
        "metadata": {"edition": f'{edition["title"]} v{edition["version"]}', "source_name": "QuranEnc.com"},
        "quran": verses}, ensure_ascii=False), encoding="utf-8")
    part.replace(target)
    return target
