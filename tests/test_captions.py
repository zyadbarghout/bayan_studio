from bayan.captions import LONGEST, cues, split_captions, subtitles, transcript
from bayan.pipeline import build_segments
from bayan.references import Match


def words(text, start=0.0, step=0.5):
    return [{"w": word, "s": start + index * step, "e": start + index * step + step * 0.8, "p": 0.9} for index, word in enumerate(text.split())]


def segment(text, **fields):
    return {"id": 0, "start": 10.0, "end": 20.0, "text": text, "heard": text, "words": [], "speaker": None, "ref": None, "translations": {}, "reviewed": False, **fields}


def test_captions_keep_every_word_in_order_and_stay_short():
    spoken = words("كلمة " * 200)
    groups = split_captions(spoken)
    assert [word for group in groups for word in group] == spoken
    assert all(group[-1]["e"] - group[0]["s"] <= LONGEST for group in groups)


def test_a_long_sentence_is_cut_at_its_pause_not_after_a_preposition():
    first, second = words("ذكر الشيخ هذه المسألة وشرحها للناس في", step=1.0), words("كتابه المشهور الذي قرأه الطلاب جميعا في المسجد وفهموه", start=7.0, step=1.0)
    second[5:] = [{**word, "s": word["s"] + 3, "e": word["e"] + 1.2 * 3} for word in second[5:]]
    groups = split_captions(first + second)
    assert len(groups) > 1
    assert groups[0][-1]["w"] != "في"


def test_without_pauses_or_punctuation_captions_start_where_a_clause_starts():
    spoken = words("لا يتم صلاح العبد في الدارين إلا باليقين والعافية فاليقين يدفع عنه عقوبات الآخرة في يوم القيامة", step=1.4)
    assert [group[0]["w"] for group in split_captions(spoken)] == ["لا", "فاليقين"]


def test_a_quotation_becomes_its_own_caption():
    spoken = words("قال ربنا إن مع العسر يسرا فاصبروا")
    match = Match("quran", "94:6", 2, 5, 0.99, True, True, "إِنَّ مَعَ ٱلْعُسْرِ يُسْرًا", "94:6")
    before, verse, after = build_segments(spoken, [match])
    assert (before["text"], after["text"]) == ("قال ربنا", "فاصبروا")
    assert verse["text"] == match.arabic and verse["heard"] == "إن مع العسر يسرا"
    assert (verse["start"], verse["end"]) == (spoken[2]["s"], spoken[5]["e"])


def test_a_possible_quotation_keeps_the_words_that_were_heard():
    spoken = words("إن مع العسر يسرا")
    match = Match("quran", "94:6", 0, 3, 0.9, False, True, "إِنَّ مَعَ ٱلْعُسْرِ يُسْرًا", "94:6")
    only, = build_segments(spoken, [match])
    assert only["text"] == "إن مع العسر يسرا" and only["ref"]["state"] == "suggested"


def test_subtitles_have_two_lines_at_most_and_fill_the_time():
    long = segment("نص", translations={"en": {"text": "word " * 60}})
    parts = cues(long, "en", "ar")
    assert all(len(line) <= 42 for _, _, text in parts for line in text.split("\n"))
    assert all(text.count("\n") <= 1 for _, _, text in parts)
    assert parts[0][0] == 10.0 and abs(parts[-1][1] - 20.0) < 1e-6


def test_exports_cite_verses_and_escape_markup():
    verse = segment("نص الآية", ref={"kind": "quran", "reference": "94:6", "state": "applied"}, translations={"en": {"text": "With hardship <comes> ease."}})
    lecture = {"title": "<b>Test</b>", "source": "ar", "segments": [verse, segment("", id=1)]}
    assert subtitles(lecture, "en", "srt") == "1\n00:00:10,000 --> 00:00:20,000\nWith hardship <comes> ease. (Quran 94:6)\n\n"
    assert "&lt;comes&gt;" in subtitles(lecture, "en", "vtt") and subtitles(lecture, "en", "vtt").startswith("WEBVTT\n")
    assert "﴿نص الآية﴾" in subtitles(lecture, "ar", "srt")
    page = transcript(lecture, ["ar", "en"], {"ar"})
    assert "<b>" not in page and "Quran 94:6" in page and 'dir="rtl"' in page
