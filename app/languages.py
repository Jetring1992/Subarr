"""Languages Subarr knows: canonical ISO 639-2 code -> (name, aliases, Whisper code, unused).

Aliases cover what Sonarr/Radarr, ffprobe, subtitle file names and Whisper may report.
"""
from . import settings

LANGS = {
    "eng": ("English", ["en", "english", "en-us", "en-gb"], "en",
            r"eng(lish)?([ ._-]?dub(bed)?)?|dubbed|en\+ja|ja\+en"),
    "jpn": ("Japanese", ["ja", "japanese", "jp"], "ja", r"jpn|japanese|jap|raw"),
    "spa": ("Spanish", ["es", "spanish", "español", "espanol", "spanish (latino)", "es-419", "es-mx", "es-es", "esp"], "es",
            r"spa(nish)?|esp(a[nñ]ol)?|latino|lat|castellano|cast"),
    "por": ("Portuguese", ["pt", "portuguese", "pt-br", "pt-pt", "portuguese (brazil)", "português", "portugues"], "pt",
            r"por(tuguese)?|pt[ ._-]?br|dublado|portugu[eê]s"),
    "fre": ("French", ["fr", "fra", "french", "français", "francais", "fr-ca", "fr-fr"], "fr",
            r"fre(nch)?|fra|vff?|vfq|vf2|truefrench|fran[cç]ais"),
    "ger": ("German", ["de", "deu", "german", "deutsch"], "de", r"ger(man)?|deu(tsch)?"),
    "ita": ("Italian", ["it", "italian", "italiano"], "it", r"ita(lian(o)?)?"),
    "kor": ("Korean", ["ko", "korean"], "ko", r"kor(ean)?"),
    "chi": ("Chinese", ["zh", "zho", "chinese", "mandarin", "cantonese", "zh-cn", "zh-tw", "cmn", "yue"], "zh",
            r"chi(nese)?|chs|cht|mandarin|cantonese"),
    "rus": ("Russian", ["ru", "russian"], "ru", r"rus(sian)?"),
    "hin": ("Hindi", ["hi", "hindi"], "hi", r"hin(di)?"),
    "ara": ("Arabic", ["ar", "arabic"], "ar", r"ara(bic)?"),
    "pol": ("Polish", ["pl", "polish", "polski"], "pl", r"pol(ish|ski)?|pl"),
    "dut": ("Dutch", ["nl", "nld", "dutch", "nederlands", "flemish"], "nl", r"dut(ch)?|nl|nld"),
    "tur": ("Turkish", ["tr", "turkish", "türkçe"], "tr", r"tur(kish)?"),
    "swe": ("Swedish", ["sv", "swedish", "svenska"], "sv", r"swe(dish)?|sv"),
    "nor": ("Norwegian", ["no", "nb", "nn", "nob", "nno", "norwegian", "norsk"], "no", r"nor(wegian)?|norsk"),
    "dan": ("Danish", ["da", "danish", "dansk"], "da", r"dan(ish)?|dansk"),
    "fin": ("Finnish", ["fi", "finnish", "suomi"], "fi", r"fin(nish)?"),
    "tha": ("Thai", ["th", "thai"], "th", r"tha(i)?"),
    "vie": ("Vietnamese", ["vi", "vietnamese"], "vi", r"vie(tnamese)?"),
    "ind": ("Indonesian", ["id", "indonesian"], "id", r"ind(onesian)?"),
    "heb": ("Hebrew", ["he", "iw", "hebrew"], "he", r"heb(rew)?"),
    "ukr": ("Ukrainian", ["uk", "ukrainian"], "uk", r"ukr(ainian)?"),
    "cze": ("Czech", ["cs", "ces", "czech"], "cs", r"cze(ch)?|cz"),
    "hun": ("Hungarian", ["hu", "hungarian", "magyar"], "hu", r"hun(garian)?"),
    "gre": ("Greek", ["el", "ell", "greek"], "el", r"gre(ek)?"),
    "rum": ("Romanian", ["ro", "ron", "romanian"], "ro", r"rum|ron|romanian"),
    "tam": ("Tamil", ["ta", "tamil"], "ta", r"tam(il)?"),
    "tel": ("Telugu", ["te", "telugu"], "te", r"tel(ugu)?"),
    "fil": ("Filipino", ["tl", "tgl", "tagalog", "filipino"], "tl", r"fil(ipino)?|tagalog"),
}

_ALIAS = {}
for _code, (_name, _aliases, _w, _rx) in LANGS.items():
    for a in [_code, _name.lower(), _w] + _aliases:
        _ALIAS.setdefault(a.lower(), _code)
# extra spellings seen in subtitle file names
for a, c in (("enus", "eng"), ("engb", "eng"), ("pob", "por"), ("ptbr", "por"), ("esla", "spa"), ("zht", "chi"),
             ("zhs", "chi"), ("chs", "chi"), ("cht", "chi"), ("fra", "fre"), ("deu", "ger"), ("nld", "dut")):
    _ALIAS.setdefault(a, c)
UNKNOWN = {"", "und", "unknown", "undetermined", "zxx", "mis", "?", "mul"}


def canonical(code):
    """Any reported code/name -> canonical 3-letter code, '' for unknown, or the raw value if unrecognised."""
    c = (code or "").strip().lower()
    if c in UNKNOWN:
        return ""
    return _ALIAS.get(c, c)


def known(code):
    return canonical(code) in LANGS


def name(code):
    return LANGS.get(code, (code.upper(),))[0] if code else "Unknown"


def short(code):
    return code.upper()[:3] if code else "UND"


def choices():
    return sorted(((c, v[0]) for c, v in LANGS.items()), key=lambda x: (x[0] != "eng", x[1]))


def primary():
    v = settings.get("subtitle_language") or "eng"
    return v if v in LANGS else "eng"


def whisper_code(code):
    """canonical code -> the code Whisper uses ('eng' -> 'en')."""
    return LANGS.get(code, (None, None, None))[2]


def file_code(code):
    """The language token written into subtitle file names (Plex/Jellyfin/Bazarr use 2-letter codes)."""
    return whisper_code(code) or code
