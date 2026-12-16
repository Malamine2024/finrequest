"""Tests de finrequest.snowflake_io, sans connexion à Snowflake."""

import base64

import numpy as np
import pandas as pd
import pytest

from finrequest import snowflake_io as sio

PASS = "une phrase de passe assez longue"


@pytest.fixture(scope="module")
def keypair():
    return sio.generate_keypair(PASS)


# --------------------------------------------------------------------------- clés


def test_private_key_is_encrypted_pkcs8(keypair):
    private_pem, _ = keypair
    assert private_pem.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----")


def test_private_key_reloads_with_passphrase_and_matches_public(keypair):
    from cryptography.hazmat.primitives import serialization

    private_pem, public_pem = keypair
    key = serialization.load_pem_private_key(private_pem, password=PASS.encode())
    again = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert again == public_pem


def test_private_key_refuses_wrong_passphrase(keypair):
    from cryptography.hazmat.primitives import serialization

    with pytest.raises(ValueError):
        serialization.load_pem_private_key(keypair[0], password=b"mauvaise phrase de passe")


def test_short_passphrase_rejected():
    with pytest.raises(ValueError, match="12 caractères"):
        sio.generate_keypair("court")


def test_public_key_body_is_one_line_without_headers(keypair):
    body = sio.public_key_body(keypair[1])
    assert "BEGIN" not in body and "END" not in body and "\n" not in body
    base64.b64decode(body, validate=True)


def test_fingerprint_format(keypair):
    fp = sio.public_key_fingerprint(keypair[1])
    assert fp.startswith("SHA256:")
    assert len(base64.b64decode(fp.removeprefix("SHA256:"))) == 32


# --------------------------------------------------------------------------- configuration


def test_template_is_valid_toml_with_placeholder(tmp_path):
    import tomllib

    key = tmp_path / "k.p8"
    conf = tomllib.loads(sio.connections_template(key))["finrequest"]
    assert conf["account"] == sio.ACCOUNT_PLACEHOLDER
    assert conf["user"] == "FINREQUEST_SVC"
    assert conf["private_key_file"] == key.as_posix()


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("myorg-myaccount", "myorg-myaccount"),
        (" MYORG-MYACCOUNT ", "MYORG-MYACCOUNT"),
        ("https://myorg-myaccount.snowflakecomputing.com", "myorg-myaccount"),
        ("xy12345.canada-central.azure", "xy12345.canada-central.azure"),
    ],
)
def test_validate_account_accepts(raw, expected):
    assert sio.validate_account(raw) == expected


@pytest.mark.parametrize("raw", ["", "A_REMPLIR", "myaccount", "my org-acc", "org/acc"])
def test_validate_account_rejects(raw):
    with pytest.raises(sio.ConfigError):
        sio.validate_account(raw)


def _write_conf(tmp_path, account="myorg-myaccount", key_exists=True, drop=None):
    key = tmp_path / "k.p8"
    if key_exists:
        key.write_bytes(b"x")
    text = sio.connections_template(key).replace(sio.ACCOUNT_PLACEHOLDER, account)
    if drop:
        text = "\n".join(line for line in text.splitlines() if not line.startswith(drop))
    path = tmp_path / "connections.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_connection_ok(tmp_path):
    conf = sio.load_connection(path=_write_conf(tmp_path))
    assert conf["account"] == "myorg-myaccount"
    assert conf["role"] == "FINREQUEST_ROLE"


def test_load_connection_missing_file(tmp_path):
    with pytest.raises(sio.ConfigError, match="snowflake_keypair"):
        sio.load_connection(path=tmp_path / "absent.toml")


def test_load_connection_placeholder_account(tmp_path):
    with pytest.raises(sio.ConfigError, match="account"):
        sio.load_connection(path=_write_conf(tmp_path, account=sio.ACCOUNT_PLACEHOLDER))


def test_load_connection_missing_key(tmp_path):
    with pytest.raises(sio.ConfigError, match="warehouse"):
        sio.load_connection(path=_write_conf(tmp_path, drop="warehouse"))


