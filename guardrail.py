"""
guardrail.py - Linguistic Pre-Processing Guardrail (Sprint 2: Core Guardrail Development)

Pipeline
  1. Entity linking   : find mentions of metadata values (customers, regions, severity,
                        priority, status, environment, components) in the user prompt,
                        using the controlled vocabulary produced by schema.py.
  2. Negation scoping : decide which mentions sit inside the scope of a negative cue
                        ("excluding", "other than", "not from", "... should be left out").
                        Two interchangeable engines:
                          - "spacy": dependency parse (en_core_web_sm) -> subtree of the cue
                          - "rules": deterministic cue/connector scanner (no model needed;
                                     also used as fallback when spaCy is unavailable)
  3. Translation layer: excluded / included values -> ChromaDB `where` hard filter, plus a
                        cleaned query string with the negated span removed so the excluded
                        concept is not embedded into the query vector.

Usage
  g = Guardrail.from_vocab("vocab.json")
  r = g.process("P0 incidents in us-east, excluding BrightCart and NimbleDocs")
  collection.query(query_texts=[r.clean_query], where=r.where, n_results=10)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from schema import SOURCES

# ----------------------------------------------------------------------------
# Lexicons
# ----------------------------------------------------------------------------
# Strong cues: unambiguous exclusion operators that scope FORWARD.
STRONG_PRE_CUES = [
    "not including", "not involving", "anything but", "none from", "outside of",
    "except for", "other than", "aside from", "apart from", "rather than", "instead of",
    "leave out", "leaving out", "filter out", "filtering out", "exclude", "excludes", "excluding",
    "except", "besides", "ignore", "ignoring", "skip", "skipping", "omit", "omitting",
    "minus", "but not", "and not", "nor", "everything but", "all but",
]
# Weak cues: generic negators. They exclude a mention only when the negation applies to it
# directly: nothing but connector words / inclusion verbs sit between the cue and the mention,
# and the word after it ends the phrase (see FOLLOWERS). So "streaming is not working for Acme"
# and "without kvcache logs" exclude nothing.
WEAK_PRE_CUES = ["not", "n't", "no", "never", "don't", "do not", "doesn't", "shouldn't", "without",
                 "nothing"]
# Auxiliary before a weak cue. "do" negates the verb that follows, so it only excludes
# when an inclusion verb comes before the mention ("don't show X", not "why doesn't X work").
# A copula after a wh-word is an inverted question ("why isn't X working"), not an exclusion.
DO_AUX = {"do", "does", "did"}
COPULA_AUX = {"is", "are", "was", "were"}
WH_WORDS = {"why", "how", "when", "where"}
SCOPE_PREPS = {"in", "from", "for", "on", "at"}
# spaCy engine: the tokenizer splits "us-west" into three tokens, so regions are swapped for
# plain place names before parsing. Masking customers or levels too scored worse
# (verify-artifacts/2026-11-17-guardrail-check/spacy-placeholder-grid.txt).
PARSE_PLACEHOLDER = {"region": ["Europe", "Asia", "Africa"]}
# Post cues: scope BACKWARD over the mentions immediately before them.
POST_CUES = ["should be excluded", "must be excluded", "are excluded", "is excluded", "excluded",
             "should be ignored", "ignored", "left out", "omitted", "filtered out",
             "not included", "not relevant", "out of scope"]
INCLUSION_VERBS = {"include", "includes", "including", "show", "count", "consider", "want",
                   "need", "list", "return", "involve", "mention", "use", "pull", "retrieve",
                   "bring", "give", "care", "about", "look", "at", "touch"}
CONNECTORS = {
    ",", "and", "or", "/", "&", "the", "a", "an", "any", "anything", "all", "from", "in", "for",
    "on", "of", "to", "at", "by", "with", "related", "involving", "about", "regarding", "that",
    "ticket", "tickets", "issue", "issues", "incident", "incidents", "case", "cases", "request",
    "requests", "customer", "customers", "account", "accounts", "tenant", "tenants", "region",
    "regions", "component", "components", "environment", "env", "service", "services", "ones",
    "those", "these", "data", "docs", "documents", "results", "reported", "raised", "filed",
    "opened", "should", "must", "be", "are", "is", "were", "was", "also", "either", "level",
    "severity", "priority", "status", "team", "s", "'s", "either", "both", "even", "please",
}
TERMINATORS = {"but", "only", "just", ".", ";", "?", "!", ":", "while", "whereas", "then", "instead"}
# Confluence page nouns. After another negated mention they name the records ("no BrightCart
# runbooks"), even where the vocabulary also has them as components (runbooks, playbooks, docs).
PAGE_NOUNS = {"page", "pages", "doc", "docs", "document", "documents", "runbook", "runbooks",
              "playbook", "playbooks", "spec", "specs", "article", "articles"}
# Words that may follow a mention negated by a weak cue: the phrase ends, or the mention names
# the records ("no BrightCart issues"). Any other word means the mention modifies it ("kvcache
# logs") or is itself modified ("resolved quickly"), so the negation is not about the mention.
FOLLOWERS = (CONNECTORS - {"the", "a", "an", "any", "anything", "all", "either", "both", "even",
                           "those", "these"}) | TERMINATORS | {
    "bug", "bugs", "problem", "problems", "outage", "outages", "plan", "plans", "tier", "tiers",
    # Jira issue types: "no BrightCart tasks", "support requests", "major incidents"
    "task", "tasks", "question", "questions", "story", "stories", "epic", "epics", "subtask",
    "subtasks", "major", "support", "access", "billing"} | PAGE_NOUNS
NON_PREFIX = re.compile(r"\bnon[\s\-]?$", re.I)
# clean_query tidying after a negated span is cut out.
RECORD_NOUNS = {"ticket", "tickets", "issue", "issues", "incident", "incidents", "bug", "bugs",
                "case", "cases", "request", "requests", "problem", "problems", "outage", "outages",
                "task", "tasks", "account", "accounts", "tenant", "tenants", "customer", "customers",
                "region", "regions", "component", "components", "service", "services",
                "environment", "environments", "plan", "plans", "tier", "tiers", "one", "ones"}
CONTENTLESS = ((CONNECTORS - RECORD_NOUNS) | INCLUSION_VERBS | set(TERMINATORS)
               | {"i", "me", "you", "anything", "everything", "nothing", "results", "please", "here",
                  "do", "does", "did", "when", "who", "which", "where", "then"})
QUESTION_WORDS = {"how", "many", "much", "what", "there", "every", "total", "number", "jira"}
# a record noun right after the cut belonged to the negated phrase: "not the self-serve plan"
RECORD_NOUN = re.compile(rf"^\s*(?:{'|'.join(sorted(RECORD_NOUNS))})\b"
                         r"(?=\s*(?:$|[,.;:?!]|(?:and|or|then|please)\b))", re.I)
# words left dangling before the cut: "customers who are", "the customer was", "Tickets in".
# A bare "who" stays: "Who besides X had ..." -> "Who had ...".
LEFT_DANGLE = re.compile(
    r"(?:^|\s)(?:(?:who|that|which|where)(?:\s+the\s+(?:customer|tenant|account)s?)?"
    r"\s+(?:are|is|were|was)|are|is|were|was|in|from|of|for|on|to|with|by|at|and|or|"
    r"please|do|does|did|i)$", re.I)
# leading words with nothing before them: "and give me", "; what", "when you list", "from this"
LEAD_DANGLE = re.compile(r"^(?:\s*(?:[,.;:]|and\b|or\b|then\b|here\b|please\b|when\s+you\b|"
                         r"from\b|in\b|of\b|for\b))+", re.I)
# after a trimmed left side: "Customers that are [cut] and had" -> "Customers had"
RIGHT_DANGLE = re.compile(r"^\s*(?:and|or|then)\b", re.I)
# "no customers other than X", "nothing but sev0", "ignore everything except X": X is the only
# value wanted, so it becomes an include.
ONLY_PHRASE = re.compile(
    r"\b(?:(?:ignore|omit|skip|exclude)\s+everything|no(?:\s+one)?|none|nothing|nobody)"
    r"(?:\s+[a-z]+){0,2}?\s+(?:except(?:\s+for)?|but|other\s+than|besides|apart\s+from|aside\s+from)\s+",
    re.I)
# "not just for BrightCart" widens the search: BrightCart is neither a filter nor an exclusion.
NOT_JUST = re.compile(r"\bnot\s+(just|only)\b", re.I)

# "s?" accepts plurals: "sev1s", "P0s", "priority-2s".
LEVEL_PATTERNS = [
    (r"\bsev(?:erity)?[\s\-]?([0-4])s?\b", "severity", "sev{}"),
    (r"\bp([0-4])s?\b", "priority", "p{}"),
    (r"\bpriority[\s\-]?([0-4])s?\b", "priority", "p{}"),
]
ENV_PATTERNS = [(r"\b(?:prod|production)\b", "prod"), (r"\b(?:staging|stage|pre-?prod)\b", "staging"),
                (r"\b(?:dev|development|sandbox)\b", "dev")]
STATUS_PATTERNS = [(r"\bresolved\b", "resolved"), (r"\bclosed\b", "closed"),
                   (r"\bin[\s\-]progress\b", "in_progress"), (r"\btriage\b", "triage"),
                   (r"\bwaiting on customer\b", "waiting_on_customer")]
# A status word that is not a ticket status filters nothing. "resolved it", "closed the ticket":
# a verb with an object. "the triage checklist", "support triage": triage names the process; it is
# a status only after in/to/awaiting/needs/status or before a record noun ("triage tickets").
STATUS_OBJECT = re.compile(r"\s+(?:it|them|this|that|these|those|the|a|an|my|our|their|his|her|its|"
                           r"your)\b", re.I)
TRIAGE_STATE_BEFORE = re.compile(r"\b(?:in|into|to|awaiting|needs?|needing|status:?)\s+$", re.I)
RECORD_AFTER = re.compile(r"\s+(?:tickets?|issues?|incidents?|requests?|tasks?|items?|bugs?|cases?)\b",
                          re.I)
STATUS_HINT = {"resolved": "only resolved tickets", "closed": "only closed tickets",
               "triage": "only tickets in triage"}
# Source names. Record nouns ("tickets", "pages", "docs") name no source: "which tickets" is how
# people ask about anything. Lowercase "pr" is often public relations, so only "PR"/"PRs" count.
SOURCE_PATTERNS = [(r"\bjira\b", re.I, "jira"), (r"\bconfluence\b", re.I, "confluence"),
                   (r"\bwiki\b", re.I, "confluence"), (r"\bgithub\b", re.I, "github"),
                   (r"\bpull[\s\-]requests?\b", re.I, "github"), (r"\bPRs?\b", 0, "github")]
SOURCE_NAMES = {"jira": "Jira", "confluence": "Confluence", "github": "GitHub"}
TIER_PATTERNS = [(r"\bdedicated[\s\-](?:tier|customers?|plan)\b", "dedicated"),
                 (r"\benterprise[\s\-](?:tier|customers?|plan)\b", "enterprise"),
                 (r"\bself[\s\-]?serve\b", "self_serve")]

# Fields whose positive mention becomes a hard INCLUDE filter. Components are deliberately
# left out: words like "streaming" or "billing" usually describe the topic, not a filter.
INCLUDE_FIELDS = {"customer", "severity", "priority", "status", "region", "customer_tier", "source"}
# Guardrail field -> list-valued metadata key, filtered with $contains / $not_contains. Every
# source stores these three (a Jira ticket's customers list holds only its own customer).
LIST_FIELDS = {"region": "regions", "component": "components", "customer": "customers"}
# Clauses on these fields filter every source. Every other clause (includes on customer or
# region, and anything on severity, priority, status, environment or tier) describes a Jira
# field and leaves other sources alone.
SHARED_EXCLUDE = set(LIST_FIELDS) | {"source"}
SHARED_INCLUDE = {"source"}
NOT_JIRA = {"source": {"$ne": "jira"}}
# A single-word component that is a common English word ("billing", "logs") is excluded only
# by one of these cues, or when the prompt calls it a component or service. "not", "no", "n't"
# and "without" usually negate a verb or a different noun ("without kvcache logs").
CLEAR_CUES = ["not including", "not involving", "anything but", "none from", "outside of",
              "except for", "other than", "aside from", "apart from", "leave out", "leaving out",
              "filter out", "filtering out", "exclude", "excludes", "excluding", "except", "ignore",
              "ignoring", "skip", "skipping", "omit", "omitting", "everything but", "all but"]
COMPONENT_CONTEXT = re.compile(r"\s+(?:components?|services?)\b", re.I)
COMMON_WORDS = set(Path(__file__).with_name("english_top10k.txt").read_text(encoding="utf-8").split())


@dataclass
class Mention:
    start: int
    end: int
    field: str
    value: str
    text: str


@dataclass
class GuardrailResult:
    query: str
    clean_query: str
    exclude: dict = field(default_factory=dict)   # field -> sorted list of values
    include: dict = field(default_factory=dict)
    where: dict | None = None
    engine: str = "rules"
    trace: list = field(default_factory=list)
    # filters the prompt hinted at but the guardrail did not apply, each
    # {"kind": weak_cue | unmatched | related | not_just | unclear_include, "field", "value", "text",
    #  "message"}
    not_applied: list = field(default_factory=list)
    spans: list = field(default_factory=list)      # negated (start, end) character spans


# ----------------------------------------------------------------------------
class Guardrail:
    def __init__(self, vocab: dict, engine: str = "rules", apply_includes: bool = True):
        self.vocab = vocab
        self.apply_includes = apply_includes
        self._patterns = self._compile(vocab)
        self._common = {c for c in vocab["components"] if "_" not in c
                        and (c in COMMON_WORDS or (c.endswith("s") and c[:-1] in COMMON_WORDS))}
        self.nlp = None
        if engine in ("auto", "spacy"):
            try:
                import spacy
                self.nlp = spacy.load("en_core_web_sm")
            except Exception:
                if engine == "spacy":
                    raise
        self.engine = "spacy" if self.nlp is not None else "rules"

    @classmethod
    def from_vocab(cls, path: str, **kw):
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh), **kw)

    # ---------------- 1. entity linking ----------------
    @staticmethod
    def _compile(vocab):
        pats = []
        for key, forms in vocab["customers"].items():
            for f in set(forms) | {key}:
                core = re.sub(r"[\s,]*\b(inc|llc|ltd|corp|co)\b\.?|\(.*?\)", "", f, flags=re.I).strip()
                if len(core) < 4:
                    continue
                # tolerate optional spaces inside camel-case names: "Bright Cart" ~ "BrightCart"
                parts = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", core) or [core]
                body = r"(?:\s*&\s*|[\s.\-])?".join(re.escape(p) for p in parts)   # "Ink & Byte"
                pats.append((re.compile(rf"\b{body}(?:[\s,]+(?:inc|llc|ltd|corp)\.?)?(?:'s)?\b", re.I),
                             "customer", key))
        for r in vocab["regions"]:
            a, b = r.split("-")
            pats.append((re.compile(rf"\b{a}[\s\-]?{b}(?:[\s\-]?\d)?\b", re.I), "region", r))
        forms = vocab.get("component_forms") or {c: [c] for c in vocab["components"]}
        for c, spellings in forms.items():
            for f in spellings:
                body = r"[\s\-_]?".join(map(re.escape, f.split("_")))
                pats.append((re.compile(rf"\b{body}s?\b", re.I), "component", c))
        for p, fld, fmt in LEVEL_PATTERNS:
            pats.append((re.compile(p, re.I), fld, fmt))
        for p, v in ENV_PATTERNS:
            pats.append((re.compile(p, re.I), "env_tier", v))
        for p, v in STATUS_PATTERNS:
            pats.append((re.compile(p, re.I), "status", v))
        for p, v in TIER_PATTERNS:
            pats.append((re.compile(p, re.I), "customer_tier", v))
        for p, flags, v in SOURCE_PATTERNS:
            pats.append((re.compile(p, flags), "source", v))
        return [(rx, fld, val, _first_literal(rx)) for rx, fld, val in pats]

    def link_entities(self, text: str) -> list[Mention]:
        # A pattern can only match where its first literal word occurs, so most of the ~7,000
        # vocabulary patterns are skipped on a long page (2.2 s -> 0.5 s per page).
        # casefold, not lower: re.I matches "ſ" as s and the Kelvin sign as k, and so does casefold
        found, low = [], text.casefold()
        for rx, fld, val, lit in self._patterns:
            if lit is not None and lit not in low:
                continue
            for m in rx.finditer(text):
                v = val.format(m.group(1)) if "{}" in val else val
                found.append(Mention(m.start(), m.end(), fld, v, m.group(0)))
        # keep longest non-overlapping mentions; on an exact tie ("staging" is an environment
        # and a component) the other field wins, since components describe the topic
        found.sort(key=lambda m: (-(m.end - m.start), m.start, m.field == "component"))
        kept = []
        for m in found:
            if all(m.end <= k.start or m.start >= k.end for k in kept):
                kept.append(m)
        return sorted(kept, key=lambda m: m.start)

    # ---------------- 2a. negation scope: rule engine ----------------
    @staticmethod
    def _tokens(text):
        return [(m.group(0).lower(), m.start(), m.end())
                for m in re.finditer(r"n't|'s|[A-Za-z0-9][A-Za-z0-9\-_.]*[A-Za-z0-9]|[A-Za-z0-9]|[^\sA-Za-z0-9]", text)]

    @staticmethod
    def _find_cues(text, cues):
        hits, low = [], text.lower()
        for c in sorted(cues, key=len, reverse=True):
            # "n't" is glued to its auxiliary ("aren't"), so it takes no left word boundary
            pre = "" if c == "n't" else r"(?<![a-z])"
            for m in re.finditer(rf"{pre}{re.escape(c)}(?![a-z])", low):
                if not any(m.start() < e and m.end() > s for s, e, _ in hits):
                    hits.append((m.start(), m.end(), c))
        return sorted(hits)

    def _scope_rules(self, text, mentions):
        toks = self._tokens(text)
        neg_idx, spans, trace = set(), [], []
        # blocked: weak-cue mentions failing the follower rule; common: common-word components a
        # weak cue would have excluded; unmatched: capitalized names a cue negates but nothing links
        notes = {"blocked": set(), "common": set(), "unmatched": []}

        def mention_at(pos):
            for i, m in enumerate(mentions):
                if m.start <= pos < m.end:
                    return i
            return None

        def next_word(pos):
            return next((t[0] for t in toks if t[1] >= pos), None)

        def plain_common(mi):
            m = mentions[mi]
            return (m.field == "component" and m.value in self._common
                    and not COMPONENT_CONTEXT.match(text, m.end))

        def capital_run(k):
            words = []
            while k < len(toks) and mention_at(toks[k][1]) is None and text[toks[k][1]].isupper():
                words.append(text[toks[k][1]:toks[k][2]])
                k += 1
            return " ".join(words)

        def scan_forward(cue_end, strong, need_verb=False):
            i = next((k for k, t in enumerate(toks) if t[1] >= cue_end), len(toks))
            got, slack, last_end, after_prep = [], (4 if strong else 0), cue_end, False
            while i < len(toks):
                w, s, e = toks[i]
                mi = mention_at(s)
                if mi is not None and not strong and plain_common(mi):
                    # a weak cue reads a common-word component as a plain word ("can't access")
                    if not got and next_word(mentions[mi].end) in FOLLOWERS | {None}:
                        notes["common"].add(mi)
                    break
                if (mi is not None and got and mentions[mi].text.lower() in PAGE_NOUNS
                        and not text[last_end:s].strip()):
                    break   # right after a mention the page noun ends the phrase, like "tickets"
                if mi is not None:
                    if need_verb and not got:
                        break
                    # "P3 tickets in us-east": a preposition into a new field qualifies, not extends
                    if got and after_prep and mentions[mi].field != mentions[got[-1]].field:
                        break
                    after_prep = False
                    if mi not in got:
                        got.append(mi)
                    last_end = max(last_end, mentions[mi].end)
                    while i < len(toks) and toks[i][1] < mentions[mi].end:
                        i += 1
                    slack = 0
                    continue
                if w == "," and not got:
                    break
                if w in TERMINATORS:
                    break
                if not got and w in INCLUSION_VERBS:
                    need_verb = False
                    i += 1
                    continue
                if w in CONNECTORS:
                    after_prep = after_prep or w in SCOPE_PREPS
                    i += 1
                    continue
                if (strong or after_prep) and text[s].isupper():
                    notes["unmatched"].append(capital_run(i))
                    break
                if not got and slack > 0:
                    slack -= 1
                    i += 1
                    continue
                break
            if got and not strong and next_word(last_end) not in FOLLOWERS | {None}:
                notes["blocked"].update(got)
                return [], last_end
            return got, last_end

        def scan_backward(cue_start):
            i = max((k for k, t in enumerate(toks) if t[2] <= cue_start), default=-1)
            got, first_start = [], cue_start
            while i >= 0:
                w, s, e = toks[i]
                mi = mention_at(s)
                if mi is not None:
                    if mi not in got:
                        got.append(mi)
                    first_start = min(first_start, mentions[mi].start)
                    while i >= 0 and toks[i][1] >= mentions[mi].start:
                        i -= 1
                    continue
                if w in TERMINATORS or w in INCLUSION_VERBS:
                    break
                if w in CONNECTORS:
                    i -= 1
                    continue
                break
            return got, first_start

        for s, e, c in self._find_cues(text, POST_CUES):
            got, start = scan_backward(s)
            if got:
                neg_idx.update(got); spans.append((start, e)); trace.append(f"post-cue '{c}'")
        for s, e, c in self._find_cues(text, STRONG_PRE_CUES + WEAK_PRE_CUES):
            if any(a <= s < b for a, b in spans):
                continue
            strong, need_verb = c in STRONG_PRE_CUES, False
            if not strong:
                words = re.findall(r"[a-z]+", text[:e].lower())
                aux = words[-2] if c.endswith("not") and len(words) >= 2 else (
                    re.sub(r"n$", "", words[-2]) if c.endswith("n't") and len(words) >= 2 else "")
                before = words[-3] if len(words) >= 3 else ""
                if aux in COPULA_AUX and before in WH_WORDS:
                    continue
                need_verb = aux in DO_AUX
            got, end = scan_forward(e, strong=strong, need_verb=need_verb)
            if got:
                neg_idx.update(got); spans.append((s, end)); trace.append(f"cue '{c}'")
        return neg_idx, spans, trace, notes

    # ---------------- 2b. negation scope: spaCy dependency engine ----------------
    def _scope_spacy(self, text, mentions):
        # Parse a copy of the prompt with each linked mention swapped for a plain placeholder
        # word: the small model mis-tags names like "NorthBridge Bank PLC" or "us-west".
        masked, pos, mspan, shifts, used = "", 0, [], [], {}
        for m in mentions:
            masked += text[pos:m.start]
            pool = PARSE_PLACEHOLDER.get(m.field, [m.text])
            rep = pool[used.get(m.field, 0) % len(pool)]
            used[m.field] = used.get(m.field, 0) + 1
            mspan.append((len(masked), len(masked) + len(rep)))
            shifts.append((m.end, len(rep) - (m.end - m.start)))
            masked += rep
            pos = m.end
        masked += text[pos:]
        doc = self.nlp(masked)

        def to_masked(x):
            return x + sum(d for end, d in shifts if end <= x)

        tok_of = {i: {t.i for t in doc if t.idx < b and t.idx + len(t) > a} for i, (a, b) in enumerate(mspan)}
        nominal = {"NOUN", "PROPN", "PRON", "NUM"}

        def phrase(tok, appos=False):
            """tok's subtree, pruning clauses, verb or 'but' conjuncts, and 'just X' contrasts.
            An appositive is a new item ("show X, list Y") unless it is the negated one ("X, not Y")."""
            out, stack = set(), [tok]
            while stack:
                t = stack.pop()
                out.add(t.i)
                stack.extend(c for c in t.children if keep(c) and (appos or c.dep_ != "appos"))
            return out

        def keep(c):
            if c.dep_ in ("relcl", "advcl", "parataxis") or (c.dep_ == "conj" and c.pos_ in ("VERB", "AUX")):
                return False
            if c.dep_ == "conj" and any(x.lower_ == "but" for x in c.head.children):
                return False
            return not any(x.lower_ in ("just", "only") for x in c.children)

        def union(toks):
            return set().union(*map(phrase, toks)) if toks else set()

        def pre_scope(span, strong):
            cue = set(range(span.start, span.end))
            kids = [c for t in span for c in t.children if c.i not in cue and c.i >= span.end and keep(c)
                    and c.dep_ not in ("nsubj", "nsubjpass", "aux", "auxpass", "neg", "punct", "cc", "mark")]
            if kids:
                return union(kids)
            heads = [t.head for t in span if t.head.i not in cue]
            # "didn't the scheduler recover": do-support marks the head as a verb even when mis-tagged
            verbal = any(c.lemma_.lower() == "do" and c.dep_ == "aux" for h in heads for c in h.children)
            for head in sorted(heads, key=lambda h: h.i < span.start):   # prefer heads after the cue
                if head.pos_ in nominal and not verbal:   # "Skip billing tickets", "but not BrightCart"
                    return {i for i in phrase(head, appos=head.i < span.start) if i >= span.end}
            if strong or not heads:
                return set()
            head = heads[0]
            if head.pos_ == "AUX" or head.lemma_ == "be":   # "customers who aren't BrightCart"
                return union([c for c in head.children if c.i >= span.end
                              and c.dep_ in ("attr", "prep", "acomp", "oprd")])
            if head.lemma_.lower() in INCLUSION_VERBS or (head.pos_ == "ADP" and not verbal):  # "don't include X"
                return union([c for c in head.children if c.i >= span.end
                              and c.dep_ in ("dobj", "obj", "prep", "pobj", "attr", "npadvmod", "dative")])
            return set()                                    # "why doesn't X get alerts": negates the verb

        def post_scope(span):
            root = span.root
            for pred in (root, root.head):
                subj = [c for c in pred.children if c.dep_ in ("nsubj", "nsubjpass") and c.i < span.start]
                if subj:
                    return union(subj)
            if root.dep_ in ("acl", "amod") and root.head.i < span.start:   # "BrightCart excluded"
                return phrase(root.head)
            return set()

        neg_idx, spans, trace = set(), [], []

        def apply(scope, s, e, label):
            got = {i for i, toks in tok_of.items() if toks & scope}
            if got:
                neg_idx.update(got)
                spans.append((min([s] + [mentions[i].start for i in got]),
                              max([e] + [mentions[i].end for i in got])))
                trace.append(label)

        def cue_span(s, e):
            if any(m.start < e and m.end > s for m in mentions):
                return None
            return doc.char_span(to_masked(s), to_masked(e), alignment_mode="expand")

        post = self._find_cues(text, POST_CUES)
        for s, e, c in post:
            span = cue_span(s, e)
            if span is not None:
                apply(post_scope(span), s, e, f"dep: post cue '{c}'")
        for s, e, c in self._find_cues(text, STRONG_PRE_CUES + WEAK_PRE_CUES):
            if c in WEAK_PRE_CUES and re.match(r"\s+(?:just|only)\b", text[e:], re.I):
                continue                                    # "not just X, also Y" adds, it doesn't exclude
            span = None if any(a <= s < b for a, b, _ in post) else cue_span(s, e)
            if span is not None:
                apply(pre_scope(span, c in STRONG_PRE_CUES), s, e, f"dep: cue '{c}'")

        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return neg_idx, merged, trace

    # ---------------- 3. translation layer ----------------
    @staticmethod
    def to_where(exclude: dict, include: dict) -> dict | None:
        """One clause per field, ANDed together; several included values of one field are ORed.
        Clauses on Jira fields are grouped under {"$or": [not Jira, <clauses>]}, so they filter
        tickets and leave pages alone."""
        shared, jira = [], []
        for fld, vals in sorted(exclude.items()):
            if fld not in LIST_FIELDS and include.get(fld):
                continue  # an $eq/$in on the same field already rules these values out
            if fld in LIST_FIELDS:
                clauses = [{LIST_FIELDS[fld]: {"$not_contains": v}} for v in vals]
            else:
                clauses = [{fld: {"$ne": vals[0]}} if len(vals) == 1 else {fld: {"$nin": vals}}]
            (shared if fld in SHARED_EXCLUDE else jira).extend(clauses)
        for fld, vals in sorted(include.items()):
            if fld in LIST_FIELDS:
                ors = [{LIST_FIELDS[fld]: {"$contains": v}} for v in vals]
                clause = ors[0] if len(ors) == 1 else {"$or": ors}
            else:
                clause = {fld: {"$eq": vals[0]}} if len(vals) == 1 else {fld: {"$in": vals}}
            (shared if fld in SHARED_INCLUDE else jira).append(clause)
        if jira:
            shared.append({"$or": [NOT_JIRA, _all(jira)]})
        return _all(shared) if shared else None

    @staticmethod
    def _tidy(s):
        s = re.sub(r"\s{2,}", " ", s)
        s = re.sub(r"\s+([,.?;])", r"\1", s)
        s = re.sub(r"\b(or|and|but)\s*([,.?;]|$)", r"\2", s)
        s = re.sub(r"[,;]+\s*([.?!])", r"\1", s)               # "throttled, ?" -> "throttled?"
        return s.strip(" ,;")

    def process(self, query: str, engine: str | None = None) -> GuardrailResult:
        engine = engine or self.engine
        mentions = self.link_entities(query)
        if engine == "spacy":
            neg_idx, spans, trace = self._scope_spacy(query, mentions)
            notes = {"blocked": set(), "common": set(), "unmatched": []}
        else:
            neg_idx, spans, trace, notes = self._scope_rules(query, mentions)
        not_applied = []

        def notice(kind, m, message):
            not_applied.append({"kind": kind, "field": m.field, "value": m.value, "text": m.text,
                                "message": message})

        for i, m in enumerate(mentions):                  # "non-BrightCart"
            prefix = NON_PREFIX.search(query, 0, m.start)
            if prefix:
                neg_idx.add(i)
                spans.append((prefix.start(), m.end))
                trace.append(f"prefix 'non-' on '{m.text}'")

        only = ONLY_PHRASE.search(query)
        if only:
            only_mentions = {i for i, m in enumerate(mentions) if m.start >= only.end()}
            if only_mentions:
                neg_idx.difference_update(only_mentions)
                spans = [(start, end) for start, end in spans
                         if not any(mentions[i].start < end and mentions[i].end > start
                                    for i in only_mentions)]
                first_mention = min(mentions[i].start for i in only_mentions)
                spans.append((only.start(), first_mention))
                trace.append("'no ... other than X' means only X")

        widened = set()                                   # "not just for BrightCart"
        nj = NOT_JUST.search(query)
        if nj and not re.search(r"\bbut\b", query[nj.end():], re.I):
            stop = re.search(r"[,.;:?!]", query[nj.end():])
            limit = nj.end() + stop.start() if stop else len(query)
            widened = {i for i, m in enumerate(mentions) if nj.end() <= m.start < limit}
            for i in sorted(widened, key=lambda i: mentions[i].start):
                notice("not_just", mentions[i],
                       f"Not filtering on {mentions[i].text}: 'not {nj.group(1).lower()}' widens the search.")

        clear = [s for s, _, _ in self._find_cues(query, CLEAR_CUES + POST_CUES)]
        dropped = {i for i in neg_idx
                   if mentions[i].field == "component" and mentions[i].value in self._common
                   and not COMPONENT_CONTEXT.match(query, mentions[i].end)
                   and not any(a <= c < b for a, b in spans if a <= mentions[i].start < b
                               for c in clear)}
        if dropped:
            neg_idx -= dropped
            inside = lambda span, idx: any(span[0] <= mentions[i].start < span[1] for i in idx)
            spans = [sp for sp in spans if not inside(sp, dropped) or inside(sp, neg_idx)]
            trace.extend(f"common word '{mentions[i].text}' not excluded: no clear cue"
                         for i in sorted(dropped))
        for i in sorted(notes["blocked"] | notes["common"] | dropped, key=lambda i: mentions[i].start):
            t = mentions[i].text
            notice("weak_cue", mentions[i], f"Not excluding {t}. Say 'exclude {t}' if you meant that.")
        for name in notes["unmatched"]:
            not_applied.append({"kind": "unmatched", "field": None, "value": None, "text": name,
                                "message": f"Couldn't match '{name}' to a known customer, region or "
                                           "component, so nothing was excluded for it."})

        exclude, include = {}, {}
        unclear = (notes["blocked"] | widened) - neg_idx   # neither a filter nor an exclusion
        noticed = {(n["field"], n["value"]) for n in not_applied}
        for i, m in enumerate(mentions):
            if m.field == "status" and not self._is_status(query, m):
                unclear.add(i)
                trace.append(f"'{m.text}' is not a ticket status here")
                if ("status", m.value) not in noticed:
                    noticed.add(("status", m.value))
                    notice("unclear_include", m,
                           f"Not filtering status {m.value}. Say '{STATUS_HINT[m.value]}' if you meant that.")
            elif m.field == "source" and m.value not in SOURCES and i not in neg_idx:
                unclear.add(i)                             # "only GitHub" would return nothing
                if ("source", m.value) not in noticed:
                    noticed.add(("source", m.value))
                    notice("unclear_include", m, f"Not filtering source {m.value}. No "
                                                 f"{SOURCE_NAMES[m.value]} documents are loaded yet.")
        for i, m in enumerate(mentions):
            if i not in unclear:
                (exclude if i in neg_idx else include).setdefault(m.field, set()).add(m.value)
        if re.search(r"\bnothing\s+lower\b", query, re.I):
            explicit_severity = [
                int(m.value[3:])
                for m in mentions
                if m.field == "severity"
            ]
            if explicit_severity:
                highest_explicit = max(explicit_severity)
                known_levels = self.vocab.get(
                    "severity_levels", [f"sev{i}" for i in range(5)]
                )
                lower_levels = [
                    value for value in known_levels
                    if re.fullmatch(r"sev\d+", value)
                    and int(value[3:]) > highest_explicit
                ]
                if lower_levels:
                    exclude.setdefault("severity", set()).update(lower_levels)
        for fld in list(include):              # exclusion always wins over inclusion
            include[fld] -= exclude.get(fld, set())
            if fld not in INCLUDE_FIELDS or not include[fld] or not self.apply_includes:
                del include[fld]
        exclude = {k: sorted(v) for k, v in exclude.items()}
        include = {k: sorted(v) for k, v in include.items()}
        for c in exclude.get("component", []):
            related = self.related_components(c)
            if related:
                more = f" and {len(related) - 5} more" if len(related) > 5 else ""
                not_applied.append({
                    "kind": "related", "field": "component", "value": c, "text": c,
                    "message": f"Excluded {c} only. Related components still included: "
                               f"{', '.join(related[:5])}{more}. Say 'exclude {related[0]}' to add one."})

        spans = self._merge(spans)
        return GuardrailResult(query, self._cut(query, spans), exclude, include,
                               self.to_where(exclude, include), engine, trace, not_applied, spans)

    @staticmethod
    def _is_status(query, m):
        """Whether a status mention describes tickets (see STATUS_OBJECT and TRIAGE_STATE_BEFORE)."""
        if m.value in ("resolved", "closed"):
            return not STATUS_OBJECT.match(query, m.end)
        if m.value == "triage":
            return bool(TRIAGE_STATE_BEFORE.search(query[:m.start]) or RECORD_AFTER.match(query, m.end))
        return True

    @staticmethod
    def _merge(spans):
        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return merged

    def _cut(self, query, spans):
        """Remove the negated spans before embedding, with the words each cut leaves dangling:
        "customers who aren't X" -> "customers", "not the X plan" -> "", "; show Y" -> "show Y"."""
        clean = query[:spans[0][0]] if spans else query
        for k, (start, end) in enumerate(spans):
            right = query[end:spans[k + 1][0] if k + 1 < len(spans) else len(query)]
            if NON_PREFIX.match(query, start, start + 4):       # "non-X customers": noun is the head
                clean += right
                continue
            left = clean.rstrip()
            while (m := LEFT_DANGLE.search(left)):
                left = left[:m.start()].rstrip()
            trimmed = left != clean.rstrip()
            right = RECORD_NOUN.sub("", right, count=1)
            right = re.sub(r"^\s*but\b", "", right, flags=re.I)
            if re.match(r"\s*[.;]", right) and not self._content(left, nouns=False):
                left = ""                                       # "Tickets in Triage are ignored."
            if not left.strip() or trimmed:
                right = RIGHT_DANGLE.sub("", right) if left.strip() else LEAD_DANGLE.sub("", right)
            clean = f"{left} {right}" if left else right
        clean = self._tidy(clean)
        return clean if self._content(clean) else "tickets"

    @staticmethod
    def _content(text, nouns=True):
        """Words that say what to search for. Record nouns count unless nouns=False."""
        empty = CONTENTLESS if nouns else CONTENTLESS | RECORD_NOUNS
        return [w for w in re.findall(r"[a-z0-9][a-z0-9'\-]*", text.lower()) if w not in empty]

    def strip_excluded(self, text: str, exclude: dict) -> str:
        """A model-written search query without excluded values: negated spans and plain mentions."""
        clean = self.process(text).clean_query
        drop = [m for m in self.link_entities(clean) if m.value in exclude.get(m.field, ())]
        for m in reversed(drop):
            clean = clean[:m.start] + clean[m.end:]
        clean = self._tidy(clean) if drop else clean
        return clean if self._content(clean) else "tickets"

    def topic_words(self, text: str) -> list[str]:
        """Words of a query that no metadata filter checks. Components and environments are
        topic words, since they never become an include filter."""
        for m in reversed(self.link_entities(text)):
            if m.field in INCLUDE_FIELDS:
                text = text[:m.start] + " " + text[m.end:]
        return [w for w in self._content(text) if w not in RECORD_NOUNS | QUESTION_WORDS]

    def related_components(self, component: str) -> list[str]:
        """Longer component names containing this one as whole words: webhooks -> webhook_delivery."""
        def words(name):
            return [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in name.split("_")]
        root, n = words(component), len(words(component))
        return sorted(c for c in self.vocab["components"] if c != component
                      and any(words(c)[k:k + n] == root for k in range(len(words(c)) - n + 1)))


def _all(clauses):
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def _first_literal(rx) -> str | None:
    """The lowercased literal text a pattern must start with after its leading \\b, or None when
    the pattern has no such prefix or a top-level alternation (either side could match)."""
    depth, escaped = 0, False
    for ch in rx.pattern:
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "|" and depth == 0:
            return None
    m = re.match(r"\\b((?:\\[^A-Za-z0-9]|[A-Za-z0-9])+)", rx.pattern)
    if not m:
        return None
    chars = re.findall(r"\\.|.", m.group(1))
    if rx.pattern[m.end():m.end() + 1] in ("?", "*", "{"):   # the last char is optional
        chars = chars[:-1]
    return "".join(c[-1] for c in chars).lower() or None


def satisfies(metadata: dict, exclude: dict, include: dict) -> bool:
    """Whether a stored record passes the guardrail's filters, with the same scoping as to_where:
    exclusions on shared fields and source filters apply to every record, the rest to Jira only."""
    def stored(fld):
        return set(metadata.get(LIST_FIELDS[fld], ())) if fld in LIST_FIELDS else {metadata.get(fld)}

    jira = metadata.get("source") == "jira"
    for fld, vals in exclude.items():
        if (fld in SHARED_EXCLUDE or jira) and stored(fld) & set(vals):
            return False
    for fld, vals in include.items():
        if (fld in SHARED_INCLUDE or jira) and not stored(fld) & set(vals):
            return False
    return True


if __name__ == "__main__":
    import sys
    g = Guardrail.from_vocab("vocab.json")
    q = " ".join(sys.argv[1:]) or "Show P0 incidents in us-east, excluding BrightCart and NimbleDocs"
    r = g.process(q)
    print(json.dumps(r.__dict__, indent=2))
