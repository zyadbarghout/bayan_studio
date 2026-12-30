"""Speechmatics, an online speech service, for the lectures where the user chose it.

The recording is uploaded for this, and deleted there as soon as the text has arrived.
"""

import io
import json
import re
import time
from pathlib import Path

import httpx

from . import models

URL = "https://eu1.asr.api.speechmatics.com/v2"
CODES = {"zh": "cmn"}  # where Speechmatics uses another code than this program


class Unavailable(RuntimeError):
    """Why Speechmatics could not do it, worded to follow "because Speechmatics ..."."""


class _Upload(io.FileIO):
    """A file that reports how much of it has been sent. `report` may raise to stop."""

    def __init__(self, path: Path, report: models.Report) -> None:
        super().__init__(path)
        self.report, self.total = report, path.stat().st_size

    def read(self, size: int = -1) -> bytes:
        self.report("sending the recording to Speechmatics", self.tell() / self.total)
        return super().read(size)


def _ask(client: httpx.Client, method: str, path: str, tries: int = 1, **options) -> dict:
    for remaining in reversed(range(tries)):
        try:
            response = client.request(method, URL + path, **options)
            break
        except httpx.TransportError as error:
            if not remaining:
                raise Unavailable("could not be reached") from error
            time.sleep(3)
    if response.status_code == 401:
        raise Unavailable("did not accept the key")
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    if response.is_error:
        raise Unavailable(f'refused: {answer.get("detail") or answer.get("error") or response.status_code}')
    return answer


def check_key(key: str) -> None:
    with httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=15) as client:
        _ask(client, "GET", "/jobs", params={"limit": 1})


def words_of(results: list[dict]) -> list[dict]:
    """Words as speech.transcribe gives them, with punctuation attached and speakers named."""
    words: list[dict] = []
    for item in results:
        best = (item.get("alternatives") or [{}])[0]
        if item["type"] == "punctuation" and words:
            words[-1]["w"] += best["content"]
        elif item["type"] == "word":
            word = {"w": best["content"], "s": round(item["start_time"], 2), "e": round(item["end_time"], 2), "p": round(best.get("confidence", 1.0), 2)}
            if found := re.fullmatch(r"S(\d+)", best.get("speaker", "")):
                word["speaker"] = f"Speaker {found[1]}"
            elif words and "speaker" in words[-1]:
                word["speaker"] = words[-1]["speaker"]
            words.append(word)
    return words


def transcribe(audio: Path, key: str, language: str | None, terms: str, speakers: bool, report: models.Report) -> tuple[list[dict], str]:
    """Words with times and probabilities, and the spoken language."""
    config = {"model": "enhanced", "language": CODES.get(language, language) if language else "auto"}
    if speakers:
        config["diarization"] = "speaker"
    if vocabulary := [{"content": term.strip()} for term in re.split(r"[,،;\n]", terms) if term.strip()]:
        config["additional_vocab"] = vocabulary
    with httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=60) as client:
        with _Upload(audio, report) as recording:
            job = _ask(client, "POST", "/jobs", data={"config": json.dumps({"type": "transcription", "transcription_config": config})},
                       files={"data_file": (audio.name, recording, "audio/wav")})["id"]
        # The recording is there and being paid for: a short loss of the connection must not waste it.
        # shortcut: closing the program during this sends the recording again, keep the job's id if that happens often
        try:
            while True:
                report("listening at Speechmatics", 0.0)
                state = _ask(client, "GET", f"/jobs/{job}", tries=20)["job"]
                if state["status"] == "done":
                    break
                if state["status"] != "running":
                    reasons = "; ".join(error.get("message", "") for error in state.get("errors") or [])
                    raise Unavailable(f"could not process the recording ({reasons or state['status']})")
                time.sleep(3)
            results = _ask(client, "GET", f"/jobs/{job}/transcript", tries=20, params={"format": "json-v2"})["results"]
        finally:  # also when the lecture was stopped: nothing stays there, and a running job costs nothing more
            try:
                _ask(client, "DELETE", f"/jobs/{job}", params={"force": "true"})
            except Unavailable:
                pass  # Speechmatics deletes it itself after 7 days
    spoken = language or next((best["language"] for item in results for best in item.get("alternatives", []) if best.get("language")), "")
    return words_of(results), next((ours for ours, theirs in CODES.items() if theirs == spoken), spoken)
