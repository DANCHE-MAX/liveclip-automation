"""Unified entry point; compatibility helpers remain importable without execution."""
from .legacy_cli import valid_source_duration, upload_completed_review
from .project_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
