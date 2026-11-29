"""Exercise enrollment with real certificates and isolated OS/state adapters."""

import configparser
from datetime import timedelta
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import NameOID
import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "deploy/aws/roles-anywhere/setup_device.sh"
PYTHON = Path(sys.executable).resolve()


@pytest.fixture
def enrollment(tmp_path):
    script = tmp_path / "repo/deploy/aws/roles-anywhere/setup_device.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(SCRIPT, script)
    home = tmp_path / "home"
    home.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    passphrase_file = tmp_path / "test-ca-passphrase"
    passphrase_file.write_text("temporary-ca-passphrase\n")
    passphrase_file.chmod(0o600)
    env = {"HOME": str(home), "PATH": f"{binaries}:{os.environ['PATH']}",
           "AIW_RA_TEST_CA_PASSPHRASE_FILE": str(passphrase_file),
           "AIW_RA_SKIP_KEYCHAIN": "1"}
    state = home / ".config/aiw-rolesanywhere"

    def run(*args, **kwargs):
        return subprocess.run(["bash", str(script), *args], env=env,
                              capture_output=True, text=True, timeout=30, **kwargs)

    return run, env, state, binaries, script.parents[3]


def test_real_certificates_and_ca_overwrite_guard(enrollment):
    run, _, state, _, repo = enrollment
    result = run("ca")
    assert result.returncode == 0, result.stderr
    key = (state / "ca.key").read_bytes()
    with pytest.raises(TypeError):
        serialization.load_pem_private_key(key, password=None)
    private_key = serialization.load_pem_private_key(key, password=b"temporary-ca-passphrase")
    assert (state / "ca.key").stat().st_mode & 0o777 == 0o600
    ca_bytes = (state / "ca.pem").read_bytes()
    assert f"Public CA: {state / 'ca.pem'}" in result.stdout
    assert not list(repo.rglob("*.pem"))
    ca = x509.load_pem_x509_certificate(ca_bytes)
    assert private_key.public_key().public_numbers() == ca.public_key().public_numbers()
    constraints = ca.extensions.get_extension_for_class(x509.BasicConstraints)
    assert constraints.critical and constraints.value.ca
    usage = ca.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.key_cert_sign and usage.crl_sign
    assert ca.public_key().key_size == 3072
    assert ca.signature_hash_algorithm.name == "sha256"
    assert ca.not_valid_after_utc - ca.not_valid_before_utc == timedelta(days=1825)
    result = run("ca")
    assert result.returncode != 0 and "Refusing to overwrite" in result.stderr
    assert (state / "ca.key").read_bytes() == key
    result = run("device", "test")
    assert result.returncode == 0, result.stderr
    cert = x509.load_pem_x509_certificate((state / "test.pem").read_bytes())
    assert cert.version is x509.Version.v3
    assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "aiw-agent-test"
    assert not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert cert.extensions.get_extension_for_class(x509.KeyUsage).value.digital_signature
    assert cert.not_valid_after_utc - cert.not_valid_before_utc == timedelta(days=365)
    assert cert.signature_hash_algorithm.name == "sha256"
    cert.verify_directly_issued_by(ca)
    assert not list(state.glob("enroll.*"))
    assert list(state.glob("*.key")) == [state / "ca.key"]
    assert not list(repo.rglob("*.key"))


def test_device_accepts_an_existing_installation_ca(enrollment, tmp_path):
    run, _, state, _, repo = enrollment
    assert run("ca").returncode == 0
    external = tmp_path / "existing-ca"
    state.rename(external)
    state.mkdir(mode=0o700)
    for name in ("ca.key", "ca.pem"):
        (state / name).symlink_to(external / name)

    result = run("device", "existing-ca-test")

    assert result.returncode == 0, result.stderr
    cert = x509.load_pem_x509_certificate((state / "existing-ca-test.pem").read_bytes())
    cert.verify_directly_issued_by(x509.load_pem_x509_certificate((external / "ca.pem").read_bytes()))
    assert not list(repo.rglob("*.pem"))


