"""Words Whisper should know before it starts: names and made-up terms it would otherwise misspell.

Sources: the old subtitle (even an out-of-sync one usually spells names right), the show and episode titles,
and a word list you can keep per show.
"""
import re
from collections import Counter

from . import subs

# capitalised words that are just sentence words, not names
COMMON = set("""
a about after again all also am an and any are as at be because been before being but by can could did do does
doing don't down for from get go going good got had has have he he's her here hey hi him his how i i'm i'll i've
if in is it it's just know let let's like look maybe me my no not now of oh ok okay on one or our out please right
said say see she she's so some that that's the their them then there they they're think this to too uh um up us
very wait want was we we're well were what what's when where which who why will with would yeah yes you you're your
mr mrs ms miss dr sir mom dad god monday tuesday wednesday thursday friday saturday sunday january february march
april may june july august september october november december english
""".split())
WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]+")


def from_subtitle(sub, limit=40):
    """Names from a subtitle: words that are always capitalised, and either appear mid-sentence at least once
    (so the capital isn't just the start of a sentence) or come up at least twice."""
    caps, mid, lower = Counter(), Counter(), set()
    for c in sub.cues:
        text = subs.BRACKETED.sub(" ", c.plain)
        text = "\n".join(subs.SPEAKER.sub("", ln) for ln in text.splitlines())
        for sentence in re.split(r"(?<=[.!?…])\s+|\n", text):
            sentence = re.sub(r"^\s*-\s*", "", sentence)
            for i, w in enumerate(WORD.findall(sentence)):
                w = w.strip("'’-")
                if len(w) < 3:
                    continue
                if not w[0].isupper():
                    lower.add(w.lower())
                    continue
                if w.isupper() and len(w) > 3:
                    continue  # SHOUTING, not a name
                caps[w] += 1
                if i > 0:
                    mid[w] += 1
    names = [w for w, n in caps.most_common()
             if w.lower() not in COMMON and w.lower() not in lower and (mid[w] >= 1 or n >= 2)]
    return names[:limit]


def parse_list(text):
    """A word list typed by a person: commas or new lines."""
    return [w.strip() for w in re.split(r"[,\n]", text or "") if w.strip()][:100]


def hotwords(*groups, max_chars=600):
    """One string for Whisper, most important first, without duplicates."""
    seen, out = set(), []
    for g in groups:
        for w in g or []:
            k = w.lower()
            if k and k not in seen:
                seen.add(k)
                out.append(w)
    s = ", ".join(out)
    return s[:max_chars].rsplit(",", 1)[0] if len(s) > max_chars else s


# Names that are also everyday words: only capitalised when you list them for the show yourself.
AMBIGUOUS = set("""
will mark bill grace hope faith joy rose may june april august art jack sue pat rob frank chase hunter summer
autumn dawn iris ivy holly ruby pearl sandy rusty dusty buck cliff dean earl gene guy herb jay lily max miles norm
ray rich rocky rod sky sterling victor stone brook brooks bud chip chuck colt drew gale glen hank heather jade
jasper lance lane miller nick page penny reed rusty sage scott storm violet wade ward wes win woody young cole
""".split())


def case_map(*groups, allow_ambiguous=()):
    """{lowercase: Spelling} for the words to capitalise in a generated subtitle."""
    allow = {w.lower() for w in allow_ambiguous}
    out = {}
    for g in groups:
        for w in g or []:
            w = w.strip()
            k = w.lower()
            if not w or not any(ch.isupper() for ch in w) or k in COMMON or len(k) < 2:
                continue
            if k in AMBIGUOUS and k not in allow:
                continue
            out.setdefault(k, w)
    return out


def fix_case(text, names):
    """Capitalise known names (and "i") in a line Whisper wrote, and the start of each sentence."""
    if names:
        multi = sorted((k for k in names if " " in k), key=len, reverse=True)
        for k in multi:
            text = re.sub(r"(?<![\w'’])" + re.escape(k) + r"(?![\w'’])", names[k], text, flags=re.I)

        def one(m):
            w = m.group(0)
            return names.get(w.lower(), w) if w.islower() or w[:1].islower() else w
        text = re.sub(r"[A-Za-z][A-Za-z'’\-]*", lambda m: _possessive(m, names, one), text)
    text = re.sub(r"(?<![\w'’])i(?=('m|'ll|'ve|'d|’m|’ll|’ve|’d)?(?![\w'’]))", "I", text)
    return text


def _possessive(m, names, one):
    w = m.group(0)
    base, tail = re.match(r"^(.*?)((?:['’]s)?)$", w).groups()
    if tail and base.lower() in names and base[:1].islower():
        return names[base.lower()] + tail
    return one(m)
