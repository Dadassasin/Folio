# Объединяет конфигурацию, базу данных и хранилище в набор зависимостей.
"""Именованные зависимости сервиса; поддержка прежнего кортежа на границах API."""
from __future__ import annotations
from typing import NamedTuple, TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config
    from .stores import SQLiteStore, YDBStore
    from .artifacts import LocalArtifacts, S3Artifacts
    from .ai import AIDescriber


class Dependencies(NamedTuple):
    config: Config
    store: SQLiteStore | YDBStore
    artifacts: LocalArtifacts | S3Artifacts
    ai: AIDescriber


def as_dependencies(value) -> Dependencies:
    return value if isinstance(value, Dependencies) else Dependencies(*value)
