"""Text helpers for routing: tokenizer, stopwords, a light stemmer and a small synonym map.

Everything here is deterministic and dependency-free.
"""
from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Words that say nothing about which seed fits a task. Deliberately excludes words that are
# real topics for seeds (post, plan, check, review, time, call, work, write, ...).
STOPWORDS = frozenset("""
a an the and or but if then than so nor yet as at by for from in into of off on onto out over per to up upon via with within without
i me my mine myself we us our ours you your yours he him his she her hers it its they them their theirs one ones
this that these those here there where when whenever why how what which who whom whose whether while
is am are was were be been being do does did doing done have has had having will would shall should can could may might must
not no yes also too very just only even still already again ever never always often sometimes much many more most less least few some any all each every other another such own same
about above after against along among around before behind below beside between beyond during except inside near outside through throughout toward towards under until
get gets got getting give gives gave given go goes going gone went come comes came make makes made making take takes took taken put let lets keep seem seems
want wants wanted need needs needed like likes please help helps helping try tries trying use uses used using
find finds found finding look looks looking see sees show shows showed tell tells told say says said know knows knew think thinks thought ask asks asked
new old good great big small long short first last next previous current recent latest
thing things stuff something anything everything nothing someone anyone everyone somebody anybody everybody way ways lot lots bit kind sort
today tomorrow yesterday tonight week weeks day days month months year years ago now soon later
back away s t ve re ll d m don doesn didn isn aren wasn weren won wouldn couldn shouldn can cannot
""".split())


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens. Whole words only; apostrophes split a word."""
    return _TOKEN_RE.findall(text.lower())


def _undouble(w: str) -> str:
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
        return w[:-1]
    return w


def _has_vowel(w: str) -> bool:
    return any(c in "aeiouy" for c in w)


def stem(word: str) -> str:
    """Light stemmer: plural folding, -ing/-ed, trailing e. Applied to both seeds and queries,
    so it only has to be consistent, not linguistically perfect."""
    w = word
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("ing") and len(w) > 5 and _has_vowel(w[:-3]):
        w = _undouble(w[:-3])
    elif w.endswith("ed") and len(w) > 4 and _has_vowel(w[:-2]):
        w = _undouble(w[:-2])
    elif w.endswith(("xes", "zes", "ches", "shes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    return w


def content_terms(text: str) -> list[str]:
    """Stemmed, stopword-free, non-numeric terms of a text, in order, without repeats."""
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokenize(text):
        if tok in STOPWORDS or len(tok) < 2 or tok.isdigit():
            continue
        s = stem(tok)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


# Small built-in synonym map. Each line is a group of words that mean roughly the same thing
# for routing. A query word matches its group's other words at a reduced weight.
SYNONYM_GROUPS = [
    "job career position vacancy hiring employment gig recruiter",
    "resume cv",
    "salary pay compensation wage raise offer",
    "interview screening",
    "bug error exception crash defect glitch traceback failure",
    "fix repair debug troubleshoot",
    "test testing spec pytest coverage assertion",
    "refactor cleanup restructure tidy simplify rewrite",
    "review critique feedback inspect audit",
    "tweet post social twitter",
    "reply respond answer response",
    "email mail inbox",
    "newsletter digest roundup briefing",
    "meeting appointment sync standup",
    "schedule calendar availability agenda slot",
    "trip travel vacation holiday getaway journey itinerary destination",
    "flight airfare airline plane airport",
    "pack packing luggage suitcase",
    "buy purchase shopping order",
    "price cost cheap discount deal sale coupon",
    "money finance budget spending expense",
    "subscription membership recurring renewal",
    "health medical symptom illness sick wellness",
    "legal law lawyer contract agreement lease terms clause",
    "learn study teach course tutorial lesson revise revision",
    "write draft",
    "edit proofread polish copyedit",
    "summarize summary recap condense tldr minutes",
    "research paper literature academic study survey",
    "security vulnerability exploit breach secure threat attack risk",
    "secret credential password token apikey",
    "slow performance speed latency lag optimize bottleneck",
    "outage incident downtime offline pager",
    "data dataset csv spreadsheet table",
    "docs documentation readme manual guide docstring",
    "release changelog version",
    "sponsor donate donation funding fund",
    "git merge rebase conflict branch commit",
    "docker container dockerfile",
    "compare versus comparison alternative choose pick",
    "quiz flashcard memorize recall",
    "claim fact verify",
    "ci pipeline workflow",
]


def _build_synonyms() -> dict[str, tuple[str, ...]]:
    out: dict[str, set[str]] = {}
    for line in SYNONYM_GROUPS:
        group = {stem(w) for w in line.split()}
        for g in group:
            out.setdefault(g, set()).update(group - {g})
    return {k: tuple(sorted(v)) for k, v in out.items()}


SYNONYMS = _build_synonyms()
