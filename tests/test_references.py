"""Quran detection, with the cases Bayān was tested on. Hadith tests use a tiny corpus in the same format."""

import pyarrow
import pyarrow.parquet as parquet
import pytest

from bayan import references
from bayan.arabic import looks_incomplete, normalize, repair_formulas


def found(text, hadith=None):
    return references.find_references(text.split(), references.quran(), hadith)


def quoted(text, match):
    return " ".join(text.split()[match.first:match.last + 1])


@pytest.mark.parametrize(("text", "expected"), [
    ("قال تعالى شهد الله أنه لا إله إلا هو والملائكة وأولو العلم ثم قال إنما يخشى الله من عباده العلماء", {"3:18", "35:28"}),
    ("ربنا فاغفر لنا ذنوبنا وكفر عنا سيئاتنا وتوفنا مع الأبرار ربنا آتنا في الدنيا حسنة وفي الآخرة حسنة وقنا عذاب النار", {"3:193", "2:201"}),
    ("قال تعالى قل هو الله أحد الله الصمد لم يلد ولم يولد ولم يكن له كفوا أحد", {"112:1", "112:2", "112:3", "112:4"}),
    ("لا تأخذه سنة ولا نوم", {"2:255"}),
    ("لا يكلف الله نفسا إلا وسعها", {"2:286"}),
    ("وجعل لكم من أزواجكم بنين وحفدة", {"16:72"}),
    ("وأسبغ عليكم نعمه ظاهرة وباطنة", {"31:20"}),
    ("إنا نبشرك بغلام اسمه يحيى", {"19:7"}),
    ("السلام عليكم ورحمة الله وبركاته", set()),
    ("وأشهد أن لا إله إلا الله وحده لا شريك له وأشهد أن محمدا عبده ورسوله", set()),
    ("ونفعني وإياكم بما فيه من الآيات والذكر الحكيم أقول قولي هذا", set()),
    ("فنادى في الظلمات أن لا إله إلا أنت سبحانك إني كنت من الظالمين", {"21:87"}),
    ("ذلك نتلوه عليك من الآيات والذكر الحكيم", {"3:58"}),
    ("ألستك في الله بنادم", set()),
    ("أوصيكم ونفسي بتقوى الله أيها الإخوة الكرام في هذا اليوم المبارك", set()),
])
def test_finds_the_verses_that_were_recited(text, expected):
    assert {match.reference for match in found(text)} == expected


def test_only_the_recited_words_are_taken():
    text = "يقول ربنا سبحانه إن مع العسر يسرا فاصبروا يا عباد الله"
    match, = found(text)
    assert match.reference in {"94:5", "94:6"}
    assert quoted(text, match) == "إن مع العسر يسرا"


def test_a_misheard_word_is_replaced_by_the_canonical_text():
    text = "الحمد لله فاطر السماوات والأرض، جاعِل الملائكة رُسُلًا أولي أجنحةٍ مثنَى وثُلاثَ ورُباع، يزيدُ في الخلقِ ما يَدعُون"
    match, = found(text)
    assert (match.reference, match.verified, match.complete) == ("35:1", True, False)
    assert "يدعون" not in quoted(text, match)  # not in the verse, so it stays ordinary speech

    text = "إن الله يأمر بالعدل والإحسان وإيتاء ذي القربة وينهى عن الفحشاء والمنكر والبغي"
    match, = found(text)
    assert (match.reference, match.verified) == ("16:90", True)
    assert "ذي القربي وينهي" in normalize(match.arabic)


def test_identical_verses_follow_their_neighbours():
    text = "فبأي آلاء ربكما تكذبان يطوفون بينها وبين حميم آن فبأي آلاء ربكما تكذبان"
    assert [match.reference for match in found(text)][1:] == ["55:44", "55:45"]


def test_a_verse_across_a_long_transcript_keeps_its_position():
    words = ["كلمة"] * 200
    words[150:150] = "إن الله يأمر بالعدل والإحسان وإيتاء ذي القربى".split()
    match, = found(" ".join(words))
    assert (match.reference, match.first, match.last) == ("16:90", 150, 157)


def test_reviewed_translation_has_no_footnote_marks():
    text, source = references.reviewed_translation("quran", "1:1", "en", lambda *_: None)
    assert text == "In the name of Allāh, the Entirely Merciful, the Especially Merciful."
    assert source.startswith("QuranEnc.com")


