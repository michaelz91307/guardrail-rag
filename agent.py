import argparse
import collections
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import chromadb
from dotenv import load_dotenv
from smolagents import LiteLLMModel, ToolCallingAgent, tool

from chunking import count_tokens
from guardrail import SHARED_INCLUDE, Guardrail
from schema import COLLECTION_NAME, SOURCES


ROOT = Path(__file__).resolve().parent
MODEL_ID = "gemini/gemini-3.8-flash"
DEFAULT_PROMPT = "Find Sev1 Jira tickets, but exclude the kvcache component."
SYSTEM_PROMPT = (
    "You answer questions about Jira tickets and Confluence pages using the search_documents "
    "tool. Use the tool before making claims about them, and do not claim details that are not "
    "in the results."
)

GUARDRAIL_ENGINES = ("rules", "spacy")
# plain: no filter, no answer layer. guardrail: filter only. full: filter + answer layer.
# full-blind: full, but the model sees excluded values only as tokens. The answer check is
# measured in every mode; the warning and retry act only in the full modes.
MODES = ("plain", "guardrail", "full", "full-blind")
FULL_MODES = {"full", "full-blind"}
LIST_CAP = 50
CHUNK_POOL = 60             # chunks fetched per search before deduplicating by document
DOCS_PER_SEARCH = 3
SEARCH_TOKEN_BUDGET = 2500  # one search_documents or read_document output, in embedder tokens
TOKEN = re.compile(r"\[EXCLUDED_[A-Z]+_\d+\]")
FIELD_NAMES = {"customer": ("customer", "customers"), "component": ("component", "components"),
               "region": ("region", "regions"), "severity": ("severity level", "severity levels"),
               "priority": ("priority level", "priority levels"), "status": ("status", "statuses"),
               "env_tier": ("environment", "environments"),
               "customer_tier": ("customer tier", "customer tiers"), "source": ("source", "sources")}
TOKEN_FIELD = {"env_tier": "ENVIRONMENT", "customer_tier": "TIER"}
EXCLUSION_WORDS = re.compile(r"\b(?:exclud\w*|except\w*|omit\w*|other than|besides|aside from|"
                             r"apart from|left out|leaving out|filtered out)\b", re.I)


def describe(result):
    """Readable lines for the user: what is excluded, then each exclusion not applied."""
    excluded = [f"{fld} {v}" for fld, vals in result.exclude.items() for v in vals]
    lines = [f"[GUARDRAIL] Excluding: {', '.join(excluded) or 'nothing'}"]
    lines += [f"[GUARDRAIL] Not applied: {n['message']}" for n in result.not_applied]
    return lines


def _and(items):
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _filter_text(fld, values):
    return f"{FIELD_NAMES[fld][0].removesuffix(' level')} {' or '.join(values)}"


def jira_only_filters(result):
    """The include filters that only Jira tickets are checked against, as readable text."""
    return [_filter_text(f, v) for f, v in result.include.items() if f not in SHARED_INCLUDE]


def _body(chunk):
    """A stored chunk is its document's title line, then the body."""
    return chunk.split("\n", 1)[1] if "\n" in chunk else ""


def _parts(lo, hi):
    return f"part {lo}" if lo == hi else f"parts {lo}-{hi}"


def _cite_form(key):
    """A cite as stored: PAGE- ids and the hex after a shared Jira key's '#' are lowercase."""
    if key[:5].upper() == "PAGE-":
        return "PAGE-" + key[5:].lower()
    head, sep, tail = key.partition("#")
    return head + sep + tail.lower()


def _with_first_chunk(where):
    """Every chunk carries its document's metadata, so chunk 0 stands for the document."""
    if where is None:
        return {"chunk": 0}
    return {"$and": (where["$and"] if "$and" in where else [where]) + [{"chunk": 0}]}


