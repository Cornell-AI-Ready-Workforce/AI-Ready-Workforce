"""Checks for URL and domain values in the AWS deploy env.

render_aws_deploy_templates.py uses them. Standard library only: the
deploy-staging workflow runs the renderer with a bare python.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlparse, urlsplit

OWNER_URL_ERROR = (
    'AIW_DATABASE_OWNER_URL must be a valid URL with a user, no password, one "@", no "#" '
    "and libpq query keywords; owner tasks read the password from AIW_DATABASE_MASTER_SECRET_ARN"
)


def validate_https_url(key: str, value: str) -> list[str]:
    parsed = urlparse(value)
    failures: list[str] = []
    if parsed.scheme != "https" or not parsed.netloc:
        failures.append(f"{key} must be an HTTPS URL")
    if parsed.hostname and (parsed.hostname == "localhost" or parsed.hostname.endswith(".localhost")):
        failures.append(f"{key} must not point at localhost for AWS deploy")
    return failures


def validate_domain(key: str, value: str) -> list[str]:
    failures: list[str] = []
    if "://" in value or "/" in value:
        failures.append(f"{key} must be a bare domain, not a URL")
    if value == "localhost" or value.endswith(".localhost"):
        failures.append(f"{key} must not point at localhost for AWS deploy")
    return failures


def owner_url_error(value: str) -> str | None:
    """Return a fixed error when the owner URL would put a password in a plain task env.

    SQLAlchemy and libpq read the URL differently from urllib: they read on
    after "#", and SQLAlchemy lets a user name contain "@". With no "#" and one
    "@", all three agree on the user. Requiring that "@" in the urlsplit netloc
    also catches a password that contains "/" or "?". Query keys must use the
    libpq keyword characters and must not contain "password": psycopg escapes
    conninfo values but not keys, so a key with " ", "=" or "'" can add
    "password=". The message never repeats the value. These rules are stricter
    than app.core.owner_database_url, which checks only "#" and the user part;
    the renderer does not import it because it must not depend on the app
    package.
    """
    if "#" in value or value.count("@") != 1:
        return OWNER_URL_ERROR
    try:
        parts = urlsplit(value)
        query_keys = [key for key, _ in parse_qsl(parts.query, keep_blank_values=True)]
    except ValueError:
        return OWNER_URL_ERROR
    user, separator, _host = parts.netloc.rpartition("@")
    if not separator or not user or ":" in user:
        return OWNER_URL_ERROR
    if any(not re.fullmatch(r"[a-z_]+", key) or "password" in key for key in query_keys):
        return OWNER_URL_ERROR
    return None
