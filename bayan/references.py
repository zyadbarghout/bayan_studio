"""Find Quran verses and hadith in a transcript, and give their reviewed translations.

The matching rules and thresholds come from Bayān (github.com/zyadbarghout/Islamic_transcription).
A recording has no time limit, so the whole transcript is searched, not one caption at a time.
"""

import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import pyarrow.parquet as parquet
from rapidfuzz import fuzz
from rapidfuzz.process import cdist

from . import DATASETS, MODELS, models
from .arabic import FORMULAS, normalize

BISMILLAH = normalize("بسم الله الرحمن الرحيم").split()
COLLECTIONS = {
    "bukhari": "Sahih al-Bukhari", "muslim": "Sahih Muslim", "abudawud": "Sunan Abi Dawud",
    "tirmidhi": "Jami' al-Tirmidhi", "nasai": "Sunan an-Nasa'i", "ibnmajah": "Sunan Ibn Majah",
    "malik": "Muwatta Malik", "ahmad": "Musnad Ahmad", "darimi": "Sunan al-Darimi",
}
# Sources whose wording may be cited without a person confirming it.
TRUSTED = {"hadeethenc", "bukhari", "muslim"}
_ATTRIBUTION = (("متفق عليه", "Sahih al-Bukhari and Sahih Muslim"), ("البخاري", "Sahih al-Bukhari"), ("مسلم", "Sahih Muslim"),
                ("داود", "Sunan Abi Dawud"), ("الترمذي", "Jami' al-Tirmidhi"), ("النسائي", "Sunan an-Nasa'i"),
                ("ابن ماجه", "Sunan Ibn Majah"), ("مالك", "Muwatta Malik"), ("أحمد", "Musnad Ahmad"))
_NARRATION = [normalize(text).split() for text in (
    "قال رسول الله صلى الله عليه وسلم", "ان رسول الله صلى الله عليه وسلم", "سمعت رسول الله صلى الله عليه وسلم",
    "عن النبي صلى الله عليه وسلم", "قال النبي صلى الله عليه وسلم", "يقول النبي صلى الله عليه وسلم")]
# Phrases that introduce a hadith or occur in every sermon; they do not identify one.
_COMMON = [normalize(text) for text in (
    "قال رسول الله", "قال النبي", "قول رسول الله", "قول النبي", "صلى الله عليه وسلم", "عليه الصلاة والسلام",
    "أشهد أن لا إله إلا الله وحده لا شريك له", "أشهد أن لا إله إلا الله", "أشهد أن محمدا عبده ورسوله",
    "لا إله إلا الله وحده لا شريك له", "السلام عليكم ورحمة الله وبركاته", "سبحان الله والحمد لله", "الله أكبر")]

_FORMULAS = [f" {normalize(formula)} " for formula in FORMULAS]
_CUES = [normalize(phrase) for phrase in ("صلى الله عليه وسلم", "عليه الصلاة والسلام", "قال النبي", "قال رسول الله", "في الحديث")]


@dataclass(frozen=True)
class Match:
    kind: str  # "quran" or "hadith"
    reference: str  # "2:255" or "Sahih al-Bukhari 1"
    first: int  # position of the first and last spoken word
    last: int
    confidence: float
    verified: bool  # safe to apply without a person confirming it
    complete: bool  # the whole verse, or a whole unit with a reviewed translation
    arabic: str  # the canonical wording of what was quoted
    key: str  # looks up the reviewed translation


@dataclass(frozen=True)
class Verse:
    key: str
    tokens: list[str]  # comparison form
    spans: list[tuple[int, int]]  # where each token sits in `text`
    text: str


