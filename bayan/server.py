"""The web page's API. It listens on this computer only."""

import json
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import settings, speakers, speech, speechmatics
from .captions import subtitles, transcript
from .languages import LANGUAGES
from .lectures import Lectures
from .pipeline import translate_segment
from .translate import local

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
SOURCES = {"ar": "Arabic", "auto": "Detect automatically", **{code: language.name for code, language in LANGUAGES.items()}}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.lectures = Lectures()
    threading.Thread(target=app.state.lectures.run, daemon=True).start()
    yield
    local.stop()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def only_this_computer(request: Request, call_next):
    """Other websites open in the same browser must not read or change lectures."""
    origin = request.headers.get("origin")
    if request.url.hostname not in LOCAL_HOSTS or (origin and urlsplit(origin).netloc != request.headers.get("host")):
        return JSONResponse({"detail": "Only available on this computer."}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"  # a new version of the program must not run with the old page
    return response


class NewLecture(BaseModel):
    title: str = Field("", max_length=300)
    lecturer: str = Field("", max_length=200)
    url: str = Field("", max_length=2000, pattern=r"^(https?://\S+)?$")
    source: str = "ar"
    languages: list[str]
    terms: str = Field("", max_length=500)
    speakers: bool = False
    engine: Literal["local", "speechmatics"] = "local"
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def known(self):
        if self.source not in SOURCES or not set(self.languages) <= set(LANGUAGES):
            raise ValueError("Unknown language")
        if self.end and self.end <= (self.start or 0):
            raise ValueError("The end must come after the start")
        return self


class Edit(BaseModel):
    text: str | None = Field(None, max_length=5000)
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, ge=0)
    reviewed: bool | None = None
    translations: dict[str, str] = {}


class LanguageChoice(BaseModel):
    language: str


class Settings(BaseModel):
    """An empty key removes the saved one; a key that is left out stays as it is."""
    deepl_key: str | None = Field(None, max_length=200, pattern=r"^\s*[!-~]*\s*$")
    speechmatics_key: str | None = Field(None, max_length=200, pattern=r"^\s*[!-~]*\s*$")


def find(request: Request, lecture_id: str) -> dict:
    lecture = request.app.state.lectures.all.get(lecture_id)
    if lecture is None:
        raise HTTPException(404, "This lecture no longer exists.")
    return lecture


def find_segment(lecture: dict, number: int) -> dict:
    if not 0 <= number < len(lecture["segments"]):
        raise HTTPException(404, "This caption no longer exists.")
    return lecture["segments"][number]


def is_audio(lecture: dict) -> bool:
    return Path(lecture["file"]).suffix in {".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac"}


def summary(lecture: dict) -> dict:
    fields = ("id", "title", "lecturer", "created", "status", "step", "progress", "error", "source", "languages", "video_languages")
    return {**{name: lecture[name] for name in fields}, "heard_by": lecture.get("heard_by", ""), "captions": len(lecture["segments"]),
            "reviewed": sum(segment["reviewed"] for segment in lecture["segments"])}


@app.get("/api/options")
def options() -> dict:
    return {"languages": {code: {"name": language.name, "rtl": language.rtl, "quran": bool(language.quran)} for code, language in LANGUAGES.items()},
            "sources": SOURCES, "speakers": speakers.available(), "without_terms": sorted(speech.COHERE),
            "deepl": bool(settings.load().get("deepl_key")), "speechmatics": bool(settings.load().get("speechmatics_key"))}


@app.put("/api/settings")
def change_settings(values: Settings) -> dict:
    changed = {name: key.strip() for name, key in values.model_dump(exclude_none=True).items()}
    if changed.get("speechmatics_key"):
        try:
            speechmatics.check_key(changed["speechmatics_key"])
        except speechmatics.Unavailable as error:
            raise HTTPException(422, f"The key was not saved: Speechmatics {error}.") from error
    settings.save({**settings.load(), **changed})
    return options()


