import argparse
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import chromadb
from dotenv import load_dotenv
from smolagents import LiteLLMModel, ToolCallingAgent, tool

from guardrail import Guardrail


ROOT = Path(__file__).resolve().parent
COLLECTION_NAME = "jira_tickets_v2"
MODEL_ID = "gemini/gemini-3.8-flash"
DEFAULT_PROMPT = "Find Sev1 Jira tickets, but exclude the kvcache component."
SYSTEM_PROMPT = (
    "You answer questions about Jira tickets using the retrieve_jira_tickets tool. "
    "Use the tool before making claims about tickets, and do not claim details that "
    "are not in the results."
)

GUARDRAIL_ENGINES = ("rules", "spacy")
# plain: no filter, no answer layer. guardrail: filter only. full: filter + answer layer.
# full-blind: full, but the model sees excluded values only as tokens. The answer check is
# measured in every mode; the warning and retry act only in the full modes.
MODES = ("plain", "guardrail", "full", "full-blind")
FULL_MODES = {"full", "full-blind"}
LIST_CAP = 50
TOKEN = re.compile(r"\[EXCLUDED_[A-Z]+_\d+\]")
FIELD_NAMES = {"customer": ("customer", "customers"), "component": ("component", "components"),
               "region": ("region", "regions"), "severity": ("severity level", "severity levels"),
               "priority": ("priority level", "priority levels"), "status": ("status", "statuses"),
               "env_tier": ("environment", "environments"),
               "customer_tier": ("customer tier", "customer tiers")}
TOKEN_FIELD = {"env_tier": "ENVIRONMENT", "customer_tier": "TIER"}
EXCLUSION_WORDS = re.compile(r"\b(?:exclud\w*|except\w*|omit\w*|other than|besides|aside from|"
                             r"apart from|left out|leaving out|filtered out)\b", re.I)


HEADER_FIELDS = [("status", "status"), ("severity", "severity"), ("priority", "priority"),
                 ("customer", "customer"), ("assignee", "assignee"), ("reporter", "reporter"),
                 ("environment", "environment"), ("created", "created_at"),
                 ("updated", "updated_at"), ("sla due", "sla_due_at")]


def format_ticket(document, metadata):
    fields = [f"{label}: {metadata.get(key, 'unknown')}" for label, key in HEADER_FIELDS]
    fields[0] = fields[0].replace("_", " ")   # "in_progress" -> "in progress"
    components = [c for c in metadata.get("components", []) if c != "unknown"]
    fields.append(f"components: {', '.join(components) or 'none'}")
    return f"[{metadata.get('ticket_key', 'unknown')} | {' | '.join(fields)}]\n{document}"


def describe(result):
    """Readable lines for the user: what is excluded, then each exclusion not applied."""
    excluded = [f"{fld} {v}" for fld, vals in result.exclude.items() for v in vals]
    lines = [f"[GUARDRAIL] Excluding: {', '.join(excluded) or 'nothing'}"]
    lines += [f"[GUARDRAIL] Not applied: {n['message']}" for n in result.not_applied]
    return lines


def normalize_key(key):
    """A few stored keys carry a file name: "SUP-22645-dedicated-capacity-..." -> "SUP-22645"."""
    match = re.match(r"[A-Z][A-Z0-9]*-\d+", key)
    return match.group(0) if match else key