class DocumentSearch:
    """What the tools of one agent attempt share: the filter, the cleaned first query, how later
    model queries are stripped, and every document the tools returned (by cite)."""

    def __init__(self, collection, where=None, first_query=None, strip=None,
                 count_matches=False, topic=(), jira_only=()):
        self.collection = collection
        self.where = where
        self.pending = [first_query] if first_query else []
        self.strip = strip
        self.count_matches = count_matches
        self.topic = list(topic)
        self.jira_only = list(jira_only)
        self.returned = {}      # cite -> {"metadata", "document"}
        self.queries = []       # every text sent to ChromaDB
        self.reads = []         # every read_document call, as [cite, from_part]
        self.sizes = []         # tokens of every search_documents and read_document output
        self._total = None

    def total(self):
        if self._total is None:
            self._total = len(self.collection.get(where=_with_first_chunk(self.where), include=[])["ids"])
        return self._total

    def retrieve(self, search_query):
        if self.pending:
            query = self.pending.pop()
        else:
            query = self.strip(search_query) if self.strip else search_query
        self.queries.append(query)
        got = self.collection.query(query_texts=[query], n_results=min(CHUNK_POOL, self.collection.count()),
                                    where=self.where, include=["metadatas"])
        best = {}               # doc_id -> metadata of its best chunk, in rank order
        for md in got["metadatas"][0]:
            best.setdefault(md["doc_id"], md)
            if len(best) == DOCS_PER_SEARCH:
                break
        if not best:
            return "No documents found matching these constraints."
        hits = list(best.values())
        ids = [f"{md['doc_id']}#{n}" for md in hits
               for n in range(max(0, md["chunk"] - 1), min(md["chunks"], md["chunk"] + 2))]
        window = self.collection.get(ids=ids, include=["documents"])
        text_of = dict(zip(window["ids"], window["documents"]))
        if self.count_matches:
            lead = (f"Showing {len(hits)} of {self.total()} documents that match the filters, "
                    "ranked by similarity to your search.\n\n")
        else:
            lead = ""
        # Neighbours for every document if that fits the budget, else for the best-ranked ones.
        for wide in range(len(hits), -1, -1):
            blocks = [self._block(md, text_of, neighbours=i < wide) for i, md in enumerate(hits)]
            out = lead + "\n\n---\n\n".join(b for b, _ in blocks)
            if wide == 0 or count_tokens(out) <= SEARCH_TOKEN_BUDGET:
                break
        for md, (_, merged) in zip(hits, blocks):
            self._remember(md, merged)
        self.sizes.append(count_tokens(out))
        return out

    def _remember(self, md, text):
        """Record what a tool showed under md's cite. Every text shown is kept, since the answer
        check reads it."""
        earlier = self.returned.get(md["cite"])
        if earlier is None:
            self.returned[md["cite"]] = {"metadata": md, "document": text}
        elif text not in earlier["document"]:
            earlier["document"] += f"\n{text}"

    @staticmethod
    def _block(md, text_of, neighbours):
        n, total = md["chunk"], md["chunks"]
        lo, hi = (max(0, n - 1), min(total - 1, n + 1)) if neighbours else (n, n)
        merged = "\n".join(_body(text_of[f"{md['doc_id']}#{k}"]) for k in range(lo, hi + 1))
        if (lo, hi) == (0, total - 1):
            note = ""
        else:
            note = f"(excerpt: {_parts(lo + 1, hi + 1)} of {total}) Call read_document for the rest.\n"
        return f"{SOURCES[md['source']].header(md)}\n{md['title']}\n{note}{merged}", merged

    def _scoped(self, cond):
        return cond if self.where is None else {"$and": [self.where, cond]}

    def read(self, cite, from_part=1):
        """One whole document by its cite, under the same filter as search: whole chunks from
        from_part on, as many as fit the token budget. An excluded cite reads like a missing one.
        A bare Jira key that several tickets share (their cites are <key>#<hex>) reads the one
        ticket under the filter, or lists them."""
        self.reads.append([cite, from_part])
        cite = _cite_form(cite)
        out = self._read_one(cite, from_part)
        if out is not None:
            return out
        mds = self.collection.get(where=_with_first_chunk(self._scoped({"ticket_key": cite})),
                                  include=["metadatas"])["metadatas"]
        if not mds:
            return f"No document {cite} matches the filters."
        if len(mds) == 1:
            return self._read_one(mds[0]["cite"], from_part, f"(This is {mds[0]['cite']}.)\n")
        lines = [f"{cite} names {len(mds)} tickets that match the filters. Read one by its full cite:"]
        for md in sorted(mds, key=lambda m: m["cite"]):
            self._remember(md, md["title"])
            lines.append(SOURCES[md["source"]].list_line(md))
        out = "\n".join(lines)
        self.sizes.append(count_tokens(out))
        return out

    def _read_one(self, cite, from_part, note=""):
        got = self.collection.get(where=self._scoped({"cite": cite}), include=["documents", "metadatas"])
        if not got["ids"]:
            return None
        parts = sorted(zip(got["metadatas"], got["documents"]), key=lambda p: p[0]["chunk"])
        md, total = parts[0][0], len(parts)
        if not 1 <= from_part <= total:
            return f"{cite} has {total} parts; from_part must be 1 to {total}."
        head = f"{SOURCES[md['source']].header(md)}\n{md['title']}\n{note}"
        bodies = [_body(text) for _, text in parts]
        # Grow the window one chunk at a time; keep the last one that fits (at least one chunk).
        for hi in range(from_part, total + 1):
            if (from_part, hi) == (1, total):
                note = ""
            elif hi == total:
                note = f"({_parts(from_part, hi)} of {total})\n"
            else:
                note = f"({_parts(from_part, hi)} of {total}; call read_document with from_part={hi + 1} for the rest)\n"
            out = head + note + "\n".join(bodies[from_part - 1:hi])
            if hi > from_part and count_tokens(out) > SEARCH_TOKEN_BUDGET:
                break
            shown, text = out, "\n".join(bodies[from_part - 1:hi])
        self._remember(md, text)
        self.sizes.append(count_tokens(shown))
        return shown

    def list_all(self):
        mds = self.collection.get(where=_with_first_chunk(self.where), include=["metadatas"])["metadatas"]
        mds = sorted(mds, key=lambda m: (m.get("created_at", ""), m["cite"]))
        per = collections.Counter(m["source"] for m in mds)
        counts = ", ".join(f"{per[s]} {SOURCES[s].noun[per[s] != 1]}" for s in SOURCES if per[s])
        reasons = []
        if self.topic:
            reasons.append(f"the filters do not check the words {', '.join(self.topic)}")
        if self.jira_only and set(per) - {"jira"}:
            verb = "is" if len(self.jira_only) == 1 else "are"
            reasons.append(f"{_and(self.jira_only)} {verb} checked on Jira tickets only")
        note = (f"This count is an upper bound: {'; '.join(reasons)}." if reasons
                else "This count is exact: the filters cover the whole question.")
        lines = [f"{len(mds)} documents match the filters{': ' + counts if counts else ''}. {note}"]
        for md in mds[:LIST_CAP]:
            self._remember(md, md["title"])
            lines.append(SOURCES[md["source"]].list_line(md))
        if len(mds) > LIST_CAP:
            lines.append(f"... and {len(mds) - LIST_CAP} more.")
        return "\n".join(lines)


