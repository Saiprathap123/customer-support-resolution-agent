import json

import pytest

from scripts import smoke_trace


def test_preview_never_reads_credentials(monkeypatch, capsys):
    monkeypatch.setattr(smoke_trace, "get_settings", lambda: pytest.fail("Preview loaded settings"))
    assert smoke_trace.main([]) == 0
    assert json.loads(capsys.readouterr().out)["network_calls"] == 0
