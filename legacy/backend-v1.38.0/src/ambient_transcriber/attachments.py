from __future__ import annotations

import base64
import hashlib
import html
import mimetypes
import re
import shutil
import subprocess
import uuid
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from xml.etree import ElementTree
from typing import Any

from .config import AppConfig
from .storage import (
    create_session_attachment,
    delete_session_attachment,
    get_session_attachment,
    list_session_attachments,
    set_session_attachment_enabled,
)


def _safe_name(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(name).name).strip(" .")
    return clean[:160] or "attachment.bin"


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        raw = zf.read("word/document.xml")
    root = ElementTree.fromstring(raw)
    texts: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("}t") and elem.text:
            texts.append(elem.text)
        elif elem.tag.endswith("}p"):
            texts.append("\n")
    return " ".join(texts).replace(" \n ", "\n").strip()


def _extract_pdf(path: Path) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext absent")
    cp = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, check=False, timeout=60)
    if cp.returncode != 0:
        raise RuntimeError(cp.stderr.decode("utf-8", errors="replace")[:500] or "pdftotext failed")
    return cp.stdout.decode("utf-8", errors="replace")


def _extract_html(raw: bytes) -> str:
    text = _decode_text(raw)
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()




def _message_part_text(part: Any) -> str:
    try:
        content = part.get_content()
        if isinstance(content, str):
            return content
        if isinstance(content, bytes):
            charset = part.get_content_charset() or "utf-8"
            return content.decode(charset, errors="replace")
    except Exception:
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = part.get_content_charset() or "utf-8"
            return payload.decode(charset, errors="replace")
    return ""


