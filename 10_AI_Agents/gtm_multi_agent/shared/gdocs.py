"""
gdocs.py - publish the finished GTM document to Google Docs (and export a PDF) via the Drive API.

Why Drive instead of the Docs API? Uploading HTML with the target mimeType
'application/vnd.google-apps.document' makes Drive convert it into a native Google Doc,
keeping headings, tables and links. It only needs the Drive scope that Colab's
auth.authenticate_user() already provides, so no OAuth client setup is required.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Optional

try:  # google-api-python-client is preinstalled in Colab
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload
except ImportError:  # pragma: no cover - keeps the module importable elsewhere
    build = None  # type: ignore
    MediaIoBaseDownload = MediaIoBaseUpload = None  # type: ignore

DOC_MIME = "application/vnd.google-apps.document"
SCOPES = ["https://www.googleapis.com/auth/drive"]


def _load_json_env(value: str) -> dict:
    value = value.strip()
    return json.loads(value) if value.startswith("{") else json.loads(Path(value).read_text())


def get_drive_service():
    """Return a Drive v3 client, trying (in order):
    1. A service account (GOOGLE_SERVICE_ACCOUNT_JSON = a file path or inline JSON) -- headless,
       used by the MCP server so n8n and non-interactive runs can publish without a human present.
    2. A pre-authorized user token (GOOGLE_OAUTH_TOKEN_JSON = a file path or inline JSON from
       google-auth-oauthlib, e.g. produced once via `gcloud auth application-default login`).
    3. Colab's interactive per-user auth (only works inside a live Colab kernel).
    Raises RuntimeError with a clear message if none of these are available.
    """
    sa = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if sa:
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(_load_json_env(sa), scopes=SCOPES)
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    tok = os.environ.get("GOOGLE_OAUTH_TOKEN_JSON", "").strip()
    if tok:
        from google.oauth2.credentials import Credentials

        creds = Credentials.from_authorized_user_info(_load_json_env(tok), scopes=SCOPES)
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    try:
        from google.colab import auth  # type: ignore

        auth.authenticate_user()
        return build("drive", "v3", cache_discovery=False)
    except ImportError as exc:
        raise RuntimeError(
            "No Google credentials available: set GOOGLE_SERVICE_ACCOUNT_JSON (headless, used by "
            "the MCP server / n8n) or GOOGLE_OAUTH_TOKEN_JSON, or run inside Colab for interactive "
            "auth.authenticate_user()."
        ) from exc


def publish_html_as_google_doc(html: str, title: str, folder_id: Optional[str] = None, drive=None) -> dict:
    drive = drive or get_drive_service()
    media = MediaIoBaseUpload(io.BytesIO(html.encode("utf-8")), mimetype="text/html", resumable=False)
    body = {"name": title, "mimeType": DOC_MIME}
    if folder_id:
        body["parents"] = [folder_id]
    f = drive.files().create(body=body, media_body=media, fields="id,name,webViewLink").execute()
    return {"id": f["id"], "name": f.get("name", title),
            "url": f.get("webViewLink") or f"https://docs.google.com/document/d/{f['id']}/edit"}


def export_google_doc_pdf(file_id: str, out_path: str, drive=None) -> str:
    drive = drive or get_drive_service()
    request = drive.files().export_media(fileId=file_id, mimeType="application/pdf")
    with open(out_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return out_path


def publish_finalized_html(html_path: str, title: str, folder_id: Optional[str] = None, drive=None) -> dict:
    """Convenience wrapper: read an HTML file (as produced by gtm_core.finalize_document) and publish
    it as a Google Doc. Never raises -- returns {"ok": False, "error": ...} on any failure so callers
    (MCP tool, n8n HTTP call) can treat "Google Docs not configured" as just another fallback path."""
    try:
        html = Path(html_path).read_text(encoding="utf-8")
        out = publish_html_as_google_doc(html, title, folder_id=folder_id, drive=drive)
        return {"ok": True, **out}
    except Exception as exc:  # noqa: BLE001 - this must never crash the caller
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
