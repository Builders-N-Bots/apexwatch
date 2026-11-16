"""Google Drive upload with plain ``requests`` (no google client libraries).

Two auth modes:

* ``oauth`` (recommended for a personal Google account): create an OAuth "Desktop app" client in
  Google Cloud Console, enable the Drive API, then run ``apexwatch gdrive-auth`` once - it opens a
  browser, you approve, and a refresh token is stored in ``token_file``.
* ``service_account``: a service-account JSON key.  Upload target must be a *shared drive* or a
  folder shared with the service account (service accounts have no My Drive quota of their own).

cfg: auth: oauth|service_account, client_id, client_secret, token_file, service_account_file,
     folder_id (destination folder; '' = root), subfolder_by_date.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from pathlib import Path

import requests

from .base import Destination, DestinationError, Notification

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/drive.file"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true"
FILES_URL = "https://www.googleapis.com/drive/v3/files"


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class GoogleDriveDestination(Destination):
    type = "gdrive"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.auth_mode = cfg.get("auth", "oauth")
        self.folder_id = cfg.get("folder_id") or None
        self.by_date = bool(cfg.get("subfolder_by_date", True))
        self.token_file = Path(cfg.get("token_file", "~/.config/apexwatch/gdrive-token.json")).expanduser()
        self.client_id, self.client_secret = cfg.get("client_id"), cfg.get("client_secret")
        self.sa_file = cfg.get("service_account_file")
        self._access: str | None = None
        self._expires = 0.0
        self._folder_cache: dict[str, str] = {}
        if self.auth_mode == "oauth" and not (self.client_id and self.client_secret):
            raise ValueError("gdrive oauth needs client_id and client_secret")
        if self.auth_mode == "service_account" and not self.sa_file:
            raise ValueError("gdrive service_account needs service_account_file")

    # -- auth ---------------------------------------------------------------
    def access_token(self) -> str:
        if self._access and time.time() < self._expires - 60:
            return self._access
        if self.auth_mode == "service_account":
            self._access, self._expires = self._sa_token()
        else:
            self._access, self._expires = self._oauth_token()
        return self._access

    def _oauth_token(self) -> tuple[str, float]:
        if not self.token_file.exists():
            raise DestinationError(f"no Google token at {self.token_file}; run: apexwatch gdrive-auth")
        tok = json.loads(self.token_file.read_text())
        r = requests.post(TOKEN_URL, data={"client_id": self.client_id, "client_secret": self.client_secret,
                                           "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"},
                          timeout=30)
        if r.status_code != 200:
            raise DestinationError(f"google token refresh failed: {r.text[:200]}")
        j = r.json()
        return j["access_token"], time.time() + float(j.get("expires_in", 3600))

    def _sa_token(self) -> tuple[str, float]:
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding
        except ImportError as e:
            raise DestinationError("service_account auth needs: pip install cryptography") from e
        sa = json.loads(Path(self.sa_file).read_text())
        now = int(time.time())
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claim = _b64url(json.dumps({"iss": sa["client_email"], "scope": SCOPE, "aud": TOKEN_URL,
                                    "iat": now, "exp": now + 3600}).encode())
        key = serialization.load_pem_private_key(sa["private_key"].encode(), password=None)
        sig = key.sign(f"{header}.{claim}".encode(), padding.PKCS1v15(), hashes.SHA256())
        jwt = f"{header}.{claim}.{_b64url(sig)}"
        r = requests.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                           "assertion": jwt}, timeout=30)
        if r.status_code != 200:
            raise DestinationError(f"service account token failed: {r.text[:200]}")
        j = r.json()
        return j["access_token"], time.time() + float(j.get("expires_in", 3600))

    def interactive_auth(self, port: int = 8765) -> Path:
        """Installed-app OAuth flow with a loopback redirect.  Returns the token file path."""
        import http.server
        import urllib.parse
        import webbrowser

        redirect = f"http://127.0.0.1:{port}"
        params = {"client_id": self.client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
                  "access_type": "offline", "prompt": "consent"}
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
        code: dict[str, str] = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                code["code"] = q.get("code", [""])[0]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"apexwatch: Google Drive authorised. You can close this tab.")

            def log_message(self, *a):  # silence
                pass

        srv = http.server.HTTPServer(("127.0.0.1", port), H)
        print(f"\nOpen this URL in a browser on the SAME machine (or forward port {port}):\n\n{url}\n")
        try:
            webbrowser.open(url)
        except Exception:
            pass
        while not code.get("code"):
            srv.handle_request()
        srv.server_close()
        r = requests.post(TOKEN_URL, data={"code": code["code"], "client_id": self.client_id,
                                           "client_secret": self.client_secret, "redirect_uri": redirect,
                                           "grant_type": "authorization_code"}, timeout=30)
        if r.status_code != 200:
            raise DestinationError(f"token exchange failed: {r.text[:300]}")
        j = r.json()
        if "refresh_token" not in j:
            raise DestinationError("Google did not return a refresh token; revoke the app at myaccount.google.com and retry")
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(json.dumps({"refresh_token": j["refresh_token"]}))
        try:
            self.token_file.chmod(0o600)
        except OSError:
            pass
        return self.token_file

    # -- drive ops -----------------------------------------------------------
    def _hdr(self) -> dict:
        return {"Authorization": f"Bearer {self.access_token()}"}

    def _ensure_folder(self, name: str, parent: str | None) -> str:
        key = f"{parent}/{name}"
        if key in self._folder_cache:
            return self._folder_cache[key]
        q = f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        q += f" and '{parent}' in parents" if parent else " and 'root' in parents"
        r = requests.get(FILES_URL, params={"q": q, "fields": "files(id)", "supportsAllDrives": "true",
                                            "includeItemsFromAllDrives": "true"}, headers=self._hdr(), timeout=30)
        files = r.json().get("files", []) if r.status_code == 200 else []
        if files:
            fid = files[0]["id"]
        else:
            meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
            if parent:
                meta["parents"] = [parent]
            r = requests.post(FILES_URL, params={"supportsAllDrives": "true"}, json=meta, headers=self._hdr(), timeout=30)
            if r.status_code not in (200, 201):
                raise DestinationError(f"cannot create Drive folder: {r.text[:200]}")
            fid = r.json()["id"]
        self._folder_cache[key] = fid
        return fid

    def upload(self, path: Path, parent: str | None) -> str:
        meta = {"name": path.name}
        if parent:
            meta["parents"] = [parent]
        size = path.stat().st_size
        r = requests.post(UPLOAD_URL, headers={**self._hdr(), "X-Upload-Content-Length": str(size)}, json=meta, timeout=60)
        if r.status_code != 200:
            raise DestinationError(f"Drive upload init failed: {r.text[:200]}")
        session = r.headers["Location"]
        with open(path, "rb") as f:
            r = requests.put(session, data=f, headers={"Content-Length": str(size)}, timeout=1800)
        if r.status_code not in (200, 201):
            raise DestinationError(f"Drive upload failed: {r.text[:200]}")
        j = r.json()
        return f"https://drive.google.com/file/d/{j['id']}/view"

    def send(self, n: Notification) -> str:
        parent = self.folder_id
        if self.by_date:
            parent = self._ensure_folder(time.strftime("%Y-%m-%d", time.localtime(n.timestamp)), parent)
        out = []
        for f in (n.video if (n.attach_video and not self.only_snapshot) else None, n.snapshot if n.attach_snapshot else None):
            if f and Path(f).exists():
                out.append(self.upload(Path(f), parent))
        return ", ".join(out) or "nothing to upload"
