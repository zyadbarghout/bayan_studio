"""Arabic text rules: comparison form, khutbah formula repair, and where a sentence may be cut.

Adapted from Bayān (github.com/zyadbarghout/Islamic_transcription).
"""

import re
from difflib import SequenceMatcher

_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_NON_WORD = re.compile(r"[^\w\s\u0600-\u06ff]|[\u060c\u061b\u061f\u066a-\u066d\u06d4]")
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ؤ": "و", "ئ": "ي", "ة": "ه", "ء": None, "ـ": None})
# The Quran's own spelling, turned into today's: القربىٰ القربى, توفىٰهم توفاهم, الصلوٰة الصلاة.
_UTHMANI_ALIF = ((re.compile("ى\u0670(?=[\u0621-\u064a])"), "ا"), (re.compile("ى\u0670"), "ى"), (re.compile("و\u0670(?=[ةا])"), "ا"))
_UTHMANI_PARTS = (("هاذ", "هذ"), ("ذالك", "ذلك"), ("لاكن", "لكن"), ("اولايك", "اوليك"), ("هاولا", "هولا"), ("الرحمان", "الرحمن"))
_UTHMANI_WORDS = {"الاه": "اله", "ابراهم": "ابراهيم", "العلماوا": "العلما", "ياايها": "يا ايها"}


def normalize(text: str) -> str:
    """The form used to compare Arabic: no vowels, one spelling per letter, no punctuation."""
    for pattern, letter in _UTHMANI_ALIF:
        text = pattern.sub(letter, text)
    text = _MARKS.sub("", text.replace("\u0670", "ا")).translate(_LETTERS)
    for written, usual in _UTHMANI_PARTS:
        text = text.replace(written, usual)
    return " ".join(_UTHMANI_WORDS.get(token, token) for token in _NON_WORD.sub(" ", text).split())


# Friday sermons repeat a small set of fixed formulas. One misheard word can invert the
# meaning ("be pleased with the caliphs" was once heard as a prayer against them), so a
# near-exact match is restored: same word count, each changed word must sound similar.
FORMULAS: tuple[str, ...] = (
    "الحمد لله نحمده ونستعينه ونستغفره",
    "ونعوذ بالله من شرور أنفسنا ومن سيئات أعمالنا",
    "من يهده الله فلا مضل له ومن يضلل فلا هادي له",
    "وأشهد أن لا إله إلا الله وحده لا شريك له",
    "وأشهد أن محمدا عبده ورسوله",
    "فإن خير الحديث كتاب الله وخير الهدي هدي محمد",
    "وشر الأمور محدثاتها وكل محدثة بدعة وكل بدعة ضلالة",
    "أقول قولي هذا وأستغفر الله لي ولكم",
    "بارك الله لي ولكم في القرآن العظيم",
    "ونفعني وإياكم بما فيه من الآيات والذكر الحكيم",
    "اللهم صل وسلم وبارك على عبدك ورسولك نبينا محمد",
    "وارض اللهم عن الخلفاء الراشدين",
    "أبي بكر وعمر وعثمان وعلي",
    "اللهم أعز الإسلام والمسلمين",
    "وأذل الشرك والمشركين",
    "واحم حوزة الدين وانصر عبادك المؤمنين",
    "اللهم آمنا في أوطاننا وأصلح أئمتنا وولاة أمورنا",
    "اللهم وفق ولاة أمور المسلمين",
    "واجعلهم رحمة لعبادك المؤمنين",
    "يا ذا الجلال والإكرام",
)

# Acoustically close but not spelled alike, observed on real sermons.
_KNOWN_MISHEARINGS = {"وارض": {"وضل", "وارد", "وعرض"}}
_FORMULA_KEYS = [(formula.split(), [normalize(word) for word in formula.split()]) for formula in FORMULAS]


def repair_formulas(words: list[str]) -> dict[int, str]:
    """Corrections for misheard words inside standard formulas, by word position."""
    keys = [normalize(word) for word in words]
    fixes: dict[int, str] = {}
    for canonical, canonical_keys in _FORMULA_KEYS:
        length = len(canonical)
        allowed = 1 if length <= 4 else 2 if length <= 7 else 3
        for start in range(len(words) - length + 1):
            differing = [i for i in range(length) if keys[start + i] != canonical_keys[i]]
            if not differing or len(differing) > allowed or length - len(differing) < 3:
                continue
            if all(keys[start + i] in _KNOWN_MISHEARINGS.get(canonical_keys[i], ())
                   or SequenceMatcher(None, keys[start + i], canonical_keys[i]).ratio() >= 0.65 for i in differing):
                for i in differing:
                    fixes[start + i] = canonical[i]
                    keys[start + i] = canonical_keys[i]
    return fixes


# Words that need what follows them: never end a caption here.
_DEPENDENT_WORDS = {
    "ان",
    "الى",
    "ثم",
    "حتى",
    "عن",
    "على",
    "عند",
    "في",
    "قال",
    "قالت",
    "اشهد",
    "واشهد",
    "فاشهد",
    "كان",
    "كانت",
    "كما",
    "كي",
    "لان",
    "لكن",
    "ما",
    "فان",
    "وان",
    "متى",
    "من",
    "كل",
    "وكل",
    "فكل",
    "اذا",
    "اذ",
    "لو",
    "لما",
    "قبل",
    "بعد",
    "بين",
    "دون",
    "غير",
    "مثل",
    "جاعل",
    "ذو",
    "ذي",
    "ذات",
    "اولي",
    "ولا",
    "يا",
    "الامام",
    "الحافظ",
    "الشيخ",
    "النبي",
    "الصحابي",
    "العلامه",
    "اخرج",
    "اخبرنا",
    "حدثنا",
    "اتقوا",
    "الذي",
    "التي",
    "الذين",
    "اللاتي",
    "اللائي",
    "لم",
    "لن",
    "قد",
    "سوف",
    "ليس",
    "تجاه",
    "نحو",
    "بل",
    "او",
    "ام",
    "اما",
    "انما",
    "حيث",
    "هو",
    "هي",
    "هم",
    "هما",
    "له",
    "لها",
    "لهم",
    "وله",
    "ايها",
    "ايتها",
}
# Arabic clauses usually open with one of these, or with "and" or "so" joined to the word.
_OPENING_WORDS = {"ثم", "بل", "اما", "الا", "ان", "انما", "لكن", "اذا", "قال", "يقول", "ايها", "يا"}
_DEPENDENT_PHRASES = (
    "اخرج الامام",
    "اخرج الحافظ",
    "اخرج الشيخ",
    "اخبرنا الامام",
    "حدثنا الامام",
    "رحمه الله",
    "رضي الله",
    "قال الامام",
    "قال النبي",
    "قال رسول",
    "من حديث",
    "عن ابي",
    "عن ابن",
)


def opens_clause(word: str) -> bool:
    word = normalize(word)
    return word in _OPENING_WORDS or (len(word) > 2 and word[0] in "وف")


def looks_incomplete(text: str) -> bool:
    """Whether cutting after this text would separate a word from what it governs."""
    words = normalize(text).split()
    if not words:
        return True
    last = words[-1]
    return (len(last) == 1 or last in _DEPENDENT_WORDS or (last[0] == "و" and last[1:] in _DEPENDENT_WORDS)
            or " ".join(words[-4:]).endswith(_DEPENDENT_PHRASES))
