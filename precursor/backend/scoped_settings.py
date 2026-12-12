"""``Settings`` read from a given environment rather than ``os.environ``.

What lets a process running as a named instance read ``default``'s settings
without lifting its own variables from ``os.environ`` (``instances.py``): a
child process another thread spawned meanwhile would inherit the hole and open
``default``'s data. The given environment also resolves the ``${VAR}``
references in the ``.env``, which python-dotenv would read from ``os.environ``.

The environment travels in a context variable, so concurrent reads in other
threads keep seeing ``os.environ``. The two sources override pydantic-settings'
loaders (``_load_env_vars``, ``_read_env_file``); ``tests/test_instance_supervisor.py``
fails if a release changes them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from contextvars import ContextVar
from pathlib import Path
from typing import Any, cast

from dotenv import dotenv_values
from dotenv.variables import parse_variables
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
)
from pydantic_settings.sources.utils import parse_env_vars

from precursor.backend.config import Settings

_ENVIRON: ContextVar[Mapping[str, str] | None] = ContextVar(
    "precursor_scoped_environ", default=None
)


def _environ() -> Mapping[str, str]:
    environ = _ENVIRON.get()
    return os.environ if environ is None else environ


def read_dotenv(
    path: Path, environ: Mapping[str, str], encoding: str = "utf-8"
) -> dict[str, str | None]:
    """A ``.env``'s values, ``${VAR}`` resolved against ``environ`` then the
    file's earlier lines, as python-dotenv does against ``os.environ``."""
    resolved: dict[str, str | None] = {}
    for name, value in dotenv_values(path, interpolate=False, encoding=encoding).items():
        if value is None:
            resolved[name] = None
            continue
        env: dict[str, str | None] = {**environ, **resolved}
        resolved[name] = "".join(atom.resolve(env) for atom in parse_variables(value))
    return resolved


class _EnvSource(EnvSettingsSource):
    def _load_env_vars(self) -> Mapping[str, str | None]:
        return parse_env_vars(
            _environ(), self.case_sensitive, self.env_ignore_empty, self.env_parse_none_str
        )


class _DotEnvSource(DotEnvSettingsSource):
    def _read_env_file(self, file_path: Path) -> Mapping[str, str | None]:
        values = read_dotenv(file_path, _environ(), self.env_file_encoding or "utf-8")
        return parse_env_vars(
            values, self.case_sensitive, self.env_ignore_empty, self.env_parse_none_str
        )


class _ScopedSettings(Settings):
    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        dotenv = cast(DotEnvSettingsSource, dotenv_settings)
        return (
            init_settings,
            _EnvSource(settings_cls),
            _DotEnvSource(
                settings_cls, env_file=dotenv.env_file, env_file_encoding=dotenv.env_file_encoding
            ),
            file_secret_settings,
        )


def settings_in(environ: Mapping[str, str], **kwargs: Any) -> Settings:
    """``Settings(**kwargs)`` as a process with ``environ`` would read them."""
    token = _ENVIRON.set(environ)
    try:
        return _ScopedSettings(**kwargs)
    finally:
        _ENVIRON.reset(token)