def _html_to_text(text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _extract_eml(path: Path) -> str:
    # email.policy.default décode les encoded-words des en-têtes et les payloads
    # MIME usuels sans exécuter le moindre contenu.
    msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    header_lines: list[str] = []
    for key in ("From", "To", "Cc", "Date", "Subject"):
        value = msg.get(key)
        if value:
            header_lines.append(f"{key}: {str(value).strip()}")

    plain_parts: list[str] = []
    html_parts: list[str] = []
    embedded: list[str] = []

    def collect(part: Any) -> None:
        if part.is_multipart():
            subtype = str(part.get_content_subtype() or "").lower()
            children = list(part.iter_parts())
            if subtype == "alternative":
                plains = [x for x in children if x.get_content_type() == "text/plain" and x.get_content_disposition() != "attachment"]
                htmls = [x for x in children if x.get_content_type() == "text/html" and x.get_content_disposition() != "attachment"]
                chosen = plains[0] if plains else (htmls[0] if htmls else None)
                if chosen is not None:
                    collect(chosen)
                return
            for child in children:
                collect(child)
            return

        disposition = part.get_content_disposition()
        filename = part.get_filename()
        ctype = str(part.get_content_type() or "application/octet-stream")
        if disposition == "attachment" or filename:
            raw = part.get_payload(decode=True)
            size = len(raw) if isinstance(raw, (bytes, bytearray)) else None
            label = filename or "sans-nom"
            suffix = f", {size} octets" if size is not None else ""
            embedded.append(f"- {label} ({ctype}{suffix})")
            return
        if ctype == "text/plain":
            txt = _message_part_text(part).strip()
            if txt:
                plain_parts.append(txt)
        elif ctype == "text/html":
            txt = _html_to_text(_message_part_text(part))
            if txt:
                html_parts.append(txt)

    collect(msg)
    body_parts = plain_parts if plain_parts else html_parts
    chunks: list[str] = []
    if header_lines:
        chunks.append("\n".join(header_lines))
    if body_parts:
        chunks.append("\n\n".join(body_parts))
    if embedded:
        chunks.append("Pièces jointes incluses (non injectées comme contenu):\n" + "\n".join(embedded))
    return "\n\n".join(x.strip() for x in chunks if x.strip()).strip()


def extract_text(path: Path, mime_type: str | None, *, max_chars: int) -> tuple[str, str | None]:
    suffix = path.suffix.lower()
    try:
        if suffix in {".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".yaml", ".yml", ".log"} or (mime_type or "").startswith("text/"):
            text = _decode_text(path.read_bytes())
        elif suffix == ".docx":
            text = _extract_docx(path)
        elif suffix == ".pdf":
            text = _extract_pdf(path)
        elif suffix in {".html", ".htm"}:
            text = _extract_html(path.read_bytes())
        elif suffix == ".eml" or (mime_type or "").lower() == "message/rfc822":
            text = _extract_eml(path)
        else:
            return "unsupported", "Format non extractible localement"
        text = text.strip()
        if not text:
            return "empty", "Aucun texte extrait"
        return text[:max_chars], None
    except Exception as exc:
        return "error", str(exc)[:1000]


def add_attachment_bytes(cfg: AppConfig, session_id: int, *, filename: str, data: bytes,
                         kind: str = "source_document", enabled_for_llm: bool = True,
                         mime_type: str | None = None) -> dict[str, Any]:
    max_bytes = max(1, int(cfg.attachments.max_upload_mb)) * 1024 * 1024
    if len(data) > max_bytes:
        raise ValueError("attachment_too_large")
    digest = hashlib.sha256(data).hexdigest()
    safe = _safe_name(filename)
    store = cfg.storage.database_path.parent / "attachments" / str(session_id) / digest[:16]
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = store / safe
    if not path.exists():
        path.write_bytes(data)
    # RFC 822 est parfois mal détecté par mimetypes selon la distribution.
    mime = "message/rfc822" if Path(safe).suffix.lower() == ".eml" else (mime_type or mimetypes.guess_type(safe)[0] or "application/octet-stream")
    if (mime_type or "").lower() == "message/rfc822":
        mime = "message/rfc822"
    extracted, err = extract_text(path, mime, max_chars=max(1000, int(cfg.attachments.max_extracted_chars)))
    if err is None:
        status, text = "ready", extracted
    elif extracted == "unsupported":
        status, text = "unsupported", None
    elif extracted == "empty":
        status, text = "empty", None
    else:
        status, text = "error", None
    return create_session_attachment(
        cfg.storage.database_path, session_id=session_id, filename=safe, mime_type=mime, kind=kind,
        storage_path=str(path), sha256=digest, size_bytes=len(data), extraction_status=status,
        extracted_text=text, extraction_error=err, enabled_for_llm=enabled_for_llm,
    )


def add_attachment_file(cfg: AppConfig, session_id: int, file_path: Path, *, kind: str="source_document",
                        enabled_for_llm: bool=True) -> dict[str,Any]:
    file_path = file_path.expanduser().resolve()
    if not file_path.is_file():
        raise FileNotFoundError(file_path)
    return add_attachment_bytes(cfg,session_id,filename=file_path.name,data=file_path.read_bytes(),kind=kind,enabled_for_llm=enabled_for_llm)


def add_attachment_base64(cfg: AppConfig, session_id:int, payload: dict[str,Any]) -> dict[str,Any]:
    filename=str(payload.get("filename") or "").strip()
    encoded=str(payload.get("content_base64") or "").strip()
    if not filename or not encoded:
        raise ValueError("filename_and_content_base64_required")
    try:
        data=base64.b64decode(encoded,validate=True)
    except Exception as exc:
        raise ValueError("invalid_base64") from exc
    return add_attachment_bytes(cfg,session_id,filename=filename,data=data,kind=str(payload.get("kind") or "source_document"),enabled_for_llm=bool(payload.get("enabled_for_llm",True)),mime_type=str(payload.get("mime_type") or "").strip() or None)


def list_attachments(cfg: AppConfig, session_id:int, *, limit:int|None=None, offset:int=0, with_page:bool=False) -> list[dict[str,Any]] | dict[str,Any]:
    return list_session_attachments(cfg.storage.database_path,session_id,limit=limit,offset=offset,with_page=with_page)


def update_attachment(cfg: AppConfig, attachment_id:int, *, enabled_for_llm:bool) -> dict[str,Any]:
    return set_session_attachment_enabled(cfg.storage.database_path,attachment_id,enabled_for_llm)


def remove_attachment(cfg: AppConfig, attachment_id:int) -> dict[str,Any]:
    item=delete_session_attachment(cfg.storage.database_path,attachment_id)
    Path(str(item.get("storage_path") or "")).unlink(missing_ok=True)
    return {k:v for k,v in item.items() if k not in {"storage_path","extracted_text"}}
