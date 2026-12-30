"""Languages the free translator supports, and the reviewed Quran edition used for each.

`quran` is a QuranEnc.com translation key. Where it is None, QuranEnc has no edition,
so verses are machine translated and marked as such in the editor.
"""

from typing import NamedTuple


class Language(NamedTuple):
    name: str
    quran: str | None
    deepl: str | None
    rtl: bool = False


LANGUAGES = {
    "en": Language("English", "english_saheeh", "EN-US"),
    "de": Language("German", "german_bubenheim", "DE"),
    "fr": Language("French", "french_rashid", "FR"),
    "es": Language("Spanish", "spanish_garcia", "ES"),
    "pt": Language("Portuguese", "portuguese_nasr", "PT-PT"),
    "it": Language("Italian", None, "IT"),
    "nl": Language("Dutch", "dutch_center", "NL"),
    "tr": Language("Turkish", "turkish_rwwad", "TR"),
    "ru": Language("Russian", None, "RU"),
    "ur": Language("Urdu", "urdu_junagarhi", None, rtl=True),
    "fa": Language("Persian", "persian_ih", None, rtl=True),
    "hi": Language("Hindi", "hindi_omari", None),
    "bn": Language("Bengali", "bengali_rwwad", None),
    "gu": Language("Gujarati", "gujarati_omari", None),
    "ta": Language("Tamil", "tamil_omar", None),
    "te": Language("Telugu", "telugu_muhammad", None),
    "id": Language("Indonesian", "indonesian_affairs", "ID"),
    "ms": Language("Malay", None, None),
    "tl": Language("Filipino", "tagalog_rwwad", None),
    "vi": Language("Vietnamese", "vietnamese_rwwad", "VI"),
    "th": Language("Thai", "thai_rwwad", "TH"),
    "zh": Language("Chinese", "chinese_makin", "ZH-HANS"),
    "ja": Language("Japanese", "japanese_saeedsato", "JA"),
}
