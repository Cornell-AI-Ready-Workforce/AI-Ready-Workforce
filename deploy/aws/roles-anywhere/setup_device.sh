#!/usr/bin/env bash
set -euo pipefail
umask 077

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
STATE="$HOME/.config/aiw-rolesanywhere"
KEYCHAIN="$HOME/Library/Keychains/aiw-rolesanywhere.keychain-db"

fail() { echo "$*" >&2; exit 1; }
helper_path() {
  local helper target
  helper="$(command -v aws_signing_helper)" || fail "Install the helper: brew install rolesanywhere-credential-helper"
  while [[ -L "$helper" ]]; do
    target="$(readlink "$helper")"
    case "$target" in
      /*) helper="$target" ;;
      *) helper="$(dirname "$helper")/$target" ;;
    esac
  done
  (cd "$(dirname "$helper")" && printf '%s/%s\n' "$(pwd -P)" "$(basename "$helper")")
}
openssl_ca() {
  local pass_option="$1" subcommand="$2"
  shift 2
  # TEST ONLY: a temporary passphrase file avoids interactive prompts in isolated tests.
  if [[ -n "${AIW_RA_TEST_CA_PASSPHRASE_FILE:-}" ]]; then
    openssl "$subcommand" "$pass_option" "file:$AIW_RA_TEST_CA_PASSPHRASE_FILE" "$@"
  else
    openssl "$subcommand" "$@"
  fi
}

case "${1:-}" in
ca)
  [[ $# == 1 ]] || fail "usage: $0 ca"
  for ca_file in "$STATE/ca.key" "$STATE/ca.pem"; do
    [[ ! -e "$ca_file" && ! -L "$ca_file" ]] || fail "Refusing to overwrite $ca_file"
  done
  mkdir -p "$STATE"
  chmod 700 "$STATE"
  openssl_ca -passout genrsa -aes256 -out "$STATE/ca.key" 3072
  openssl_ca -passin req -new -x509 -key "$STATE/ca.key" -sha256 -days 1825 \
    -subj '/CN=AIW Agent CA' -out "$STATE/ca.pem" \
    -addext 'basicConstraints=critical,CA:true' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign'
  chmod 600 "$STATE/ca.key"
  echo "Public CA: $STATE/ca.pem"
  ;;
device)
  [[ $# == 2 && "$2" =~ ^[a-z0-9-]{1,32}$ ]] || fail "usage: $0 device <name> (1–32 lowercase letters, digits, or hyphens)"
  name="$2"
  [[ -f "$STATE/ca.key" && -f "$STATE/ca.pem" ]] \
    || fail "CA missing: install ca.key and ca.pem in $STATE or run $0 ca on the enrollment Mac"
  [[ ! -e "$STATE/$name.pem" ]] || fail "Device certificate exists; use a new enrollment name"
  openssl x509 -in "$STATE/ca.pem" -checkend 31536000 -noout || fail "CA expires within one year; rotate it before enrolling"
  helper=""
  if [[ "${AIW_RA_SKIP_KEYCHAIN:-0}" != 1 ]]; then
    [[ "$(uname)" == Darwin ]] || fail "Device import requires macOS"
    helper="$(helper_path)"
  fi
  scratch="$(mktemp -d "$STATE/enroll.XXXXXX")"
  trap 'rm -rf "$scratch"' EXIT
  openssl req -new -newkey rsa:3072 -nodes -sha256 -subj "/CN=aiw-agent-$name" \
    -keyout "$scratch/device.key" -out "$scratch/device.csr"
  cat >"$scratch/extensions" <<'EOF'
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
EOF
  openssl_ca -passin x509 -req -in "$scratch/device.csr" -CA "$STATE/ca.pem" -CAkey "$STATE/ca.key" \
    -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 \
    -extfile "$scratch/extensions" -out "$scratch/device.pem"
  p12_password="$(openssl rand -hex 24)"
  export AIW_RA_P12_PASSWORD="$p12_password"
  # macOS security import accepts only legacy PKCS#12 ciphers and a SHA-1 MAC.
  # The file is transient, protected by a random password, and deleted after import.
  openssl pkcs12 -export -inkey "$scratch/device.key" -in "$scratch/device.pem" \
    -certfile "$STATE/ca.pem" -name "aiw-agent-$name" -out "$scratch/device.p12" \
    -keypbe PBE-SHA1-3DES -certpbe PBE-SHA1-3DES -macalg sha1 \
    -passout env:AIW_RA_P12_PASSWORD
  if [[ "${AIW_RA_SKIP_KEYCHAIN:-0}" == 1 ]]; then
    echo "TEST ONLY: Keychain import skipped; no usable device identity retained" >&2
  else
    mkdir -p "${KEYCHAIN%/*}"
    if [[ ! -e "$KEYCHAIN" ]]; then
      # create-keychain leaves the new keychain unlocked.
      security create-keychain "$KEYCHAIN"
    else
      security unlock-keychain "$KEYCHAIN"
    fi
    security set-keychain-settings "$KEYCHAIN"
    keychain_list="$(security list-keychains -d user)"
    keychains=()
    while IFS= read -r existing; do
      if [[ -n "$existing" && "$existing" != "$KEYCHAIN" ]]; then
        keychains+=("$existing")
      fi
    done <<<"$(sed -E 's/^[[:space:]]*"(.*)"$/\1/' <<<"$keychain_list")"
    security list-keychains -d user -s "$KEYCHAIN" "${keychains[@]}"
    security import "$scratch/device.p12" -x -T "$helper" -P "$p12_password" -k "$KEYCHAIN"
  fi
  cp "$scratch/device.pem" "$STATE/$name.pem"
  printf '%s\n' "$name" >"$STATE/device-name"
  unset AIW_RA_P12_PASSWORD p12_password
  echo "Device certificate: $STATE/$name.pem"
  ;;
profile)
  [[ $# == 1 ]] || fail "usage: $0 profile"
  if [[ -f "$REPO/deploy/aws/.env" ]]; then
    source "$REPO/deploy/aws/.env"
  fi
  [[ "${AIW_AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ ]] \
    || fail "Set AIW_AWS_ACCOUNT_ID in deploy/aws/.env to a 12-digit account ID"
  [[ -f "$STATE/device-name" ]] || fail "Device missing: run $0 device <name>"
  name="$(cat "$STATE/device-name")"
  helper="$(helper_path)"
  serial="$(openssl x509 -in "$STATE/$name.pem" -noout -serial)"
  serial="${serial#serial=}"
  bootstrap="$REPO/deploy/aws/terraform/bootstrap"
  anchor="$(terraform -chdir="$bootstrap" output -raw agent_trust_anchor_arn)"
  profile="$(terraform -chdir="$bootstrap" output -raw agent_profile_arn)"
  role="$(terraform -chdir="$bootstrap" output -raw agent_operator_role_arn)"
  [[ "$anchor" =~ ^arn:aws:rolesanywhere:us-east-1:${AIW_AWS_ACCOUNT_ID}:trust-anchor/[a-f0-9-]+$ \
    && "$profile" =~ ^arn:aws:rolesanywhere:us-east-1:${AIW_AWS_ACCOUNT_ID}:profile/[a-f0-9-]+$ \
    && "$role" == arn:aws:iam::${AIW_AWS_ACCOUNT_ID}:role/aiw-agent-operator ]] || fail "Unexpected bootstrap ARNs; check the local bootstrap state"
  cat <<EOF
[profile aiw-agent]
region = us-east-1
credential_process = "$helper" credential-process --cert-selector Key=x509Serial,Value=$serial --trust-anchor-arn $anchor --profile-arn $profile --role-arn $role --session-duration 3600
EOF
  ;;
*) fail "usage: $0 {ca|device <name>|profile}" ;;
esac
