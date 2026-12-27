"""A normalized profile stored as JSON (`models.AlldayPair.baseline`)."""
from __future__ import annotations

from typing import Union

from pydantic import TypeAdapter
from sqlalchemy.types import JSON, TypeDecorator

#: A normalized profile: one flat dict of settings per pipe.
Pipes = list[dict[str, Union[bool, int, float, str, None]]]
_Pipes = TypeAdapter(Pipes)


class PipesJSON(TypeDecorator):
    """Stores a normalized profile (one flat dict per pipe) and parses it on every read."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else _Pipes.validate_python(value)

    def process_result_value(self, value, dialect):
        return None if value is None else _Pipes.validate_python(value)