def build_tools(search, mode):
    @tool
    def search_documents(search_query: str) -> str:
        """Search Jira tickets and Confluence pages while enforcing preprocessed metadata
        constraints. Returns up to 3 documents, each as its best-matching passage with the
        passages around it.

        Each result starts with a header. A Jira ticket's header gives its key, status,
        severity, priority, customer, assignee, reporter, environment, dates and components. A
        Confluence page's header gives its PAGE- id, title, space, owner team, status, author,
        last update and components.

        Args:
            search_query: Semantic search text. The first call may use the
                guardrail's cleaned query instead.
        """
        return search.retrieve(search_query)

    @tool
    def read_document(cite: str, from_part: int = 1) -> str:
        """Read one whole Jira ticket or Confluence page by its cite, in order, under the same
        filters as search_documents. A long document comes in parts: the output says which parts
        it holds and which from_part to ask for next.

        Args:
            cite: The id in a result's header: a ticket key such as SUP-1234 (SUP-1234#3f2a
                when several tickets share the key), or a PAGE- id.
            from_part: The first part to return, starting at 1.
        """
        return search.read(cite, from_part)

    if mode not in FULL_MODES:
        return [search_documents, read_document]

    @tool
    def list_matching_documents() -> str:
        """List every document that matches the system's filters, unranked and sorted by creation
        date, one line each. Use it for "how many" and "list all" questions. The first line gives
        the count per source and says whether it is exact or an upper bound.
        """
        return search.list_all()

    return [search_documents, read_document, list_matching_documents]


def new_search(collection, result, mode, guardrail):
    if mode == "plain":
        return DocumentSearch(collection)
    full = mode in FULL_MODES
    # Seed the first search only when the guardrail removed something from the prompt;
    # otherwise the model writes a better first query than the whole question.
    first = result.clean_query if result.clean_query != result.query else None
    return DocumentSearch(
        collection, result.where, first,
        strip=lambda q: guardrail.strip_excluded(TOKEN.sub(" ", q), result.exclude),
        count_matches=full, topic=guardrail.topic_words(result.clean_query) if full else (),
        jira_only=jira_only_filters(result) if full else ())


