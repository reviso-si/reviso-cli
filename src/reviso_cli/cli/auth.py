"""CLI login and status use the same origin/credential resolution as commands."""
import os
import shlex
import time

from ..client import RevisoClient
from ..origin import DEFAULT_SERVER_URL
from .credential_file import credential_path, read_credentials
from .credentials import (
    access_token,
    dsh_token,
    forget_login,
    legacy_token,
    save_login,
    selected_server,
    server_sources,
)
from .oauth_http import OAuthFailure, login_hint, server_origin
from .oauth_login import browser_login


class AuthenticatedClient(RevisoClient):
    def __init__(self, server, key, config):
        super().__init__(server, key)
        self._config = config

    def _request(self, method, path, **kwargs):
        public = path in {"/healthz", "/readyz", "/version"}
        guest = kwargs.get("guest_id") and kwargs.get("guest_token")
        self._key = None if public or guest else access_token(self.url, self._config) or None
        if path == "/api/workspaces" and not self._key:
            raise OAuthFailure("login_required", server=self.url)
        return super()._request(method, path, **kwargs)


def auth_command(args, legacy):
    server = selected_server(legacy, args.server)
    server = server_origin(server) if server else ""
    if args.from_dsh:
        if args.action != "login" or args.key or args.no_browser or os.environ.get("REVISO_AUTOMATION_KEY"):
            raise SystemExit("Use --from-dsh with auth login alone, without a key or --no-browser.")
        return _login_from_dsh(server or DEFAULT_SERVER_URL)
    if args.action == "status":
        return _status(server, legacy, args.server)
    if args.action == "logout":
        forget_login(server)
        print("Removed saved login for this server. Revoke the connection in Settings > Integrations.")
        if os.environ.get("REVISO_AUTOMATION_KEY") or legacy_token(legacy, server):
            print("An environment or legacy project key still exists; remove it separately.")
        elif dsh_token(server or DEFAULT_SERVER_URL):
            print("DSH still provides a connection for this server. Manage it in DSH.")
        return
    server = server or DEFAULT_SERVER_URL
    key = args.key or os.environ.get("REVISO_AUTOMATION_KEY", "")
    if key:
        RevisoClient(server, key)._request("GET", "/api/agent-connection/self")
        save_login(server, {"access_token": key})
    else:
        previous = read_credentials().get("servers", {}).get(server, {})
        browser_login(server, previous, no_browser=getattr(args, "no_browser", False))
    print(f"Logged in to {server}. Credentials saved privately at {credential_path()}.")


def _login_from_dsh(server):
    token = dsh_token(server)
    if not token:
        raise SystemExit(f"No usable DSH connection for {server}. {login_hint(server)}")
    RevisoClient(server, token)._request("GET", "/api/agent-connection/self")
    save_login(server, {"credential_source": "dsh"})
    print(f"Reviso CLI will use the DSH connection for {server}.")


def _status(server, legacy, explicit=""):
    sources = server_sources(legacy, explicit)
    selected = next((key for key, value in sources.items() if value), "default")
    server = server or DEFAULT_SERVER_URL
    print(f"server: {server}")
    print(f"server_source: {selected}")
    for key, value in sources.items():
        print(f"server_{key}: {_display_server(value)}")
    entry = read_credentials().get("servers", {}).get(server)
    available_dsh = dsh_token(server)
    if os.environ.get("REVISO_AUTOMATION_KEY"):
        state = "environment key (not checked with server)"
    elif entry and entry.get("reauth_required"):
        state = "login required"
    elif entry and entry.get("refresh_token"):
        state = "OAuth saved; refresh due" if entry.get("expires_at", 0) <= time.time() + 60 else "OAuth saved"
    elif entry and entry.get("expires_at"):
        state = "login required" if entry["expires_at"] <= time.time() else "OAuth saved; server has no refresh support"
    elif (entry and entry.get("access_token")) or (entry is None and legacy_token(legacy, server)):
        state = "saved key (not checked with server)"
    elif available_dsh and (entry is None or entry.get("credential_source") == "dsh"):
        state = "DSH connection (not checked with server)"
    else:
        state = "not logged in"
    print(f"auth: {state}")
    if state in {"login required", "not logged in"}:
        print(login_hint(server))
        if available_dsh:
            print(f"To select the DSH connection, run:\nreviso auth login --from-dsh --server {shlex.quote(server)}")
    print(f"credentials: {credential_path()}")


def _display_server(value):
    if not value:
        return "(not set)"
    try:
        return server_origin(value)
    except ValueError:
        return "(invalid server origin)"
