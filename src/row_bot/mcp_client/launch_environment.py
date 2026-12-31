"""Which of this computer's variables a local MCP server's program gets.

A person's own environment can hold keys and tokens, and these programs come from anywhere. One whose command was
found on this computer gets the variables named here, those Row-Bot sets for it, its own, and those it names in
``inherit_env``; nothing else of what Row-Bot was started with.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

# Who and where the person is, and how a program finds others: what the MCP SDK gives every server.
_BASICS = {
    "APPDATA", "HOME", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "LOGNAME", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
    "SHELL", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TERM", "USER", "USERNAME", "USERPROFILE",
}
# The system's standard folders, and the person's language and time zone.
_STANDARD = {
    "ALLUSERSPROFILE", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432", "COMSPEC", "PROGRAMDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PUBLIC", "TMP", "WINDIR",
    "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME",
    "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ",
}
# How this computer reaches the network: its proxy, and the certificates it trusts.
_PROXIES = {"ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY"}
_NETWORK = {
    *_PROXIES, "NO_PROXY", "NODE_USE_ENV_PROXY",
    "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "NODE_USE_SYSTEM_CA", "REQUESTS_CA_BUNDLE", "SSL_CERT_DIR", "SSL_CERT_FILE",
}
# Where the browser is that Row-Bot sets up for a server that needs one (requirements.apply_managed_runtime_env).
_BROWSER = {"PLAYWRIGHT_BROWSERS_PATH", "PLAYWRIGHT_MCP_EXECUTABLE_PATH", "PLAYWRIGHT_MCP_OUTPUT_DIR",
            "PLAYWRIGHT_MCP_USER_DATA_DIR"}
_SHARED = frozenset(_BASICS | _STANDARD | _NETWORK | _BROWSER)


def for_this_computers_program(env: Mapping[str, str], *, own: Iterable[str],
                               inherited: Iterable[str]) -> tuple[dict[str, str], list[str]]:
    """What of *env* a program found on this computer gets, and the names of proxies left out.

    *own* names what was set for this server; *inherited* what it asked for by name. A proxy address that carries a
    sign-in is left out unless one of them names it: the password would otherwise reach every server."""
    from row_bot.api_keys import ROW_BOT_PROCESS_SECRETS

    own = set(own)
    asked = {name.upper() for name in inherited} - ROW_BOT_PROCESS_SECRETS
    given: dict[str, str] = {}
    left_out = []
    for name, value in env.items():
        upper = name.upper()
        if name in own or upper in asked:
            given[name] = value
        elif upper in _PROXIES and "@" in value:
            left_out.append(name)
        elif upper in _SHARED:
            given[name] = value
    return given, sorted(left_out)