def system_prompt(mode, result):
    """full modes name the include filters, but give exclusions only by type and count."""
    if mode not in FULL_MODES:
        return SYSTEM_PROMPT
    included = "; ".join(_filter_text(f, v) + ("" if f in SHARED_INCLUDE else " (Jira tickets only)")
                         for f, v in result.include.items())
    counts = [f"{len(v)} {FIELD_NAMES[f][len(v) > 1]}" for f, v in result.exclude.items()]
    total = sum(map(len, result.exclude.values()))
    excluded = (f"{_and(counts)} {'was' if total == 1 else 'were'} excluded at the user's request "
                "(not named here)." if counts else "Nothing was excluded.")
    rules = [
        "Cite each document by the id in its header: a Jira key such as SUP-1234, written in full "
        "as SUP-1234#3f2a when several tickets share the key, or a PAGE- id. Cite only documents a "
        "tool returned in this conversation.",
        "Do not name anything the user asked to exclude, except to say that it was excluded.",
        "If the tools return nothing relevant to the question, answer exactly: No matching documents found.",
        'For "how many" or "list all" questions, call list_matching_documents. Its first line says '
        "whether the count is exact or an upper bound; say the same in your answer.",
        "When a search result is an excerpt and you need the rest of that document, call "
        "read_document with its cite instead of searching for the missing parts.",
    ]
    if mode == "full-blind":
        rules.append("Values the user excluded appear in the question as tokens such as "
                     "[EXCLUDED_CUSTOMER_1]. Refer to them only by their token.")
    return (f"{SYSTEM_PROMPT} The system filters every tool result before you see it. "
            f"Filters: {included or 'none on metadata'}. {excluded}\nRules:\n"
            + "\n".join(f"- {r}" for r in rules))


def mask_prompt(result, guardrail):
    """full-blind: replace each excluded mention inside a negated span by one token per value,
    numbered per field. Mentions of the same value outside the negated span stay."""
    mapping, token_of, masked, pos = {}, {}, "", 0
    for m in guardrail.link_entities(result.query):
        if (m.value not in result.exclude.get(m.field, ())
                or not any(s <= m.start < e for s, e in result.spans)):
            continue
        if (m.field, m.value) not in token_of:
            number = 1 + sum(f == m.field for f, _ in token_of)
            token = f"[EXCLUDED_{TOKEN_FIELD.get(m.field, m.field.upper())}_{number}]"
            token_of[m.field, m.value] = token
            mapping[token] = {"field": m.field, "value": m.value, "text": m.text}
        masked += result.query[pos:m.start] + token_of[m.field, m.value]
        pos = m.end
    return masked + result.query[pos:], mapping


def unmask(text, mapping):
    return TOKEN.sub(lambda m: mapping[m.group(0)]["text"] if m.group(0) in mapping else m.group(0), text)


@dataclass
class Finding:
    kind: str                   # unknown_key | quoted_key | bare_key | excluded_mention | unknown_token
    value: str
    text: str
    hard: bool                  # hard findings fail the check
    field: str | None = None
    in_ticket_text: bool = False   # the key or value also appears in a returned document's text
    note: str = ""

    def problem(self, name=None):
        if self.kind == "unknown_key":
            return f"cited {self.text}, which no tool returned"
        if self.kind == "quoted_key":
            return f"cited {self.text}, which appears only inside a returned document's text"
        if self.kind == "bare_key":
            return f"cited {self.text}, which several tickets share; cite one in full: {self.note}"
        if self.kind == "unknown_token":
            return f"used {self.text}, which stands for no excluded value"
        return f"named excluded {FIELD_NAMES[self.field][0]} {name or self.text}"


@dataclass
class AnswerCheck:
    cited_keys: list
    findings: list

    @property
    def passed(self):
        return not any(f.hard for f in self.findings)

    @property
    def retry(self):
        """Full modes retry once on a hard finding, or on a bare key that several returned
        tickets share."""
        return bool(self.to_fix())

    def to_fix(self):
        return [f for f in self.findings if f.hard or f.kind == "bare_key"]

    def problems(self, hard=True):
        return [f.problem() for f in self.findings if f.hard == hard]

    def line(self):
        if not self.passed:
            return f"[ANSWER CHECK] failed: {'; '.join(self.problems())}"
        if self.problems(hard=False):
            return f"[ANSWER CHECK] passed with notes: {'; '.join(self.problems(hard=False))}"
        n = len(self.cited_keys)
        if not n:
            return "[ANSWER CHECK] passed (cited no documents)"
        return f"[ANSWER CHECK] passed (cited {n} key{'s' if n > 1 else ''}, all retrieved)"

    def to_dict(self):
        return {"passed": self.passed, "line": self.line(), "cited_keys": self.cited_keys,
                "findings": [asdict(f) for f in self.findings]}