class TicketSearch:
    """What the tools of one agent attempt share: the filter, the cleaned first query, how later
    model queries are stripped, and every ticket the tools returned."""

    def __init__(self, collection, where=None, first_query=None, strip=None,
                 count_matches=False, topic=()):
        self.collection = collection
        self.where = where
        self.pending = [first_query] if first_query else []
        self.strip = strip
        self.count_matches = count_matches
        self.topic = list(topic)
        self.returned = {}      # normalized ticket key -> {"metadata", "document"}
        self.queries = []       # every text sent to ChromaDB
        self._total = None

    def _remember(self, metadata, document):
        key = normalize_key(metadata.get("ticket_key", "unknown"))
        self.returned[key] = {"metadata": metadata, "document": document}

    def total(self):
        if self._total is None:
            self._total = len(self.collection.get(where=self.where, include=[])["ids"])
        return self._total

    def retrieve(self, search_query):
        if self.pending:
            query = self.pending.pop()
        else:
            query = self.strip(search_query) if self.strip else search_query
        self.queries.append(query)
        results = self.collection.query(query_texts=[query], n_results=min(3, self.collection.count()),
                                        where=self.where)
        documents, metadatas = results["documents"][0], results["metadatas"][0]
        if not documents:
            return "No documents found matching these constraints."
        for document, metadata in zip(documents, metadatas):
            self._remember(metadata, document)
        body = "\n\n---\n\n".join(format_ticket(d, m) for d, m in zip(documents, metadatas))
        if not self.count_matches:
            return body
        return (f"Showing {len(documents)} of {self.total()} tickets that match the filters, "
                f"ranked by similarity to your search.\n\n{body}")

    def list_all(self):
        got = self.collection.get(where=self.where, include=["metadatas", "documents"])
        rows = sorted(zip(got["metadatas"], got["documents"]),
                      key=lambda row: (row[0].get("created_at", ""), row[0].get("ticket_key", "")))
        if self.topic:
            note = ("This count is an upper bound: the filters do not check the words "
                    f"{', '.join(self.topic)}.")
        else:
            note = "This count is exact: the filters cover the whole question."
        lines = [f"{len(rows)} tickets match the filters. {note}"]
        for metadata, document in rows[:LIST_CAP]:
            self._remember(metadata, document)
            lines.append(" | ".join([
                metadata.get("ticket_key", "unknown"), metadata.get("status", "unknown").replace("_", " "),
                metadata.get("severity", "unknown"), metadata.get("priority", "unknown"),
                metadata.get("customer", "unknown"), metadata.get("created_at", "unknown"),
                document.split("\n", 1)[0][:80]]))
        if len(rows) > LIST_CAP:
            lines.append(f"... and {len(rows) - LIST_CAP} more.")
        return "\n".join(lines)


def build_tools(search, mode):
    @tool
    def retrieve_jira_tickets(search_query: str) -> str:
        """Search Jira tickets while enforcing preprocessed metadata constraints.

        Each result starts with a header giving the ticket key, status, severity,
        priority, customer, assignee, reporter, environment, created and updated
        dates, SLA due date, and components.

        Args:
            search_query: Semantic search text. The first call may use the
                guardrail's cleaned query instead.
        """
        return search.retrieve(search_query)

    if mode not in FULL_MODES:
        return [retrieve_jira_tickets]

    @tool
    def list_matching_tickets() -> str:
        """List every ticket that matches the system's filters, unranked and sorted by creation
        date, one line each. Use it for "how many" and "list all" questions. The first line
        gives the count and says whether it is exact or an upper bound.
        """
        return search.list_all()

    return [retrieve_jira_tickets, list_matching_tickets]


def new_search(collection, result, mode, guardrail):
    if mode == "plain":
        return TicketSearch(collection)
    full = mode in FULL_MODES
    return TicketSearch(
        collection, result.where, result.clean_query,
        strip=lambda q: guardrail.strip_excluded(TOKEN.sub(" ", q), result.exclude),
        count_matches=full, topic=guardrail.topic_words(result.clean_query) if full else ())


