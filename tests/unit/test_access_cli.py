import json

import pytest

from app.auth.manage_access import main


@pytest.fixture
def cli_settings(monkeypatch, auth_settings):
    monkeypatch.setattr("app.auth.manage_access.Settings", lambda: auth_settings)


def test_preview_never_connects_to_database(cli_settings, monkeypatch, capsys):
    def forbidden(settings):
        raise AssertionError("preview must not connect")

    monkeypatch.setattr("app.auth.manage_access.make_engine", forbidden)
    assert (
        main(
            [
                "--subject",
                "auth0|demo",
                "--tenant-id",
                "00000000-0000-0000-0000-000000000001",
                "--role",
                "support",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["mode"] == "preview_not_database_validated"


def test_customer_grant_requires_customer_id(cli_settings, capsys):
    assert (
        main(
            [
                "--subject",
                "auth0|demo",
                "--tenant-id",
                "00000000-0000-0000-0000-000000000001",
                "--role",
                "customer",
            ]
        )
        == 2
    )
    assert "Invalid" in capsys.readouterr().err


def test_configuration_error_is_redacted(monkeypatch, capsys):
    def unavailable():
        raise OSError("private configuration")

    monkeypatch.setattr("app.auth.manage_access.Settings", unavailable)
    assert (
        main(
            [
                "--subject",
                "auth0|demo",
                "--tenant-id",
                "00000000-0000-0000-0000-000000000001",
                "--role",
                "support",
            ]
        )
        == 2
    )
    assert "private" not in capsys.readouterr().err