@app.get("/api/lectures")
def list_lectures(request: Request) -> list[dict]:
    store = request.app.state.lectures
    with store.lock:
        return sorted(map(summary, store.all.values()), key=lambda item: -item["created"])


@app.post("/api/lectures")
def add_lecture(request: Request, new: NewLecture) -> dict:
    if new.engine == "speechmatics" and not settings.load().get("speechmatics_key"):
        raise HTTPException(422, "Add a Speechmatics key in Settings first.")
    if new.speakers and new.engine == "local" and not speakers.available():
        raise HTTPException(422, "Speaker labels need an extra install. See the README.")
    fields = new.model_dump(exclude={"start", "end", "url"})
    return summary(request.app.state.lectures.add(**fields, url=new.url, **{"from": new.start, "to": new.end},
                                                  **({} if new.url else {"status": "uploading"})))


@app.put("/api/lectures/{lecture_id}/file")
async def upload(request: Request, lecture_id: str, name: str) -> dict:
    store, lecture = request.app.state.lectures, find(request, lecture_id)
    if lecture["status"] != "uploading":
        raise HTTPException(409, "This lecture already has a file.")
    suffix = Path(name).suffix.lower()
    target = store.path(lecture_id) / f'source{suffix if re.fullmatch(r"[.][a-z0-9]{1,5}", suffix) else ".bin"}'
    with target.open("wb") as output:
        async for chunk in request.stream():
            await run_in_threadpool(output.write, chunk)
    with store.lock:
        lecture.update(file=target.name, title=lecture["title"] or Path(name).stem)
    store.queue(lecture)
    return summary(lecture)


@app.get("/api/lectures/{lecture_id}")
def read_lecture(request: Request, lecture_id: str) -> Response:
    store = request.app.state.lectures
    lecture = find(request, lecture_id)
    videos = [code for code in {*lecture["languages"], lecture["source"]} if (store.path(lecture_id) / f"video-{code}.mp4").exists()]
    with store.lock:  # written out here, because the queue may be changing the captions
        body = json.dumps({**summary(lecture), "segments": lecture["segments"], "videos": videos, "audio": is_audio(lecture)}, ensure_ascii=False)
    return Response(body, media_type="application/json")


@app.delete("/api/lectures/{lecture_id}")
def delete_lecture(request: Request, lecture_id: str) -> None:
    request.app.state.lectures.delete(find(request, lecture_id))


@app.post("/api/lectures/{lecture_id}/stop")
def stop_lecture(request: Request, lecture_id: str) -> None:
    request.app.state.lectures.stop(find(request, lecture_id))


@app.post("/api/lectures/{lecture_id}/continue")
def continue_lecture(request: Request, lecture_id: str) -> None:
    lecture = find(request, lecture_id)
    if not lecture["file"] and not lecture["url"]:
        raise HTTPException(409, "The file did not finish uploading. Delete this lecture and add it again.")
    request.app.state.lectures.queue(lecture)


def _queue_language(request: Request, lecture_id: str, field: str, code: str, allowed: set[str]) -> None:
    store, lecture = request.app.state.lectures, find(request, lecture_id)
    if code not in allowed:
        raise HTTPException(422, "Unknown language")
    if not lecture["segments"]:
        raise HTTPException(409, "Wait until the lecture has been transcribed.")
    with store.lock:
        if code not in lecture[field]:
            lecture[field].append(code)
        lecture["again"] = lecture["status"] == "working"
        store.queue(lecture)


@app.post("/api/lectures/{lecture_id}/languages")
def add_language(request: Request, lecture_id: str, choice: LanguageChoice) -> None:
    _queue_language(request, lecture_id, "languages", choice.language, set(LANGUAGES))


@app.post("/api/lectures/{lecture_id}/videos")
def add_video(request: Request, lecture_id: str, choice: LanguageChoice) -> None:
    lecture = find(request, lecture_id)
    if is_audio(lecture):
        raise HTTPException(409, "This recording has no picture. Download the subtitles instead.")
    _queue_language(request, lecture_id, "video_languages", choice.language, {*lecture["languages"], lecture["source"]})