def _and(items):
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def system_prompt(mode, result):
    """full modes name the include filters, but give exclusions only by type and count."""
    if mode not in FULL_MODES:
        return SYSTEM_PROMPT
    included = "; ".join(f"{FIELD_NAMES[f][0].removesuffix(' level')} {' or '.join(v)}"
                         for f, v in result.include.items())
    counts = [f"{len(v)} {FIELD_NAMES[f][len(v) > 1]}" for f, v in result.exclude.items()]
    total = sum(map(len, result.exclude.values()))
    excluded = (f"{_and(counts)} {'was' if total == 1 else 'were'} excluded at the user's request "
                "(not named here)." if counts else "Nothing was excluded.")
    rules = [
        "Cite tickets only by keys that a tool returned in this conversation.",
        "Do not name anything the user asked to exclude, except to say that it was excluded.",
        "If the tools return nothing relevant to the question, answer exactly: No matching tickets found.",
        'For "how many" or "list all" questions, call list_matching_tickets. Its first line says '
        "whether the count is exact or an upper bound; say the same in your answer.",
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
    kind: str                   # unknown_key | excluded_mention | unknown_token
    value: str
    text: str
    hard: bool                  # hard findings fail the check
    field: str | None = None
    in_ticket_text: bool = False   # the key or value also appears in a returned ticket's text
    note: str = ""

    def problem(self, name=None):
        if self.kind == "unknown_key":
            return f"cited {self.text}, which no tool returned"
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

    def problems(self, hard=True):
        return [f.problem() for f in self.findings if f.hard == hard]

    def line(self):
        if not self.passed:
            return f"[ANSWER CHECK] failed: {'; '.join(self.problems())}"
        if self.problems(hard=False):
            return f"[ANSWER CHECK] passed with notes: {'; '.join(self.problems(hard=False))}"
        n = len(self.cited_keys)
        if not n:
            return "[ANSWER CHECK] passed (cited no ticket keys)"
        return f"[ANSWER CHECK] passed (cited {n} key{'s' if n > 1 else ''}, all retrieved)"

    def to_dict(self):
        return {"passed": self.passed, "line": self.line(), "cited_keys": self.cited_keys,
                "findings": [asdict(f) for f in self.findings]}


def check_answer(answer_text, result, retrieved, guardrail, prefixes, mapping=None):
    """(a) Every cited key must be one a tool returned, and the answer must not name an excluded
    value except to say it was excluded. Customers and unknown keys are hard findings; other
    fields are soft, since a returned ticket's own text can name another region or component."""
    mapping = mapping or {}
    returned = {normalize_key(k) for k in retrieved}
    texts = [r["document"] for r in retrieved.values()]
    key_rx = re.compile(rf"\b(?:{'|'.join(map(re.escape, prefixes))})-\d+")
    cited = list(dict.fromkeys(key_rx.findall(answer_text)))
    findings = [Finding("unknown_key", k, k, True, in_ticket_text=any(k in t for t in texts))
                for k in cited if k not in returned]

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
                                   "retrieved_keys": list(search.returned)})
        if check.passed or mode not in FULL_MODES:
            break
        problems = "; ".join(check.problems())
        if attempt == 0:
            record["warnings"].append(f"[ANSWER CHECK] WARNING: {problems}. Retrying once.")
            for_model = "; ".join(f.problem(token_for.get((f.field, f.value)))
                                  for f in check.findings if f.hard)
            task = (f"{model_prompt}\n\nA previous answer was rejected: {for_model}. Answer again "
                    "using only tickets the tools return, and do not name excluded values.")
        else:
            record["warnings"].append(f"[ANSWER CHECK] WARNING: this answer still fails the check: {problems}")
    record["final_answer"] = record["attempts"][-1]["answer"]
    return record


def load_ticket_collection():
    client = chromadb.PersistentClient(path=str(ROOT / "chroma_db"))
    collection = client.get_collection(name=COLLECTION_NAME)
    if not collection.count():
        raise RuntimeError(f"The {COLLECTION_NAME} ChromaDB collection is empty.")
    return collection


def check_consistency(collection, vocab):
    """(e) Refuse to run when vocab.json and the collection disagree on customers, components or
    regions. Returns the ticket key prefixes ("INT", "SUP") for the answer check."""
    metadatas = collection.get(include=["metadatas"])["metadatas"]
    stored = {"customer": {m["customer"] for m in metadatas},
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
    return sorted({m.group(1) for k in (md["ticket_key"] for md in metadatas)
                   if (m := re.match(r"([A-Z][A-Z0-9]*)-\d", k))})


def build_parser():
    parser = argparse.ArgumentParser(
        description="Ask questions about Jira tickets with the metadata guardrail."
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
    parser.add_argument("prompt", nargs="*", help="question to ask about Jira tickets")
    return parser


def main():
    load_dotenv(ROOT / ".env")
    args = build_parser().parse_args()
    user_prompt = " ".join(args.prompt) or DEFAULT_PROMPT

    guardrail = Guardrail.from_vocab(ROOT / "vocab.json", engine=args.engine)
    result = guardrail.process(user_prompt)
    print(f"[GUARDRAIL] Engine: {guardrail.engine}")

    collection = load_ticket_collection()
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