@pytest.fixture
def hadith(tmp_path):
    empty = [{"text": "نص قصير", "hadith_number": "0"}]
    rows = {source: empty for source in references.COLLECTIONS}
    rows["bukhari"] = [{"hadith_number": "1", "text": "حدثنا الحميدي قال سمعت رسول الله صلى الله عليه وسلم يقول إنما الأعمال بالنيات وإنما لكل امرئ ما نوى"}]
    rows["nasai"] = [{"hadith_number": "1279", "text": "أشهد أن لا إله إلا الله وأشهد أن محمدا عبده ورسوله"}]
    rows["hadeethenc"] = [{"hadeethenc_id": "7", "title": "إنما الأعمال بالنيات، وإنما لكل امرئ ما نوى", "attribution_text": "متفق عليه",
                           "text": "عن عمر رضي الله عنه قال: قال رسول الله صلى الله عليه وسلم: «إنما الأعمال بالنيات، وإنما لكل امرئ ما نوى»"}]
    for source, items in rows.items():
        parquet.write_table(pyarrow.Table.from_pylist(items), tmp_path / f"{source}-ar.parquet")
    return references.Hadith(tmp_path / "index.sqlite", tmp_path)


def test_hadith_cites_the_book_and_uses_the_reviewed_unit(hadith):
    text = "وقال النبي صلى الله عليه وسلم إنما الأعمال بالنيات وإنما لكل امرئ ما نوى فأخلصوا نياتكم"
    match, = found(text, hadith)
    assert (match.reference, match.key, match.verified, match.complete) == ("Sahih al-Bukhari 1", "hadeethenc:7:title", True, True)
    assert quoted(text, match) == "إنما الأعمال بالنيات وإنما لكل امرئ ما نوى"


def test_a_short_hadith_fragment_needs_a_person(hadith):
    match, = found("قال النبي صلى الله عليه وسلم إنما العمال بالنيات", hadith)
    assert not match.verified


def test_a_common_phrase_is_not_taken_for_a_hadith(hadith):
    assert found("ومن هنا نعلم إنما الأعمال بالنيات في كل شيء", hadith) == []
    assert found("خلق فسوى لا شريك له وأشهد أن لا إله إلا الله وأشهد أن محمدا عبده ورسوله خير من صلى وصام", hadith) == []


def test_a_misheard_last_word_still_belongs_to_the_verse():
    text = "ثم إني رأيت أحد عشر كوكبا والشمس والقمر رأيتهم لساجرين فكأن الأب شمس"
    match, = found(text)
    assert match.reference == "12:4"
    assert quoted(text, match).endswith("رأيتهم لساجرين")
    assert normalize(match.arabic).endswith("رايتهم لي ساجدين")


def test_misheard_formula_is_restored_and_ordinary_speech_is_not():
    words = "وضل اللهم عن الخلفاء الراشدين".split()
    assert repair_formulas(words) == {0: "وارض"}
    assert repair_formulas("اللهم آمنا في دورنا وأصلح أئمتنا وولاة أمورنا".split()) == {}
    assert repair_formulas("وأشهد أن لا إله إلا الله وحده لا شريك له".split()) == {}


def test_phrases_that_need_their_continuation():
    assert looks_incomplete("وقد جاء في")
    assert looks_incomplete("كما قال رسول")
    assert not looks_incomplete("بهما يستضيئون دروبهم")


@pytest.mark.parametrize(("quran", "usual"), [
    ("ٱلْقُرْبَىٰ", "القربى"), ("تَوَفَّىٰهُمُ", "توفاهم"), ("ٱلصَّلَوٰةَ", "الصلاة"), ("ٱلسَّمَـٰوَٰتِ", "السماوات"),
    ("ذَٰلِكَ", "ذلك"), ("هَـٰذَا", "هذا"), ("يَـٰٓأَيُّهَا", "يا أيها"), ("أُو۟لَـٰٓئِكَ", "أولئك"), ("ءَامَنُوا۟", "آمنوا"), ("إِلَىٰ", "إلى")])
def test_the_spelling_of_the_quran_equals_ordinary_spelling(quran, usual):
    assert normalize(quran) == normalize(usual)
