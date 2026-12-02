"""Change management: propose, decide, apply and record every change."""

from .log import STANDING_KIND, ChangeError, ChangeLog, standing_target

__version__ = "0.1.0"

__all__ = ["STANDING_KIND", "ChangeError", "ChangeLog", "standing_target"]
