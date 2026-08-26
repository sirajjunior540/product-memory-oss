"""What a search hit sends back to the model, and why it is not the whole note.

Retrieval here is fast — ~11ms warm against 1,602 items — so latency was never
the cost. The cost is the payload: a single `search_product_memory` call returned
every matching note in full, measured at ~23,600 characters (~5,900 tokens) for
eight hits, with individual notes running to 780 tokens. A session that searches
fifteen times spends most of a context window on text it mostly does not read.

So a hit returns the PASSAGE THAT MATCHED plus enough frontmatter to decide
whether to open the note, and `store_path` to open it with. The full body is one
`read_memory` away when the snippet turns out to be the thing.

This is the same trade a search engine result page makes, for the same reason:
the ranked list exists to choose from, not to read.
"""

from __future__ import annotations

import re

# Long enough to carry a claim and its qualifier — the sentence that says "X,
# except when Y" is the one worth having, and clipping at 200 loses the except.
# Short enough that eight of them cost roughly what one full note used to.
SNIPPET_CHARS = 400

# Terms that carry no signal about WHY something matched. BM25 will happily
# report that a query and a document share "the" and "to"; surfacing that in the
# result is noise the reader pays for and can be actively misleading — a hit
# whose only matched terms are stopwords looks like a real match and is not.
_STOPWORDS = frozenset(
    """a an and are as at be by for from has have how in into is it its of on or
    s so that the their there they this to was were what when where which who
    why will with would you your do does did not no can could should
    i me my we us our ours been being am was had having""".split()
)


def informative_terms(terms: list[str]) -> list[str]:
    """The matched terms worth reporting — stopwords and single characters out.

    Returns `[]` rather than a list of noise when nothing informative matched;
    an empty list is honest about a weak lexical match, where
    `["by", "to", "the", "s"]` implies a relevance that is not there.
    """
    return [t for t in terms if len(t) > 1 and t.lower() not in _STOPWORDS]


def _score_passage(passage: str, terms: list[str]) -> int:
    low = passage.lower()
    return sum(low.count(t.lower()) for t in terms)


def snippet(content: str, terms: list[str], limit: int = SNIPPET_CHARS) -> str:
    """The part of the note the query actually hit.

    Picks the best-matching paragraph rather than the head of the file, because
    these notes lead with context and bury the answer: a `code_symbol` card opens
    with WHAT and the reader usually wants the GOTCHA. Falls back to the opening
    when nothing matches lexically, which is the semantic-recall case — the note
    was found by meaning, so there is no matched term to centre on.

    Never splits mid-word, and marks truncation so the reader can tell a clipped
    snippet from a short note and knows to open the file.
    """
    content = content.strip()
    if len(content) <= limit:
        return content

    terms = informative_terms(terms)
    if terms:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
        best = max(paragraphs, key=lambda p: _score_passage(p, terms), default="")
        if _score_passage(best, terms) > 0:
            content = best
            if len(content) <= limit:
                return content

    clipped = content[:limit].rsplit(" ", 1)[0]
    return f"{clipped} …"


def digest_hit(hit, *, full: bool = False) -> dict:
    """One search hit, shaped for a ranked list rather than for reading.

    `full=True` restores the previous behaviour — the whole note — for callers
    that genuinely need every body, such as an export or an eval harness.
    """
    data = hit.model_dump(mode="json")
    item = data["item"]

    if not full:
        item["snippet"] = snippet(item.get("content") or "", hit.matched_terms)
        item["content_chars"] = len(item.get("content") or "")
        # The body is what costs; `store_path` is how to get it back.
        item.pop("content", None)

    data["matched_terms"] = informative_terms(hit.matched_terms)
    return data
