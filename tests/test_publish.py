"""Publishing: the server's key is trusted once and then held to, and the manifest moved house."""
import json

import paramiko
import pytest

import publish


@pytest.fixture
def known_hosts(tmp_path, monkeypatch):
    f = tmp_path / ".known_hosts"
    monkeypatch.setattr(publish, "KNOWN_HOSTS", f)
    return f


def test_a_new_server_key_is_trusted_once_and_remembered(known_hosts):
    client = paramiko.SSHClient()
    key = paramiko.ECDSAKey.generate()
    publish.host_key_policy(ask=False).missing_host_key(client, "sftp.example.com", key)
    saved = paramiko.HostKeys(str(known_hosts))
    assert saved.lookup("sftp.example.com")[key.get_name()] == key


def test_an_untrusted_key_is_refused_when_asked(known_hosts, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    with pytest.raises(paramiko.SSHException):
        publish.host_key_policy(ask=True).missing_host_key(paramiko.SSHClient(), "h", paramiko.ECDSAKey.generate())
    assert not known_hosts.exists()


def test_fingerprint_looks_like_ssh_keygen():
    fp = publish.fingerprint(paramiko.ECDSAKey.generate())
    assert fp.startswith("SHA256:") and not fp.endswith("=")


def test_the_old_manifest_is_carried_over(home, monkeypatch, tmp_path):
    old = tmp_path / ".published.json"
    old.write_text(json.dumps({"version": 2, "targets": {"h:/p": {"index.html": "abc"}}}), encoding="utf-8")
    monkeypatch.setattr(publish, "OLD_MANIFEST", old)
    monkeypatch.setattr(publish, "MANIFEST", home / "lectures" / ".published.json")
    assert publish.load_manifest()["targets"]["h:/p"]["index.html"] == "abc"
    assert (home / "lectures" / ".published.json").exists()


def test_private_and_dot_files_are_never_uploaded(home, monkeypatch):
    out = home / "lectures"
    monkeypatch.setattr(publish, "LECTURES", out)
    for name in ("index.html", "a.html", ".published.json", "a.json"):
        (out / name).write_text("x", encoding="utf-8")
    (out / "courses").mkdir()
    (out / "courses" / "C.json").write_text("{}", encoding="utf-8")
    (out / ".regen").mkdir()
    (out / ".regen" / "a.html").write_text("x", encoding="utf-8")
    sent = [rel for rel, _ in publish.local_files(with_json=True)]
    assert sent == ["a.html", "a.json", "index.html"]