def _tokenize(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    tokens, spans = [], []
    for word in re.finditer(r"\S+", text):
        for token in normalize(word.group()).split():
            tokens.append(token)
            spans.append(word.span())
    return tokens, spans


def _align(spoken: list[str], canonical: list[str]) -> tuple[int, int, int, int] | None:
    """Best contiguous overlap, tolerant of misheard and dropped words: (spoken from, to, canonical from, to)."""
    similarity = cdist(spoken, canonical, scorer=fuzz.ratio)
    scores = [[0.0] * (len(canonical) + 1) for _ in range(len(spoken) + 1)]
    origin = [[(0, 0)] * (len(canonical) + 1) for _ in range(len(spoken) + 1)]
    best, cell = 0.0, (0, 0)
    for i, row in enumerate(similarity.tolist(), 1):
        for j, ratio in enumerate(row, 1):
            word = 2.0 if ratio == 100 else 1.25 if ratio >= 86 else 0.35 if ratio >= 74 else -1.1
            score, start = max((scores[i - 1][j - 1] + word, origin[i - 1][j - 1] if scores[i - 1][j - 1] else (i - 1, j - 1)),
                               (scores[i - 1][j] - 0.8, origin[i - 1][j]), (scores[i][j - 1] - 0.8, origin[i][j - 1]),
                               key=lambda option: option[0])
            if score > 0:
                scores[i][j], origin[i][j] = score, start
                if score > best:
                    best, cell = score, (i, j)
    if best < 2.5:
        return None
    (i, j), (first, start) = cell, origin[cell[0]][cell[1]]
    return first, i, start, j


def _stretch(tokens: list[str], first: int, last: int, verse: list[str], start: int, end: int) -> tuple[int, int, int, int]:
    """Take in a misheard word at the edge of a verse when it sounds like the few words still missing there."""
    def closest(options: list[list[str]], missing: list[str]) -> int:
        ratios = [fuzz.ratio("".join(option), "".join(missing)) for option in options]
        return ratios.index(max(ratios)) + 1 if ratios and max(ratios) >= 75 else 0

    if 0 < len(verse) - end <= 3 and (taken := closest([tokens[last:last + size] for size in range(1, 5)], verse[end:])):
        last, end = min(len(tokens), last + taken), len(verse)
    if 0 < start <= 3 and (taken := closest([tokens[max(0, first - size):first] for size in range(1, 5)], verse[:start])):
        first, start = max(0, first - taken), 0
    return first, last, start, end


def _similarity(spoken: list[str], canonical: list[str]) -> tuple[float, float]:
    shared = len(set(spoken) & set(canonical)) / max(1, min(len(set(spoken)), len(set(canonical))))
    return fuzz.ratio(" ".join(spoken), " ".join(canonical)) / 100, shared


class Quran:
    def __init__(self) -> None:
        self.verses: list[Verse] = []
        sql = (DATASETS / "quran" / "quran-uthmani.sql").read_text(encoding="utf-8")
        for surah, ayah, text in re.findall(r"\(\d+,\s*(\d+),\s*(\d+),\s*'([^']*)'\)", sql):
            tokens, spans = _tokenize(text)
            if ayah == "1" and surah != "1" and tokens[:4] == BISMILLAH:
                text = text[spans[4][0]:]
                tokens, spans = _tokenize(text)
            self.verses.append(Verse(f"{surah}:{ayah}", tokens, spans, text))
        if len(self.verses) != 6236:
            raise RuntimeError(f"The Quran text is damaged: {len(self.verses)} verses instead of 6236")
        self.position = {verse.key: index for index, verse in enumerate(self.verses)}
        self.joined = [f' {" ".join(verse.tokens)} ' for verse in self.verses]
        self.shingles: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for index, verse in enumerate(self.verses):
            for size in (4, 3):
                for start in range(len(verse.tokens) - size + 1):
                    self.shingles[tuple(verse.tokens[start:start + size])].append(index)

    def _match(self, index: int, first: int, last: int, start: int, end: int, confidence: float, verified: bool) -> Match:
        verse = self.verses[index]
        return Match("quran", verse.key, first, last, confidence, verified, end - start >= 0.9 * len(verse.tokens),
                     verse.text[verse.spans[start][0]:verse.spans[end - 1][1]], verse.key)

    def find(self, tokens: list[str], offset: int) -> list[Match]:
        votes: Counter[int] = Counter()
        for size, weight, common in ((4, 4.0, 100), (3, 2.0, 40)):
            for start in range(len(tokens) - size + 1):
                found = self.shingles.get(tuple(tokens[start:start + size]), ())
                if len(found) <= common:
                    for index in found:
                        votes[index] += weight
        # Refrains occur up to 31 times and would crowd out the verses between them: try each wording once.
        candidates: dict[str, tuple[int, float]] = {}
        for index, vote in votes.most_common():
            candidates.setdefault(self.joined[index], (index, vote))
            if len(candidates) == 12:
                break
        matches = []
        for index, vote in candidates.values():
            verse = self.verses[index].tokens
            aligned = _align(tokens, verse)
            if aligned is None:
                continue
            first, last, start, end = aligned
            spoken, canonical = tokens[first:last], verse[start:end]
            count = len(spoken)
            similarity, overlap = _similarity(spoken, canonical)
            exact = count >= 4 and (spoken == canonical or (count >= 6 and count == len(canonical) and similarity >= 0.975))
            fuzzy = count >= 5 and ((similarity >= 0.90 and overlap >= 0.78) or (vote >= 4 and similarity >= 0.86 and overlap >= 0.90))
            if not exact and not fuzzy:
                continue
            # The testimony of faith is not a quotation of 21:87, nor the closing blessing one of 3:58.
            if any(f' {" ".join(spoken)} ' in formula for formula in _FORMULAS):
                continue
            # A few words shared by several verses do not say which verse was quoted.
            if count < 6 and end - start < len(verse):
                phrase = f' {" ".join(canonical)} '
                if sum(phrase in joined for joined in self.joined) > 1:
                    continue
            confidence = 0.99 if exact else 0.74 * similarity + 0.24 * overlap
            first, last, start, end = _stretch(tokens, first, last, verse, start, end)
            matches.append(self._match(index, offset + first, offset + last - 1, start, end, confidence, confidence >= 0.96))
        return matches

    def neighbours(self, tokens: list[str], match: Match) -> list[Match]:
        """Verses recited straight before or after a found one, including those too short to find alone."""
        found = []
        for step in (1, -1):
            edge, index = (match.last + 1 if step == 1 else match.first), self.position[match.key]
            while 0 <= (index := index + step) < len(self.verses):
                verse = self.verses[index].tokens
                first = edge if step == 1 else edge - len(verse)
                if first < 0 or fuzz.ratio(" ".join(tokens[first:first + len(verse)]), " ".join(verse)) < 90:
                    break
                found.append(self._match(index, first, first + len(verse) - 1, 0, len(verse), 0.98, True))
                edge = first + len(verse) if step == 1 else first
        return found


def _matn(text: str) -> str:
    """The narrated words without the chain of narrators, or the whole text when that is unclear."""
    tokens, spans = _tokenize(text)
    ends = [index + len(marker) for marker in _NARRATION for index in range(len(tokens)) if tokens[index:index + len(marker)] == marker]
    start = min(ends, default=0)
    while start < len(tokens) and tokens[start] in {"قال", "يقول"}:
        start += 1
    return text[spans[start][0]:].strip(" ،؛:-") if len(tokens) - start >= 3 else text


class Hadith:
    def __init__(self, path: Path, folder: Path) -> None:
        self.path = path
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS hadith (id INTEGER PRIMARY KEY, source TEXT, number TEXT, arabic TEXT, title TEXT, attribution TEXT);
                CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(matn, content='');
            """)
            if db.execute("SELECT COUNT(*) FROM hadith").fetchone()[0]:
                return
            for source in (*COLLECTIONS, "hadeethenc"):
                for row in parquet.read_table(folder / f"{source}-ar.parquet").to_pylist():
                    text = (row["text"] or "").strip()
                    if len(normalize(text).split()) < 3:
                        continue
                    number = row.get("hadeethenc_id") or row.get("hadith_number") or ""
                    cursor = db.execute("INSERT INTO hadith (source, number, arabic, title, attribution) VALUES (?, ?, ?, ?, ?)",
                                        (source, str(number), text if source == "hadeethenc" else _matn(text), row.get("title"), row.get("attribution_text")))
                    db.execute("INSERT INTO words (rowid, matn) VALUES (?, ?)", (cursor.lastrowid, normalize(f'{row.get("title") or ""} {_matn(text)}')))

    def _db(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def find(self, tokens: list[str], offset: int) -> list[Match]:
        text = " ".join(tokens)
        for phrase in _COMMON:
            text = text.replace(phrase, " ")
        query = [token for token in dict.fromkeys(text.split()) if len(token) >= 3]
        if len(query) < 3:
            return []
        with self._db() as db:
            rows = db.execute(
                "SELECT hadith.* FROM words JOIN hadith ON hadith.id = words.rowid WHERE words MATCH ? ORDER BY bm25(words) LIMIT 16",
                (" OR ".join(f'"{token}"' for token in query),)).fetchall()
        found: list[tuple[Match, sqlite3.Row]] = []
        for row in rows:
            options = []
            for unit, source in (("title", row["title"]), ("text", row["arabic"])):
                if not source:
                    continue
                canonical, spans = _tokenize(source)
                aligned = _align(tokens, canonical)
                if aligned is None:
                    continue
                first, last, start, end = aligned
                spoken = tokens[first:last]
                distinctive = " ".join(spoken)
                for phrase in _COMMON:
                    distinctive = distinctive.replace(phrase, " ")
                count = len(distinctive.split())
                similarity, overlap = _similarity(spoken, canonical[start:end])
                complete = end - start >= 0.95 * len(canonical)
                # A few words from the middle of a narration are usually just a common phrase, unless "the Prophet said" comes before.
                announced = any(cue in " ".join(tokens[max(0, first - 8):first]) for cue in _CUES)
                if count < (3 if complete or announced else 6) or similarity < (0.84 if count <= 4 else 0.86) or overlap < 0.30:
                    continue
                confidence = min(0.995, 0.68 * similarity + 0.28 * overlap + 0.04)
                options.append(Match("hadith", self._citation(row), offset + first, offset + last - 1, confidence,
                                     row["source"] in TRUSTED and count >= 8 and confidence >= 0.96,
                                     complete, source[spans[start][0]:spans[end - 1][1]],
                                     f'{row["source"]}:{row["number"]}:{unit}'))
            if options:
                found.append((max(options, key=lambda match: (match.verified, match.complete, match.last - match.first, match.confidence)), row))
        if not found:
            return []
        # Several books carry the same narration: keep the one with a reviewed translation, cite the strongest book.
        best = max((match for match, _ in found), key=lambda match: (
            match.verified, match.complete and match.key.startswith("hadeethenc"), match.last - match.first, match.confidence))
        for source in COLLECTIONS:
            same = [match for match, row in found if row["source"] == source and match.confidence >= 0.96
                    and abs(match.first - best.first) <= 1 and abs(match.last - best.last) <= 1]
            if same:
                return [replace(best, reference=same[0].reference)]
        return [best]

    @staticmethod
    def _citation(row: sqlite3.Row) -> str:
        if row["source"] in COLLECTIONS:
            return f'{COLLECTIONS[row["source"]]} {row["number"]}'
        return next((name for arabic, name in _ATTRIBUTION if arabic in (row["attribution"] or "")), "Hadith (HadeethEnc)")


def _windows(count: int, size: int) -> list[tuple[int, int]]:
    return [(start, min(count, start + size)) for start in range(0, max(1, count - size // 2), size // 2)]


def find_references(words: list[str], quran: Quran, hadith: Hadith | None) -> list[Match]:
    """Every quotation in the transcript, in order, without overlaps."""
    # One token per spoken word, so positions map straight back to the timed words.
    tokens = [normalize(word).replace(" ", "") or "-" for word in words]
    found = [match for start, end in _windows(len(tokens), 60) for match in quran.find(tokens[start:end], start)]
    found += [other for match in found if match.verified for other in quran.neighbours(tokens, match)]
    if hadith:
        found += [match for start, end in _windows(len(tokens), 40) for match in hadith.find(tokens[start:end], start)]
    neighbours = Counter(quran.position[match.key] for match in found if match.kind == "quran" and match.verified)

    def rank(match: Match) -> tuple:
        beside = 0
        if match.kind == "quran":  # identical verses: prefer the one whose neighbours were also recited
            index = quran.position[match.key]
            beside = (index - 1 in neighbours) + (index + 1 in neighbours)
        return match.verified, match.kind == "quran", match.last - match.first, match.complete, beside, match.confidence

    kept: list[Match] = []
    for match in sorted(found, key=rank, reverse=True):
        if all(match.last < other.first or match.first > other.last for other in kept):
            kept.append(match)
    return sorted(kept, key=lambda match: match.first)


def _clean(text: str) -> str:
    """Drop QuranEnc footnote numbers and wrapping quotation marks; the wording is untouched."""
    return re.sub(r"\s+", " ", re.sub(r"\s*\[\d+\]", "", text)).strip().strip("\"“”«»")


@cache
def _quran_edition(path: Path) -> tuple[dict[str, str], str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return ({f'{row["chapter"]}:{row["verse"]}': _clean(row["text"]) for row in data["quran"]},
            f'{data["metadata"]["source_name"]} · {data["metadata"]["edition"]}')


@cache
def _hadith_edition(path: Path) -> dict[str, dict]:
    return {str(row["hadeethenc_id"]): {"title": row["title"], "text": row["text"]} for row in parquet.read_table(path).to_pylist()}


def reviewed_translation(kind: str, key: str, language: str, report: models.Report) -> tuple[str, str] | None:
    """The human translation of a verse or HadeethEnc narration and its source, or None."""
    if kind == "quran":
        path = models.quran_translation(language, report)
        if path is None:
            return None
        verses, source = _quran_edition(path)
        return verses[key], source
    source, number, unit = key.split(":")
    if source != "hadeethenc":
        return None
    text = (_hadith_edition(models.hadith_translation(language, report)).get(number) or {}).get(unit)
    return (_clean(text), "HadeethEnc.com") if text else None


@cache
def quran() -> Quran:
    return Quran()


def hadith(report: models.Report) -> Hadith:
    folder = models.hadith_arabic(report)[0].parent
    report("hadith index", 0.0)
    return Hadith(MODELS / "hadith" / "index.sqlite", folder)
