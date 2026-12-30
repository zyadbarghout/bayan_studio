"""What happens to a lecture: fetch, listen, find quotations, cut into captions, translate, make videos.

Every step keeps its result, so a lecture that was stopped or failed continues where it was.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from . import media, models, references, settings, speakers, speech, speechmatics
from .arabic import repair_formulas
from .captions import split_captions, subtitles
from .translate import translate

if TYPE_CHECKING:
    from .lectures import Lectures


class Stopped(Exception):
    pass


def text_of(words: list[dict]) -> str:
    return " ".join(word["w"] for word in words)


def build_segments(words: list[dict], found: list[references.Match]) -> list[dict]:
    """Captions from timed words. Each quotation is its own caption, so its translation can be the reviewed one."""
    parts: list[tuple[list[dict], references.Match | None]] = []
    position = 0
    for match in found:
        parts += [(group, None) for group in split_captions(words[position:match.first])] if match.first > position else []
        parts.append((words[match.first:match.last + 1], match))
        position = match.last + 1
    parts += [(group, None) for group in split_captions(words[position:])] if position < len(words) else []

    segments = []
    for number, (group, match) in enumerate(parts):
        segment = {"id": number, "start": group[0]["s"], "end": group[-1]["e"], "speaker": group[0].get("speaker"),
                   "text": text_of(group), "heard": text_of(group), "words": group, "ref": None, "translations": {}, "reviewed": False}
        if match:
            segment["ref"] = {"kind": match.kind, "reference": match.reference, "key": match.key, "complete": match.complete,
                              "arabic": match.arabic, "state": "applied" if match.verified else "suggested"}
            if match.verified and match.kind == "quran":
                segment["text"] = match.arabic
        segments.append(segment)
    return segments


def translate_segment(lecture: dict, segment: dict, language: str, report: models.Report) -> dict:
    """The reviewed translation for a complete quotation, machine translation for everything else."""
    reference, quoted = segment["ref"], ""
    if reference and reference["state"] == "applied":
        reviewed = references.reviewed_translation(reference["kind"], reference["key"], language, report)
        if reviewed and reference["complete"]:
            return {"text": reviewed[0], "by": reviewed[1]}
        quoted = reviewed[0] if reviewed else ""
    index = lecture["segments"].index(segment)
    before = " ".join(other["text"] for other in lecture["segments"][max(0, index - 2):index])
    result = translate(segment["text"], lecture["source"], language, before=before, quoted=quoted,
                       deepl_key=settings.load().get("deepl_key", ""), report=report)
    if reference and reference["state"] == "applied" and reference["kind"] == "quran":
        why = "only part of the verse was quoted" if quoted else "there is no reviewed Quran translation in this language"
        result["check"] = f"Machine translation of a verse: {why}."
    return result


def listen(lecture: dict, audio: Path, report: models.Report) -> tuple[list[dict], str, str]:
    """Timed words, the spoken language, and who listened."""
    language = None if lecture["source"] == "auto" else lecture["source"]
    instead = ""
    if lecture.get("engine") == "speechmatics":
        try:
            words, spoken = speechmatics.transcribe(audio, settings.load().get("speechmatics_key", ""), language, lecture["terms"], lecture["speakers"], report)
            return words, spoken, "Speechmatics"
        except speechmatics.Unavailable as error:
            instead = f", because Speechmatics {error}"
    words, spoken, name = speech.transcribe(audio, language, lecture["terms"], report)
    if words and lecture["speakers"] and speakers.available():
        speakers.label_words(words, speakers.find_speakers(audio, report))
    return words, spoken, name + instead


def process(store: "Lectures", lecture: dict) -> None:
    folder = store.path(lecture["id"])

    def report(step: str, fraction: float) -> None:
        with store.lock:
            if lecture["id"] in store.stopping:
                raise Stopped
            lecture.update(step=step, progress=round(fraction, 3))

    def change(**fields) -> None:
        with store.lock:
            lecture.update(fields)
            store.save(lecture)

    if not lecture["file"]:
        report("downloading the video", 0.0)
        path, title, channel = media.fetch(lecture["url"], folder, lambda done: report("downloading the video", done))
        change(file=path.name, title=lecture["title"] or title, lecturer=lecture["lecturer"] or channel)
    if not lecture["segments"]:
        source, audio = folder / lecture["file"], folder / "audio.wav"
        report("preparing the audio", 0.0)
        change(play=media.playable(source, lambda done: report("preparing the video", done)).name)
        media.extract_audio(source, audio, lecture["from"], lecture["to"], lambda done: report("preparing the audio", done))
        words, language, heard_by = listen(lecture, audio, report)
        if not words:
            raise RuntimeError("No speech was found in this recording.")
        found = []
        if language == "ar":
            report("finding Quran and hadith", 0.0)
            for position, word in repair_formulas([word["w"] for word in words]).items():
                words[position]["w"] = word
            found = references.find_references([word["w"] for word in words], references.quran(), references.hadith(report))
        for word in words:  # times within the whole recording
            word["s"], word["e"] = round(word["s"] + (lecture["from"] or 0), 2), round(word["e"] + (lecture["from"] or 0), 2)
        change(segments=build_segments(words, found), source=language, heard_by=heard_by)
        audio.unlink()
    for language in list(lecture["languages"]):
        missing = [segment for segment in lecture["segments"] if segment["text"].strip() and language not in segment["translations"]]
        for number, segment in enumerate(missing):
            report(f"translating:{language}", number / len(missing))
            result = translate_segment(lecture, segment, language, report)
            with store.lock:
                segment["translations"].setdefault(language, result)  # keep what a person typed meanwhile
                store.save(lecture)
    for language in list(lecture["video_languages"]):
        make_video(folder, lecture, language, report)
        change(video_languages=[other for other in lecture["video_languages"] if other != language])


def make_video(folder: Path, lecture: dict, language: str, report: models.Report) -> None:
    lines = folder / f"subtitles-{language}.srt"
    lines.write_text(subtitles(lecture, language, "srt"), encoding="utf-8")
    part = folder / f"video-{language}.part.mp4"
    media.burn_subtitles(folder / lecture["file"], lines, part, lambda done: report(f"making the video:{language}", done))
    part.replace(folder / f"video-{language}.mp4")