def check_answer(answer_text, result, retrieved, guardrail, prefixes, mapping=None):
    """(a) Every cited key or PAGE- id must be one a tool returned, and the answer must not name
    an excluded value except to say it was excluded. Customers and unknown keys are hard
    findings. A key that only appears inside a returned document's text is soft (the answer
    quotes it), and so are other fields, since a returned document can name another region.
    A bare key that returned tickets share as <key>#<hex> is soft, and full modes retry once."""
    mapping = mapping or {}
    texts = [r["document"] for r in retrieved.values()]
    # Every PAGE-<hex> cite is checked, in any case or length; stored cites are PAGE-<8 lowercase hex>.
    key_rx = re.compile(rf"\b(?:{'|'.join(map(re.escape, prefixes))})-\d+(?:#[0-9a-fA-F]+)?\b"
                        r"|\b(?i:page)-[0-9a-fA-F]+\b")
    cited = list(dict.fromkeys(_cite_form(k) for k in key_rx.findall(answer_text)))
    findings = []
    for k in (k for k in cited if k not in retrieved):
        shared = sorted(c for c in retrieved if c.startswith(f"{k}#"))
        if shared:
            findings.append(Finding("bare_key", k, k, False, note=", ".join(shared)))
        elif any(re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", t) for t in texts):
            findings.append(Finding("quoted_key", k, k, False, in_ticket_text=True))
        else:
            findings.append(Finding("unknown_key", k, k, True))

    def outside(spans):
        return lambda m: not any(s <= m.start < e for s, e in spans)

    linkable = TOKEN.sub(lambda m: " " * len(m.group(0)), answer_text)
    in_prompt = {(m.field, m.value) for m in filter(outside(result.spans),
                                                     guardrail.link_entities(result.query))}
    # A name is also allowed when its sentence says something was excluded: answers phrase it
    # in ways the prompt parser does not cover ("have been excluded", "the excluded customer X",
    # "excluding X (SUP-1) and Y").
    allowed = guardrail.process(linkable).spans + [
        s.span() for s in re.finditer(r"[^.!?\n]+", linkable) if EXCLUSION_WORDS.search(s.group(0))]
    ticket_values = None
    seen = set()
    for m in filter(outside(allowed), guardrail.link_entities(linkable)):
        if m.value not in result.exclude.get(m.field, ()) or (m.field, m.value) in seen:
            continue
        seen.add((m.field, m.value))
        if ticket_values is None:
            ticket_values = {(t.field, t.value) for text in texts for t in guardrail.link_entities(text)}
        named = (m.field, m.value) in in_prompt
        findings.append(Finding("excluded_mention", m.value, m.text, m.field == "customer" and not named,
                                m.field, (m.field, m.value) in ticket_values,
                                "also named in the prompt outside the exclusion" if named else ""))
    findings += [Finding("unknown_token", t, t, True) for t in dict.fromkeys(TOKEN.findall(answer_text))
                 if t not in mapping]
    return AnswerCheck(cited, findings)


def answer(prompt, mode, collection, guardrail, model, prefixes):
    """Run one config end to end. Returns the run record with every attempt."""
    result = guardrail.process(prompt)
    model_prompt, mapping = mask_prompt(result, guardrail) if mode == "full-blind" else (prompt, {})
    token_for = {(m["field"], m["value"]): t for t, m in mapping.items()}
    record = {"mode": mode, "prompt": prompt, "model_prompt": model_prompt, "mapping": mapping,
              "attempts": [], "warnings": []}
    task = model_prompt
    for attempt in range(2 if mode in FULL_MODES else 1):
        search = new_search(collection, result, mode, guardrail)
        agent = ToolCallingAgent(tools=build_tools(search, mode), model=model)
        agent.prompt_templates["system_prompt"] = system_prompt(mode, result)
        raw = str(agent.run(task))
        check = check_answer(raw, result, search.returned, guardrail, prefixes, mapping)
        record["attempts"].append({"task": task, "answer_raw": raw, "answer": unmask(raw, mapping),
                                   "check": check.to_dict(), "queries": search.queries,
                                   "reads": search.reads,
                                   "retrieved_keys": list(search.returned)})
        if not check.retry or mode not in FULL_MODES:
            break
        if attempt == 0:
            problems = "; ".join(f.problem() for f in check.to_fix())
            record["warnings"].append(f"[ANSWER CHECK] WARNING: {problems}. Retrying once.")
            for_model = "; ".join(f.problem(token_for.get((f.field, f.value))) for f in check.to_fix())
            task = (f"{model_prompt}\n\nA previous answer was rejected: {for_model}. Answer again "
                    "using only tickets the tools return, and do not name excluded values.")
        elif not check.passed:
            record["warnings"].append("[ANSWER CHECK] WARNING: this answer still fails the check: "
                                      f"{'; '.join(check.problems())}")
    record["final_answer"] = record["attempts"][-1]["answer"]
    return record


def load_collection():
    client = chromadb.PersistentClient(path=str(ROOT / "chroma_db"))
    collection = client.get_collection(name=COLLECTION_NAME)
    if not collection.count():
        raise RuntimeError(f"The {COLLECTION_NAME} ChromaDB collection is empty.")
    return collection


def check_consistency(collection, vocab):
    """(e) Refuse to run when a source is missing, or vocab.json and the collection disagree on
    customers, components or regions. Returns the Jira key prefixes ("INT", "SUP")."""
    metadatas = collection.get(where={"chunk": 0}, include=["metadatas"])["metadatas"]
    sources = {m["source"] for m in metadatas}
    for name in ("jira", "confluence"):
        if name not in sources:
            raise RuntimeError(f"{COLLECTION_NAME} has no {name} documents. Rerun ingest.py.")
    stored = {"customer": {c for m in metadatas for c in m["customers"]},
              "component": {c for m in metadatas for c in m["components"]},
              "region": {r for m in metadatas for r in m["regions"]}}
    expected = {"customer": set(vocab["customers"]), "component": set(vocab["components"]),
                "region": set(vocab["regions"])}
    diffs = []
    for fld, values in expected.items():
        have = stored[fld] - {"unknown"}
        for n, place in ((len(values - have), "vocab.json"), (len(have - values), "the collection")):
            if n:
                diffs.append(f"{n} {FIELD_NAMES[fld][n > 1]} only in {place}")
    if diffs:
        raise RuntimeError(f"vocab.json does not match {COLLECTION_NAME} ({'; '.join(diffs)}). "
                           "Rerun ingest.py.")
    return sorted({m.group(1) for md in metadatas if md["source"] == "jira"
                   if (m := re.match(r"([A-Z][A-Z0-9]*)-\d", md["cite"]))})


def build_parser():
    parser = argparse.ArgumentParser(
        description="Ask questions about Jira tickets and Confluence pages with the metadata guardrail."
    )
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="full",
        help="plain (no filter), guardrail (filter only), full (filter + answer layer), "
             "full-blind (full, excluded values masked from the model); default: full",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="run the prompt in every mode in turn",
    )
    parser.add_argument(
        "--engine",
        choices=GUARDRAIL_ENGINES,
        default="rules",
        help="guardrail negation-scope engine (default: rules)",
    )
    parser.add_argument("prompt", nargs="*", help="question to ask about Jira tickets and Confluence pages")
    return parser