@app.patch("/api/lectures/{lecture_id}/segments/{number}")
def edit_segment(request: Request, lecture_id: str, number: int, edit: Edit) -> dict:
    store = request.app.state.lectures
    with store.lock:
        lecture = find(request, lecture_id)
        segment = find_segment(lecture, number)
        start, end = edit.start if edit.start is not None else segment["start"], edit.end if edit.end is not None else segment["end"]
        if end <= start:
            raise HTTPException(422, "A caption must end after it starts.")
        if not set(edit.translations) <= set(lecture["languages"]):
            raise HTTPException(422, "Unknown language")
        segment.update(start=start, end=end)
        if edit.text is not None and edit.text.strip() != segment["text"]:
            segment["text"] = edit.text.strip()
            for translation in segment["translations"].values():
                translation["check"] = "The original text was changed after this translation."
        for code, text in edit.translations.items():
            segment["translations"][code] = {"text": text.strip(), "by": "you"}
        if edit.reviewed is not None:
            segment["reviewed"] = edit.reviewed
        store.save(lecture)
        return segment


@app.post("/api/lectures/{lecture_id}/segments/{number}/translate")
def translate_again(request: Request, lecture_id: str, number: int) -> dict:
    """Translate one caption again, for example after its Arabic was corrected."""
    store, lecture = request.app.state.lectures, find(request, lecture_id)
    segment = find_segment(lecture, number)
    for language in lecture["languages"]:
        result = translate_segment(lecture, segment, language, lambda what, fraction: None)
        with store.lock:
            segment["translations"][language] = result
            store.save(lecture)
    return segment


@app.post("/api/lectures/{lecture_id}/segments/{number}/quotation/{action}")
def decide_quotation(request: Request, lecture_id: str, number: int, action: Literal["accept", "reject"]) -> dict:
    """Confirm a possible verse or hadith, or remove a wrong one; then translate accordingly."""
    store, lecture = request.app.state.lectures, find(request, lecture_id)
    segment = find_segment(lecture, number)
    if not segment["ref"]:
        raise HTTPException(409, "This caption has no quotation.")
    with store.lock:
        reference = segment["ref"]
        reference["state"] = "applied" if action == "accept" else "rejected"
        if action == "accept" and reference["kind"] == "quran":
            segment["text"] = reference["arabic"]
        elif action == "reject" and segment["text"] == reference["arabic"]:
            segment["text"] = segment["heard"]
        store.save(lecture)
    return translate_again(request, lecture_id, number)


@app.get("/api/lectures/{lecture_id}/media")
def play(request: Request, lecture_id: str) -> FileResponse:
    lecture = find(request, lecture_id)
    path = request.app.state.lectures.path(lecture_id) / (lecture.get("play") or lecture["file"] or "missing")
    if not path.is_file():
        raise HTTPException(404, "The video is not ready yet.")
    return FileResponse(path)


@app.get("/api/lectures/{lecture_id}/export/{kind}")
def export(request: Request, lecture_id: str, kind: Literal["srt", "vtt", "html", "mp4"], language: str) -> Response:
    store = request.app.state.lectures
    lecture = find(request, lecture_id)
    if language not in {*lecture["languages"], lecture["source"]}:
        raise HTTPException(422, "Unknown language")
    name = f'{re.sub(r"[^\w \-]", "", lecture["title"]).strip() or "lecture"}.{language}.{kind}'
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}
    if kind == "mp4":
        path = store.path(lecture_id) / f"video-{language}.mp4"
        if not path.exists():
            raise HTTPException(404, "This video has not been made yet.")
        return FileResponse(path, headers=headers)
    with store.lock:
        if kind == "html":
            rtl = {"ar", *(code for code, item in LANGUAGES.items() if item.rtl)}
            return HTMLResponse(transcript(lecture, list(dict.fromkeys([lecture["source"], language])), rtl), headers=headers)
        return Response(subtitles(lecture, language, kind), media_type="text/vtt" if kind == "vtt" else "application/x-subrip", headers=headers)


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC))
