"""Split long documents into chunks the embedder sees whole.

The default ChromaDB embedder (all-MiniLM-L6-v2) keeps the first 256 tokens of a text. A chunk
is the title line plus up to MAX_TOKENS - title tokens of body, packed sentence by sentence (a
sentence too long for a chunk is split by words); paragraph breaks are kept inside a chunk.

Token counts use a private copy of the embedder's tokenizer with padding and truncation off.
The shared tokenizer pads every text to 256 tokens, which made each word its own chunk in the
first prototype; the check at import fails loudly if counting ever pads again.
"""
import re

from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

MAX_TOKENS = 240  # the embedder keeps 256 tokens, [CLS] and [SEP] included

_tok = ONNXMiniLM_L6_V2().tokenizer
_tok.no_truncation()
_tok.no_padding()


def count_tokens(text: str) -> int:
    """Word-piece tokens without [CLS]/[SEP]. Whitespace is not a token, so counts add up across
    whitespace joins."""
    return len(_tok.encode(text, add_special_tokens=False).ids)


if count_tokens("hello") > 3 or count_tokens(" ".join(["word"] * 300)) < 300:
    raise RuntimeError("chunking: the tokenizer pads or truncates; token counts would be wrong")

_PARAGRAPH = re.compile(r"\n\s*\n|\n(?=#|\* |- |\d+\. )")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _words(text: str, budget: int) -> list[tuple[str, int, str]]:
    out = []
    for w in text.split():
        out += [(p, count_tokens(p), " ") for p in _halves(w, budget)]
    return out


def _halves(w: str, budget: int) -> list[str]:
    """A "word" longer than the budget (a URL, a blob), halved until every part fits."""
    if len(w) == 1 or count_tokens(w) <= budget:
        return [w]
    return _halves(w[:len(w) // 2], budget) + _halves(w[len(w) // 2:], budget)


def _pieces(text: str, budget: int) -> list[tuple[str, int, str]]:
    """Sentences (a too-long one as its words), each with its token count and the separator that
    goes before it: a newline at a paragraph start, else a space."""
    out = []
    for para in (p.strip() for p in _PARAGRAPH.split(text)):
        first = len(out)
        for sent in (s for s in _SENTENCE.split(para) if s):
            n = count_tokens(sent)
            out.extend([(sent, n, " ")] if n <= budget else _words(sent, budget))
        if len(out) > first:
            out[first] = (*out[first][:2], "\n")
    return out


def _pack(pieces: list[tuple[str, int, str]], budget: int) -> list[str]:
    out, cur, used = [], "", 0
    for text, n, sep in pieces:
        if cur and used + n > budget:
            out.append(cur)
            cur, used = "", 0
        cur = f"{cur}{sep}{text}" if cur else text
        used += n
    if cur:
        out.append(cur)
    return out


def chunk_text(title: str, text: str, max_tokens: int = MAX_TOKENS) -> list[str]:
    """Chunks of at most max_tokens tokens, each starting with the title line. A title longer
    than half the budget is cut to that half so the body always has room."""
    title = (_pack(_words(title, max_tokens // 2), max_tokens // 2) or [""])[0]
    budget = max_tokens - count_tokens(title)
    return [f"{title}\n{c}" for c in _pack(_pieces(text, budget), budget)] or [title]


def doc_chunks(doc) -> list[tuple[str, str, dict]]:
    """(id, text, metadata) per chunk of a schema.Doc: ids are "<doc_id>#<n>", and every chunk
    carries the document's metadata plus its position (chunk, chunks)."""
    texts = chunk_text(doc.title, doc.body)
    return [(f"{doc.doc_id}#{n}", text, dict(doc.metadata, chunk=n, chunks=len(texts)))
            for n, text in enumerate(texts)]
