import argparse
import os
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


def build_retrieval_tool(collection, where, retrieval_query=None):
    # The guardrail's cleaned query seeds the first search only; later calls use
    # the model's own query so it can refine instead of re-fetching the same tickets.
    pending_query = [retrieval_query] if retrieval_query is not None else []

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
        query_text = pending_query.pop() if pending_query else search_query
        results = collection.query(
            query_texts=[query_text],
            n_results=min(3, collection.count()),
            where=where,
        )
        documents = results["documents"][0]
        if not documents:
            return "No documents found matching these constraints."
        return "\n\n---\n\n".join(
            format_ticket(document, metadata)
            for document, metadata in zip(documents, results["metadatas"][0])
        )

    return retrieve_jira_tickets


def load_ticket_collection():
    client = chromadb.PersistentClient(path=str(ROOT / "chroma_db"))
    collection = client.get_collection(name=COLLECTION_NAME)
    if not collection.count():
        raise RuntimeError(f"The {COLLECTION_NAME} ChromaDB collection is empty.")
    return collection


def build_agent(collection, where, model, retrieval_query=None):
    retrieval_tool = build_retrieval_tool(collection, where, retrieval_query)
    agent = ToolCallingAgent(tools=[retrieval_tool], model=model)
    agent.prompt_templates["system_prompt"] = SYSTEM_PROMPT
    return agent


def run_without_guardrail(collection, prompt, model):
    agent = build_agent(collection, None, model)
    return agent.run(prompt)


def run_with_guardrail(collection, result, model):
    agent = build_agent(collection, result.where, model, result.clean_query)
    return agent.run(result.query)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Ask questions about Jira tickets with the metadata guardrail."
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="run the prompt once without guardrail filtering and once with it",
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
    model = LiteLLMModel(
        model_id=MODEL_ID,
        api_key=os.environ.get("GEMINI_API_KEY"),
    )

    if args.compare:
        baseline_response = run_without_guardrail(collection, user_prompt, model)
        print("\n[WITHOUT GUARDRAIL]\n", baseline_response)

        print(f"\n[GUARDRAIL] Exclusions: {result.exclude}")
        print(f"[GUARDRAIL] Inclusions: {result.include}")
        print(*describe(result), sep="\n")
        guarded_response = run_with_guardrail(collection, result, model)
        print("\n[WITH GUARDRAIL]\n", guarded_response)
        return

    print(f"\n[GUARDRAIL] Exclusions: {result.exclude}")
    print(f"[GUARDRAIL] Inclusions: {result.include}")
    print(*describe(result), sep="\n")
    response = run_with_guardrail(collection, result, model)
    print("\nFinal Answer:\n", response)


if __name__ == "__main__":
    main()
