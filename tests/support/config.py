"""Test utilities for changing Semaphore's configuration."""

import pytest

from semaphore.config import Config, config

__all__ = ["reload_config"]


def reload_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rebuild the global configuration from the current environment.

    Modules hold references to the global ``config`` object, so its settings
    are replaced in place rather than replacing the object. The monkeypatch
    fixture restores the original settings after the test.

    Parameters
    ----------
    monkeypatch
        The pytest monkeypatch fixture of the test.
    """
    new_config = Config()
    for name in Config.model_fields:
        monkeypatch.setattr(config, name, getattr(new_config, name))

    # Pydantic keeps private attributes in ``__pydantic_private__`` rather
    # than in the instance ``__dict__``. Since pytest 9.2, monkeypatch looks
    # for the value to restore in the instance ``__dict__``, so patching a
    # private attribute by name deletes it when the test ends. Replace the
    # whole private attribute store instead.
    monkeypatch.setattr(
        config, "__pydantic_private__", new_config.__pydantic_private__
    )
