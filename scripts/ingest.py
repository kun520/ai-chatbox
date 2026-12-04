"""Ingest .txt/.md/.pdf files into the company-scoped knowledge base."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import settings
from core.ingestion import ingest_files


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest documents into the knowledge base for one company.")
    parser.add_argument("paths", nargs="+", type=Path, help="Files to ingest (.txt/.md/.pdf)")
    parser.add_argument("--company-code", required=True, help="Company code the documents belong to")
    args = parser.parse_args()

    documents, chunks, sources = ingest_files(args.paths, args.company_code)
    print(f"Ingested {documents} document(s), {chunks} chunk(s) from {', '.join(sources)} into collection '{settings.qdrant_collection}' for company {args.company_code}.")


if __name__ == "__main__":
    main()
