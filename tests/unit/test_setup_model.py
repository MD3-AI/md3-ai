import subprocess
from unittest.mock import Mock

import pytest

import setup_env


@pytest.mark.parametrize("present", [True, False])
def test_install_once(monkeypatch, present):
    monkeypatch.setattr(setup_env.shutil, "which", lambda _: "ollama")
    model = "qwen3:8b 123 5.2 GB"
    listing = Mock(side_effect=[model if present else "qwen3:8b-other", model])
    monkeypatch.setattr(subprocess, "check_output", listing)
    pull = Mock()
    monkeypatch.setattr(subprocess, "check_call", pull)
    assert setup_env.setup_model()
    if present:
        pull.assert_not_called()
    else:
        assert pull.call_args.args[0] == ["ollama", "pull", "qwen3:8b"]
        assert pull.call_args.kwargs["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"


def test_model_unavailable(monkeypatch):
    monkeypatch.setattr(setup_env.shutil, "which", lambda _: None)
    assert not setup_env.setup_model()
    monkeypatch.setattr(setup_env.shutil, "which", lambda _: "ollama")
    monkeypatch.setattr(subprocess, "check_output", Mock(side_effect=OSError()))
    assert not setup_env.setup_model()