def test_load_connection_key_file_absent(tmp_path):
    with pytest.raises(sio.ConfigError, match="Clé privée"):
        sio.load_connection(path=_write_conf(tmp_path, key_exists=False))


def test_load_connection_wrong_section(tmp_path):
    with pytest.raises(sio.ConfigError, match="Section"):
        sio.load_connection(name="autre", path=_write_conf(tmp_path))


def test_passphrase_from_env(monkeypatch):
    monkeypatch.setenv(sio.PASSPHRASE_ENV, "secret")
    assert sio.get_passphrase(interactive=False) == "secret"


def test_passphrase_missing_non_interactive(monkeypatch):
    monkeypatch.delenv(sio.PASSPHRASE_ENV, raising=False)
    with pytest.raises(sio.ConfigError, match=sio.PASSPHRASE_ENV):
        sio.get_passphrase(interactive=False)


# --------------------------------------------------------------------------- chargement


def _counts():
    return pd.DataFrame(
        {
            "table": [f"s.{t}" for t in [*sio.DEFAULT_TABLES, "xbrl_facts", "filing_chunks", "x"]],
            "dossier": [*sio.DEFAULT_TABLES, "xbrl_facts", "filing_chunks", "ingestion_log"],
            "lignes": [1, 2, 3, 4, 5, 6, 7, -1],
            "statut": ["ok"] * 7 + ["AnalysisException"],
        }
    )


def test_read_counts_keeps_only_ok(tmp_path):
    _counts().to_csv(tmp_path / "comptes.csv", index=False)
    counts = sio.read_counts(tmp_path)
    assert "ingestion_log" not in set(counts["dossier"])
    assert len(counts) == 7


def test_read_counts_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        sio.read_counts(tmp_path)


def test_tables_default_and_all():
    counts = _counts()[lambda d: d.statut == "ok"]
    assert sio.tables_to_load(counts) == list(sio.DEFAULT_TABLES)
    every = sio.tables_to_load(counts, all_tables=True)
    assert "xbrl_facts" in every and "filing_chunks" not in every


def test_tables_default_missing_raises():
    counts = _counts()[lambda d: (d.statut == "ok") & (d.dossier != "agent_evaluation")]
    with pytest.raises(ValueError, match="agent_evaluation"):
        sio.tables_to_load(counts)


def test_prepare_frame_uppercases_and_serializes_nested():
    df = pd.DataFrame(
        {
            "ticker": ["JPM", "BAC"],
            "value": [1.5, None],
            "tags": [np.array(["a", "b"]), None],
            "meta": [{"k": 1}, {"k": "é"}],
        }
    )
    out = sio.prepare_frame(df)
    assert list(out.columns) == ["TICKER", "VALUE", "TAGS", "META"]
    assert out.loc[0, "TAGS"] == '["a", "b"]'
    assert pd.isna(out.loc[1, "TAGS"])
    assert out.loc[1, "META"] == '{"k": "é"}'
    assert out.loc[0, "TICKER"] == "JPM"
    assert list(df.columns) == ["ticker", "value", "tags", "meta"]  # l'original n'est pas modifié


# --------------------------------------------------------------------------- profil dbt


def test_dbt_profile_yaml(tmp_path):
    import yaml

    conf = sio.load_connection(path=_write_conf(tmp_path))
    profile = yaml.safe_load(sio.dbt_profile_yaml(conf))
    out = profile["finrequest"]["outputs"]["snowflake"]
    assert profile["finrequest"]["target"] == "snowflake"
    assert out["type"] == "snowflake"
    assert out["account"] == "myorg-myaccount"
    assert out["user"] == "FINREQUEST_SVC"
    assert out["private_key_path"] == (tmp_path / "k.p8").as_posix()
    assert out["private_key_passphrase"] == "{{ env_var('PRIVATE_KEY_PASSPHRASE') }}"
    assert "secret" not in sio.dbt_profile_yaml(conf)
