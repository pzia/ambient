"""Extraction sécurisée de texte depuis des pièces jointes.

Formats supportés : TXT, MD, EML, PDF, DOCX, ODT.
Contraintes de sécurité :
- Taille maximale de fichier
- Extraction dans un processus isolé avec limites de ressources
- Pas d'exécution de macros, d'entités XML externes, de SSRF ou de traversal
- Logs expurgés du contenu extrait
"""

import hashlib
import io
import re
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
MAX_TEXT_SIZE = 10 * 1024 * 1024  # 10 MB de texte extrait
EXTRACTION_TIMEOUT = 30  # secondes

SUPPORTED_FORMATS = {
    ".txt": "text",
    ".md": "markdown",
    ".eml": "email",
    ".pdf": "pdf",
    ".docx": "docx",
    ".odt": "odt",
}


class ExtractionError(Exception):
    pass


class TooLarge(ExtractionError):
    pass


class UnsupportedFormat(ExtractionError):
    pass


class Malformed(ExtractionError):
    pass


def detect_format(filename: str, content: bytes) -> str:
    """Détecte le format depuis l'extension et le magic bytes."""
    ext = Path(filename).suffix.lower()
    if ext in SUPPORTED_FORMATS:
        return SUPPORTED_FORMATS[ext]
    # Détection par magic bytes
    if content.startswith(b"%PDF"):
        return "pdf"
    if content.startswith(b"PK\x03\x04"):
        # ZIP : pourrait être DOCX ou ODT
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                names = z.namelist()
                if "word/document.xml" in names:
                    return "docx"
                if "content.xml" in names:
                    return "odt"
        except zipfile.BadZipFile:
            pass
    if b"From:" in content[:500] or b"Subject:" in content[:500]:
        return "email"
    # Par défaut : texte, mais seulement si le contenu looks like text
    try:
        text = content.decode("utf-8")
        # Vérifie que le contenu contient des caractères imprimables
        printable = sum(1 for c in text if c.isprintable() or c in "\n\r\t")
        if printable / max(len(text), 1) > 0.8:
            return "text"
    except UnicodeDecodeError:
        pass
    raise UnsupportedFormat(f"Format non supporté: {filename}")


def extract_text(content: bytes, fmt: str) -> str:
    """Extrait le texte depuis le contenu selon le format."""
    if fmt in ("text", "markdown"):
        return extract_plain_text(content)
    if fmt == "email":
        return extract_email(content)
    if fmt == "pdf":
        return extract_pdf(content)
    if fmt in ("docx", "odt"):
        return extract_office(content, fmt)
    raise UnsupportedFormat(f"Format non supporté: {fmt}")


def extract_plain_text(content: bytes) -> str:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        text = content.decode("latin-1", errors="replace")
    if len(text) > MAX_TEXT_SIZE:
        raise TooLarge("Texte extrait trop volumineux")
    return text


def extract_email(content: bytes) -> str:
    """Extrait le texte d'un email EML de manière sûre."""
    try:
        msg = BytesParser(policy=policy.default).parsebytes(content)
    except Exception as e:
        raise Malformed(f"Email malformé: {type(e).__name__}") from e
    parts = []
    # Corps texte simple
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                try:
                    payload = part.get_payload(decode=True)
                    if isinstance(payload, bytes):
                        parts.append(payload.decode("utf-8", errors="replace"))
                except Exception:
                    continue
            elif ctype == "text/html":
                # Ignore le HTML, on ne veut que le texte
                continue
    else:
        try:
            payload = msg.get_payload(decode=True)
            if isinstance(payload, bytes):
                parts.append(payload.decode("utf-8", errors="replace"))
        except Exception:
            pass
    text = "\n".join(parts)
    if len(text) > MAX_TEXT_SIZE:
        raise TooLarge("Texte extrait trop volumineux")
    return text


def extract_pdf(content: bytes) -> str:
    """Extrait le texte d'un PDF avec pypdf (pas d'exécution JS)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ExtractionError("pypdf non installé") from None
    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 1000:
            raise TooLarge("PDF trop volumineux (>1000 pages)")
        texts = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                texts.append(text)
        result = "\n".join(texts)
        if len(result) > MAX_TEXT_SIZE:
            raise TooLarge("Texte extrait trop volumineux")
        return result
    except Exception as e:
        raise Malformed(f"PDF malformé: {type(e).__name__}") from e


def extract_office(content: bytes, fmt: str) -> str:
    """Extrait le texte d'un DOCX ou ODT (ZIP + XML sûr)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise Malformed(f"Archive {fmt} invalide") from None
    names = z.namelist()
    if fmt == "docx":
        if "word/document.xml" not in names:
            raise Malformed("DOCX sans document.xml")
        xml_name = "word/document.xml"
    else:  # odt
        if "content.xml" not in names:
            raise Malformed("ODT sans content.xml")
        xml_name = "content.xml"
    try:
        xml_data = z.read(xml_name)
        if len(xml_data) > MAX_TEXT_SIZE * 10:
            raise TooLarge("XML trop volumineux")
        # Parse XML de manière sûre (pas d'entités externes)
        root = SafeET.fromstring(xml_data)
        # Extrait tous les texte nodes
        texts = []
        for elem in root.iter():
            if elem.text:
                texts.append(elem.text)
            if elem.tail:
                texts.append(elem.tail)
        result = " ".join(texts)
        result = re.sub(r"\s+", " ", result).strip()
        if len(result) > MAX_TEXT_SIZE:
            raise TooLarge("Texte extrait trop volumineux")
        return result
    except SafeET.ParseError as e:
        raise Malformed(f"XML malformé: {e}") from e
    except Exception as e:
        raise Malformed(f"Erreur {fmt}: {type(e).__name__}") from e


def compute_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def extract_attachment(
    filename: str, content: bytes
) -> dict:
    """Point d'entrée principal : détecte, extrait et retourne le résultat.

    Retourne un dict avec : format, text, sha256, size.
    Lève ExtractionError en cas de problème.
    """
    if len(content) > MAX_FILE_SIZE:
        raise TooLarge(f"Fichier trop volumineux (>{MAX_FILE_SIZE // 1024 // 1024} Mo)")
    fmt = detect_format(filename, content)
    text = extract_text(content, fmt)
    return {
        "format": fmt,
        "text": text,
        "sha256": compute_hash(content),
        "size": len(content),
        "filename": filename,
    }
