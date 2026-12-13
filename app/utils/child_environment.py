"""Explicit environment inheritance for external tools."""

import os

_BASE = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "APPDATA",
    "LOCALAPPDATA",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
)


def child_environment(*additional: str) -> dict[str, str]:
    return {key: os.environ[key] for key in (*_BASE, *additional) if key in os.environ}


def provider_environment(*additional: str) -> dict[str, str]:
    return child_environment(
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "XDG_CONFIG_HOME",
        *additional,
    )
