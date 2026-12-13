import json
import sys
from unittest.mock import Mock

import pytest

from app.core.config import Settings
from app.repositories import persistence
from app.repositories.users import get_user
from app.utils import resilience


def test_storage_plan_is_read_only(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "unused"
    monkeypatch.setenv("PERSISTENCE_ROOT", str(root))
    monkeypatch.setenv("USER_DATABASE_PATH", "accounts/users.db")
    monkeypatch.setattr(sys, "argv", ["resilience", "storage-plan"])
    resilience.main()
    plan = json.loads(capsys.readouterr().out)
    assert plan["sqlite"]["users"] == str(root / "accounts/users.db")
    assert plan["files"]["reports"] == str(root / "automation-reports")
    assert not plan["automated_backups"]
    assert not root.exists()


def test_storage_root_is_optional(tmp_path):
    settings = Settings(persistence_root=None, user_database_path="users.db")
    assert str(settings.user_database_path) == "users.db"
    settings = Settings(
        persistence_root=tmp_path / "volume",
        user_database_path=tmp_path / "users.db",
        accepted_output_directory="accepted",
    )
    assert settings.user_database_path == tmp_path / "users.db"
    assert settings.accepted_output_directory == tmp_path / "volume/accepted"
    with pytest.raises(ValueError, match="absolute"):
        Settings(persistence_root="relative")
    with pytest.raises(ValueError, match="traverse"):
        Settings(persistence_root=tmp_path, user_database_path="../users.db")


def test_managed_accounts_can_use_another_provider(tmp_path, monkeypatch):
    provider = Mock(spec=persistence.LocalPersistence)
    monkeypatch.setattr(persistence, "provider", provider)
    settings = Settings(user_database_path=tmp_path / "users.db")
    provider.accounts.return_value.get.return_value = {"username": "sample"}
    assert get_user(settings, "sample") == {"username": "sample"}
    provider.accounts.assert_called_once_with(settings)
    assert not settings.user_database_path.exists()


def test_recovery_drill_is_isolated(tmp_path):
    settings = Settings(persistence_root=tmp_path, user_database_path="state/users.db")
    accounts = persistence.provider.accounts(settings)
    accounts.create("sample", "Sample", "User", "test-hash", "functional_tester", True)
    recovery = persistence.provider.recovery()
    recovery.backup_database(settings.user_database_path, tmp_path / "bundle")
    accounts.delete("sample")
    recovery.restore_database(tmp_path / "bundle", tmp_path / "drill")
    drill = settings.model_copy(update={"user_database_path": tmp_path / "drill/database.sqlite3"})
    assert get_user(drill, "sample")["username"] == "sample"
    assert get_user(settings, "sample") is None