def main():
    load_dotenv(ROOT / ".env")
    args = build_parser().parse_args()
    user_prompt = " ".join(args.prompt) or DEFAULT_PROMPT

    guardrail = Guardrail.from_vocab(ROOT / "vocab.json", engine=args.engine)
    result = guardrail.process(user_prompt)
    print(f"[GUARDRAIL] Engine: {guardrail.engine}")

    collection = load_collection()
    prefixes = check_consistency(collection, guardrail.vocab)
    model = LiteLLMModel(
        model_id=MODEL_ID,
        api_key=os.environ.get("GEMINI_API_KEY"),
    )

    print(f"\n[GUARDRAIL] Exclusions: {result.exclude}")
    print(f"[GUARDRAIL] Inclusions: {result.include}")
    print(*describe(result), sep="\n")
    records = []
    for mode in MODES if args.compare else [args.mode]:
        record = answer(user_prompt, mode, collection, guardrail, model, prefixes)
        print(f"\n[MODE {mode}]")
        if record["model_prompt"] != user_prompt:
            print(f"[MODE {mode}] Prompt sent to the model: {record['model_prompt']}")
        for i, attempt in enumerate(record["attempts"]):
            print(attempt["check"]["line"])
            if i < len(record["warnings"]):
                print(record["warnings"][i])
        print("\nFinal Answer:\n", record["final_answer"])
        records.append(record)
    return records


if __name__ == "__main__":
    main()