@pytest.mark.parametrize("import_status", [0, 73])
def test_keychain_import_and_plaintext_cleanup(enrollment, import_status):
    run, env, state, binaries, _ = enrollment
    assert run("ca").returncode == 0
    env["AIW_RA_SKIP_KEYCHAIN"] = "0"
    env["IMPORT_STATUS"] = str(import_status)
    helper = binaries / "Cellar/helper/1/bin/aws_signing_helper"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh\nexit 99\n")
    helper.chmod(0o755)
    # The Keychain path is macOS-only; CI runs on Linux with the fake security below.
    uname = binaries / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n")
    uname.chmod(0o755)
    (binaries / "links").mkdir()
    (binaries / "links/helper").symlink_to("../Cellar/helper/1/bin/aws_signing_helper")
    (binaries / "aws_signing_helper").symlink_to("links/helper")
    security = binaries / "security"
    security.write_text(f"#!{PYTHON}\n" + '''
import json, os, pathlib, subprocess, sys
args = sys.argv[1:]
home = pathlib.Path(os.environ["HOME"])
if args[0] == "create-keychain":
    assert len(args) == 2 and "-p" not in args
    pathlib.Path(args[-1]).touch()
elif args == ["list-keychains", "-d", "user"]:
    print('    "' + str(home / "Library/Keychains/login space.keychain-db") + '"')
elif args[0] == "list-keychains" and "-s" in args:
    (home / "search-list.json").write_text(json.dumps(args[4:]))
elif args[0] == "import":
    assert "-x" in args
    archive = args[1]
    password = args[args.index("-P") + 1]
    subprocess.run(["openssl", "pkcs12", "-in", archive, "-noout",
                    "-passin", "env:IMPORT_PASSWORD"], check=True,
                   env={**os.environ, "IMPORT_PASSWORD": password}, capture_output=True)
    (home / "import.json").write_text(json.dumps({"helper": args[args.index("-T") + 1],
                                                  "keychain": args[args.index("-k") + 1]}))
    sys.exit(int(os.environ["IMPORT_STATUS"]))
elif args[0] == "unlock-keychain":
    assert len(args) == 2 and "-p" not in args
elif args[0] != "set-keychain-settings":
    sys.exit(98)
''')
    security.chmod(0o755)
    result = run("device", "test")
    assert result.returncode == import_status, result.stderr
    record = json.loads((Path(env["HOME"]) / "import.json").read_text())
    assert record["helper"] == str(helper)
    assert record["keychain"].endswith("aiw-rolesanywhere.keychain-db")
    search_list = json.loads((Path(env["HOME"]) / "search-list.json").read_text())
    assert search_list[-1].endswith("login space.keychain-db")
    assert not list(state.glob("enroll.*"))
    assert not list(state.rglob("*.p12"))
    assert list(state.glob("*.key")) == [state / "ca.key"]
    assert (state / "test.pem").exists() == (import_status == 0)


def test_printed_profile_uses_bootstrap_outputs_without_editing_configs(enrollment):
    run, env, state, binaries, repo = enrollment
    assert run("ca").returncode == 0
    assert run("device", "test").returncode == 0
    helper = binaries / "aws_signing_helper"
    helper.write_text("#!/bin/sh\nexit 99\n")
    helper.chmod(0o755)
    outputs = {
        "agent_trust_anchor_arn": "arn:aws:rolesanywhere:us-east-1:123456789012:trust-anchor/11111111-1111-1111-1111-111111111111",
        "agent_profile_arn": "arn:aws:rolesanywhere:us-east-1:123456789012:profile/22222222-2222-2222-2222-222222222222",
        "agent_operator_role_arn": "arn:aws:iam::123456789012:role/aiw-agent-operator",
    }
    terraform = binaries / "terraform"
    terraform.write_text(f"#!{PYTHON}\nimport sys\noutputs = {outputs!r}\n"
                         "assert sys.argv[2:4] == ['output', '-raw']\nprint(outputs[sys.argv[4]], end='')\n")
    terraform.chmod(0o755)
    missing_account = run("profile")
    assert missing_account.returncode == 1
    assert "AIW_AWS_ACCOUNT_ID" in missing_account.stderr
    (repo / "deploy/aws/.env").write_text("AIW_AWS_ACCOUNT_ID=123456789012\n")
    result = run("profile")
    assert result.returncode == 0, result.stderr
    config = configparser.ConfigParser()
    config.read_string(result.stdout)
    profile = config["profile aiw-agent"]
    assert profile["region"] == "us-east-1"
    command = shlex.split(profile["credential_process"])
    assert command[:2] == [str(helper), "credential-process"]
    for option, key in (("--trust-anchor-arn", "agent_trust_anchor_arn"),
                        ("--profile-arn", "agent_profile_arn"), ("--role-arn", "agent_operator_role_arn")):
        assert command[command.index(option) + 1] == outputs[key]
    serial = x509.load_pem_x509_certificate((state / "test.pem").read_bytes()).serial_number
    selector = command[command.index("--cert-selector") + 1]
    assert int(selector.split("Value=")[1], 16) == serial
    assert not (Path(env["HOME"]) / ".aws").exists()
    assert not (Path(env["HOME"]) / ".config/authmux").exists()
