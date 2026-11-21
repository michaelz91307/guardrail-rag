"""Preview a few Jira JSON tickets without running ingestion."""

import argparse
import json
from pathlib import Path


DEFAULT_JIRA_DIR = (
    Path(__file__).resolve().parent
    / "EnterpriseRAG-Bench"
    / "generated_data"
    / "sources"
    / "jira"
)
DEFAULT_DB_DIR = Path(__file__).resolve().parent / "chroma_db"


def preview_text(value, limit):
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[:limit].rstrip() + "..."
    return text or "(none)"


def main():
    parser = argparse.ArgumentParser(
        description="Preview Jira ticket files or metadata stored in ChromaDB."
    )
    parser.add_argument(
        "--metadata",
        action="store_true",
        help="Show the actual metadata stored in ChromaDB instead of raw ticket fields",
    )
    parser.add_argument(
        "--jira",
        type=Path,
        default=DEFAULT_JIRA_DIR,
        help=f"Jira JSON folder (default: {DEFAULT_JIRA_DIR})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_DIR,
        help=f"ChromaDB directory for --metadata (default: {DEFAULT_DB_DIR})",
    )
    parser.add_argument(
        "--collection",
        default="enterprise_docs_v1",
        help="ChromaDB collection for --metadata (default: enterprise_docs_v1, one record per chunk)",
    )
    parser.add_argument(
        "--offset",
        type=int,
        default=0,
        help="Number of records to skip in --metadata mode",
    )
    parser.add_argument("--limit", type=int, default=3, help="Number of tickets to show")
    parser.add_argument(
        "--description-chars",
        type=int,
        default=500,
        help="Maximum description characters to show per ticket",
    )
    args = parser.parse_args()

    if args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.offset < 0:
        parser.error("--offset cannot be negative")
    if args.description_chars < 1:
        parser.error("--description-chars must be at least 1")

    if args.metadata:
        if not args.db.is_dir():
            parser.error(f"ChromaDB directory does not exist: {args.db}")

        import chromadb

        client = chromadb.PersistentClient(path=str(args.db))
        collection_names = {collection.name for collection in client.list_collections()}
        if args.collection not in collection_names:
            parser.error(
                f"Collection {args.collection!r} was not found in {args.db}. "
                f"Available collections: {', '.join(sorted(collection_names)) or '(none)'}"
            )

        collection = client.get_collection(name=args.collection)
        records = collection.get(
            limit=args.limit,
            offset=args.offset,
            include=["metadatas"],
        )
        if not records["ids"]:
            print("No records found at that offset.")
            return

        for record_id, metadata in zip(records["ids"], records["metadatas"]):
            print(f"\n--- ChromaDB record: {record_id} ---")
            print(json.dumps(metadata or {}, indent=2, ensure_ascii=False, sort_keys=True))
        return

    if not args.jira.is_dir():
        parser.error(f"Jira folder does not exist: {args.jira}")

    ticket_files = sorted(args.jira.rglob("*.json"))[: args.limit]
    if not ticket_files:
        parser.error(f"No .json ticket files found under: {args.jira}")

    for path in ticket_files:
        with path.open(encoding="utf-8") as file:
            ticket = json.load(file)
        if not isinstance(ticket, dict):
            raise ValueError(f"Expected a JSON object in {path}")

        comments = ticket.get("comments") or []
        print(f"\n--- {path.name} ---")
        print(f"Key:        {ticket.get('key', '(missing)')}")
        print(f"Summary:    {ticket.get('summary', '(missing)')}")
        print(f"Status:     {ticket.get('status', '(missing)')}")
        print(f"Priority:   {ticket.get('priority', '(missing)')}")
        print(f"Components: {', '.join(map(str, ticket.get('components') or [])) or '(none)'}")
        print(
            "Regions:     "
            f"{', '.join(map(str, ticket.get('affected_regions') or [])) or '(not specified)'}"
        )
        print(
            "Environment: "
            f"{', '.join(map(str, ticket.get('environment') or [])) or '(not specified)'}"
        )
        print(f"Description: {preview_text(ticket.get('description'), args.description_chars)}")
        print(f"Comments:   {len(comments) if isinstance(comments, list) else '(unexpected format)'}")
        if isinstance(comments, list) and comments:
            print(f"First comment: {preview_text(comments[0], args.description_chars)}")


if __name__ == "__main__":
    main()
