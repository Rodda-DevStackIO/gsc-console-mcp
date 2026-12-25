"""Tests for gsc_console_mcp.auth — env flags, write gates, service-account loading."""

import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from gsc_console_mcp import auth

READONLY_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
WRITE_SCOPE = "https://www.googleapis.com/auth/webmasters"


@pytest.mark.parametrize("content", ["null", "[]", "{}", "{"])
def test_malformed_key_is_config_error(tmp_path, content):
    key = tmp_path / "invalid.json"
    key.write_text(content, encoding="utf-8")
    with pytest.raises(auth.AuthConfigError, match="service-account"):
        auth.load_credentials(str(key), write=False)


def test_directory_instead_of_key_is_config_error(tmp_path):
    with pytest.raises(auth.AuthConfigError, match="service-account"):
        auth.load_credentials(str(tmp_path), write=False)


def _sa_info() -> dict:
    """Build a synthetic service-account JSON dict with a throwaway RSA key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return {
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "abc123",
        "private_key": pem,
        "client_email": "test-sa@test-project.iam.gserviceaccount.com",
        "client_id": "000000000000000000000",
        "token_uri": "https://oauth2.googleapis.com/token",
    }


@pytest.fixture()
def sa_file(tmp_path):
    path = tmp_path / "sa.json"
    path.write_text(json.dumps(_sa_info()))
    return str(path)


class TestEnvFlag:
    def test_truthy_spellings(self, monkeypatch):
        for value in ("1", "true", "TRUE", "True"):
            monkeypatch.setenv("GSC_ALLOW_WRITE", value)
            assert auth.env_flag("GSC_ALLOW_WRITE") is True, value

    def test_falsy_spellings(self, monkeypatch):
        for value in ("", "0", "false", "yes", "maybe"):
            monkeypatch.setenv("GSC_ALLOW_WRITE", value)
            assert auth.env_flag("GSC_ALLOW_WRITE") is False, value

    def test_unset_is_false(self, monkeypatch):
        monkeypatch.delenv("GSC_ALLOW_WRITE", raising=False)
        assert auth.env_flag("GSC_ALLOW_WRITE") is False


class TestRequireWrite:
    def test_refuses_without_write_flag(self, monkeypatch):
        monkeypatch.delenv("GSC_ALLOW_WRITE", raising=False)
        with pytest.raises(auth.WriteGateError) as excinfo:
            auth.require_write()
        assert "GSC_ALLOW_WRITE" in str(excinfo.value)

    def test_passes_with_write_flag(self, monkeypatch):
        monkeypatch.setenv("GSC_ALLOW_WRITE", "1")
        auth.require_write()  # must not raise

    def test_destructive_needs_second_flag_even_with_write_flag(self, monkeypatch):
        monkeypatch.setenv("GSC_ALLOW_WRITE", "1")
        monkeypatch.delenv("GSC_ALLOW_DESTRUCTIVE", raising=False)
        with pytest.raises(auth.WriteGateError) as excinfo:
            auth.require_write(destructive=True)
        assert "GSC_ALLOW_DESTRUCTIVE" in str(excinfo.value)

    def test_destructive_passes_with_both_flags(self, monkeypatch):
        monkeypatch.setenv("GSC_ALLOW_WRITE", "1")
        monkeypatch.setenv("GSC_ALLOW_DESTRUCTIVE", "true")
        auth.require_write(destructive=True)


class TestLoadCredentials:
    def test_readonly_scopes(self, sa_file, monkeypatch):
        creds = auth.load_credentials(sa_file, write=False)
        assert READONLY_SCOPE in creds.scopes

    def test_write_scopes(self, sa_file, monkeypatch):
        creds = auth.load_credentials(sa_file, write=True)
        assert WRITE_SCOPE in creds.scopes

    def test_falls_back_to_env_path(self, sa_file, monkeypatch):
        monkeypatch.setenv("GSC_CREDENTIALS_PATH", sa_file)
        creds = auth.load_credentials(None, write=False)
        assert READONLY_SCOPE in creds.scopes

    def test_missing_path_raises_with_fix_it_message(self, tmp_path, monkeypatch):
        monkeypatch.delenv("GSC_CREDENTIALS_PATH", raising=False)
        with pytest.raises(auth.AuthConfigError) as excinfo:
            auth.load_credentials(None, write=False)
        assert "GSC_CREDENTIALS_PATH" in str(excinfo.value)

    def test_missing_env_path_raises(self, tmp_path, monkeypatch):
        monkeypatch.delenv("GSC_CREDENTIALS_PATH", raising=False)
        with pytest.raises(auth.AuthConfigError):
            auth.load_credentials(str(tmp_path / "nope.json"), write=False)
