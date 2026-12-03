"""Fast-path data collection: run tracking and measurements."""

from .collector import ACCEPTED_TYPES, CollectionError, Collector, IngestReport, record_key

__version__ = "0.1.0"

__all__ = ["ACCEPTED_TYPES", "CollectionError", "Collector", "IngestReport", "record_key"]
