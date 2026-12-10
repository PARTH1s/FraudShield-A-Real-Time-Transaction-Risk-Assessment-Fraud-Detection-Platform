import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Simple structured-ish logging to stdout (Docker collects stdout)."""
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
        force=True,
    )
