"""Base class and helpers shared by every record.

A record is a frozen dataclass that validates itself on creation and converts
to and from plain JSON-compatible dictionaries. Records carry data between
modules; they hold no behaviour beyond validation and small read-only helpers.
"""

from __future__ import annotations

import dataclasses
import math
import types
import typing
from datetime import datetime, timezone
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

#: Version of the record layout. Bump when a field is renamed, removed or
#: changes meaning. Adding an optional field does not need a bump.
SCHEMA_VERSION = 1


class ContractError(ValueError):
    """A record was built with values that break its contract."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError(message)


def require_id(value: Any, field: str) -> None:
    require(isinstance(value, str) and value != "" and value.strip() == value,
            f"{field} must be a non-empty string without surrounding spaces, got {value!r}")


def utc(value: datetime, field: str) -> datetime:
    """Return ``value`` in UTC. Naive datetimes are refused, never guessed."""
    require(isinstance(value, datetime), f"{field} must be a datetime, got {value!r}")
    require(value.tzinfo is not None and value.utcoffset() is not None,
            f"{field} must carry a timezone; naive datetimes are refused")
    return value.astimezone(timezone.utc)


def frozen_map(value: Mapping, field: str, value_type: type = str) -> Mapping:
    """Copy a mapping into a read-only one, checking keys and value types.

    With ``value_type=float`` the values must be finite numbers and are stored
    as floats.
    """
    require(isinstance(value, Mapping), f"{field} must be a mapping, got {type(value).__name__}")
    out = {}
    for k, v in value.items():
        require_id(k, f"{field} key")
        if value_type is float:
            require(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(v),
                    f"{field}[{k!r}] must be a finite number, got {v!r}")
            v = float(v)
        else:
            require(isinstance(v, value_type),
                    f"{field}[{k!r}] must be a {value_type.__name__}, got {v!r}")
        out[k] = v
    return MappingProxyType(out)


def _encode(value: Any) -> Any:
    if isinstance(value, Record):
        return value.to_dict(with_schema=False)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {k: _encode(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_encode(v) for v in value]
    return value


def _decode(tp: Any, value: Any) -> Any:
    origin = typing.get_origin(tp)
    if origin is typing.Union or origin is types.UnionType:
        if value is None:
            return None
        inner = [a for a in typing.get_args(tp) if a is not type(None)]
        return _decode(inner[0], value) if len(inner) == 1 else value
    if origin is tuple:
        item = typing.get_args(tp)[0]
        return tuple(_decode(item, v) for v in value)
    if isinstance(tp, type):
        if issubclass(tp, Record):
            return tp.from_dict(value)
        if issubclass(tp, datetime):
            return datetime.fromisoformat(value) if isinstance(value, str) else value
        if issubclass(tp, Enum):
            return tp(value)
    return value


@dataclasses.dataclass(frozen=True)
class Record:
    """Base for all shared records."""

    def _set(self, name: str, value: Any) -> None:
        """Normalise a field inside ``__post_init__`` of a frozen dataclass."""
        object.__setattr__(self, name, value)

    def to_dict(self, *, with_schema: bool = True) -> dict:
        """Plain dictionary that ``json.dumps`` accepts."""
        out = {f.name: _encode(getattr(self, f.name)) for f in dataclasses.fields(self)}
        if with_schema:
            out = {"record": type(self).__name__, "schema_version": SCHEMA_VERSION, **out}
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]):
        """Rebuild a record from :meth:`to_dict` output. Unknown keys are refused."""
        data = dict(data)
        name = data.pop("record", cls.__name__)
        require(name == cls.__name__, f"expected a {cls.__name__} record, got {name!r}")
        version = data.pop("schema_version", SCHEMA_VERSION)
        require(version == SCHEMA_VERSION,
                f"{cls.__name__}: schema version {version} is not supported "
                f"(this package reads version {SCHEMA_VERSION})")
        hints = typing.get_type_hints(cls)
        names = {f.name for f in dataclasses.fields(cls)}
        unknown = sorted(set(data) - names)
        require(not unknown, f"{cls.__name__}: unknown fields {unknown}")
        return cls(**{k: _decode(hints[k], v) for k, v in data.items()})
