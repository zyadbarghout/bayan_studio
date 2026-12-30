"""Turn timed words into captions that are whole phrases, and captions into subtitles."""

import html
import textwrap

from .arabic import looks_incomplete, opens_clause

LONGEST = 20.0  # seconds; longer passages are cut at their best pause. Shorter ones lose the sense when translated.
LINE = 42  # characters, the usual subtitle limit


def _sentence_end(word: str) -> bool:
    return word.rstrip("\"'»”)").endswith((".", "؟", "?", "!", "۔", "。", "؛"))


def _incomplete(words: list[dict]) -> bool:
    return looks_incomplete(" ".join(word["w"] for word in words[-4:]))


def _cut_score(words: list[dict], index: int) -> float:
    """How good a caption break before words[index] is."""
    before, after = words[index - 1], words[index]
    score = min(1.5, after["s"] - before["e"]) * 2
    score += 2.5 if _sentence_end(before["w"]) else 1.0 if before["w"].endswith(("،", ",", ":")) else 0.0
    score += 1.0 if opens_clause(after["w"]) else 0.0
    if _incomplete(words[:index]):
        score -= 3.0
    centre = (words[0]["s"] + words[-1]["e"]) / 2
    return score - abs(before["e"] - centre) / (words[-1]["e"] - words[0]["s"]) * 2


def _split(words: list[dict]) -> list[list[dict]]:
    if len(words) < 4 or words[-1]["e"] - words[0]["s"] <= LONGEST:
        return [words]
    best = max(range(2, len(words) - 1), key=lambda index: _cut_score(words, index))
    return _split(words[:best]) + _split(words[best:])


def split_captions(words: list[dict]) -> list[list[dict]]:
    """Groups of words that make sense on their own: sentences, or phrases of a long sentence."""
    groups: list[list[dict]] = []
    for word in words:
        previous = groups[-1] if groups else None
        pause = word["s"] - previous[-1]["e"] if previous else 0
        if previous is None or pause >= 4 or (pause >= 1.5 and not _incomplete(previous)) or word.get("speaker") != previous[-1].get("speaker") or (
                _sentence_end(previous[-1]["w"]) and previous[-1]["e"] - previous[0]["s"] >= 1.5):
            groups.append([word])
        else:
            previous.append(word)
    return [part for group in groups for part in _split(group)]


def cues(segment: dict, language: str, source: str) -> list[tuple[float, float, str]]:
    """A caption as subtitles of at most two lines, sharing its time by length."""
    reference = segment.get("ref") if (segment.get("ref") or {}).get("state") == "applied" else None
    if language == source:
        text = segment["text"].strip()
        if text and reference and reference["kind"] == "quran":
            text = f"﴿{text}﴾"
    else:
        text = (segment["translations"].get(language) or {}).get("text", "").strip()
        if text and reference:
            text += f' ({"Quran " if reference["kind"] == "quran" else ""}{reference["reference"]})'
    lines = textwrap.wrap(text, 18 if language in ("zh", "ja") else LINE)
    pairs = ["\n".join(lines[index:index + 2]) for index in range(0, len(lines), 2)]
    total, start, result = sum(map(len, pairs)), segment["start"], []
    for pair in pairs:
        end = start + (segment["end"] - segment["start"]) * len(pair) / total
        result.append((start, end, pair))
        start = end
    return result


def _stamp(seconds: float, separator: str) -> str:
    milliseconds = max(0, round(seconds * 1000))
    return f"{milliseconds // 3600000:02}:{milliseconds // 60000 % 60:02}:{milliseconds // 1000 % 60:02}{separator}{milliseconds % 1000:03}"


def subtitles(lecture: dict, language: str, kind: str) -> str:
    lines = ["WEBVTT", ""] if kind == "vtt" else []
    separator = "." if kind == "vtt" else ","
    number = 0
    for segment in lecture["segments"]:
        for start, end, text in cues(segment, language, lecture["source"]):
            number += 1
            lines += [str(number), f"{_stamp(start, separator)} --> {_stamp(end, separator)}",
                      html.escape(text, quote=False) if kind == "vtt" else text, ""]
    return "\n".join(lines) + "\n"


def transcript(lecture: dict, languages: list[str], rtl: set[str]) -> str:
    """A printable page with the chosen languages under each other; Word opens it too."""
    def paragraph(text: str, language: str) -> str:
        return f'<p lang="{language}" dir="{"rtl" if language in rtl else "ltr"}">{html.escape(text)}</p>' if text else ""

    blocks, speaker = [], None
    for segment in lecture["segments"]:
        if segment.get("speaker") and segment["speaker"] != speaker:
            speaker = segment["speaker"]
            blocks.append(f"<h2>{html.escape(speaker)}</h2>")
        reference = segment.get("ref") or {}
        body = "".join(paragraph(segment["text"] if language == lecture["source"] else (segment["translations"].get(language) or {}).get("text", ""), language)
                       for language in languages)
        note = f'<small>{"Quran " if reference["kind"] == "quran" else ""}{html.escape(reference["reference"])}</small>' if reference.get("state") == "applied" else ""
        blocks.append(f'<section><time>{_stamp(segment["start"], ".")[:8]}</time>{body}{note}</section>')
    title = html.escape(lecture["title"])
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>body{{max-width:50rem;margin:2rem auto;padding:0 1rem;'
            "font:17px/1.6 system-ui,sans-serif}[dir=rtl]{font-size:1.3em;line-height:1.9}section{border-bottom:1px solid #ddd;padding:.5rem 0}"
            f'time,small{{color:#666;font-size:.8em}}p{{margin:.2rem 0}}</style></head><body><h1>{title}</h1>{"".join(blocks)}</body></html>')
