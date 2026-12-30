"""Tests du module d'extraction de pièces jointes."""

import io
import zipfile

import pytest

from ambient import attachments as att


def test_detect_format_txt():
    assert att.detect_format("test.txt", b"Hello") == "text"


def test_detect_format_md():
    assert att.detect_format("test.md", b"# Title") == "markdown"


def test_detect_format_pdf_magic():
    assert att.detect_format("test.bin", b"%PDF-1.4...") == "pdf"


def test_detect_format_email():
    content = b"From: test@example.com\nSubject: Hello\n\nBody"
    assert att.detect_format("test.eml", content) == "email"


def test_detect_format_docx():
    # Crée un DOCX factice (ZIP avec word/document.xml)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>")
    content = buf.getvalue()
    assert att.detect_format("test.docx", content) == "docx"


def test_detect_format_odt():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("content.xml", "<office:document-content><text:p>Hello</text:p></office:document-content>")
    content = buf.getvalue()
    assert att.detect_format("test.odt", content) == "odt"


def test_detect_format_unknown():
    with pytest.raises(att.UnsupportedFormat):
        att.detect_format("test.xyz", b"\x00\x01\x02\x03")


def test_extract_plain_text():
    result = att.extract_text(b"Hello world", "text")
    assert result == "Hello world"


def test_extract_plain_text_latin1():
    result = att.extract_text(b"Hello \xe9 world", "text")
    assert "Hello" in result


def test_extract_email():
    content = b"""From: sender@example.com
To: recipient@example.com
Subject: Test
Content-Type: text/plain

Hello from email
"""
    result = att.extract_text(content, "email")
    assert "Hello from email" in result


def test_extract_email_multipart():
    content = b"""From: sender@example.com
To: recipient@example.com
Subject: Test
Content-Type: multipart/mixed; boundary=boundary

--boundary
Content-Type: text/plain

Hello multipart
--boundary--
"""
    result = att.extract_text(content, "email")
    assert "Hello multipart" in result


def test_extract_docx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Hello DOCX</w:t></w:r></w:p></w:body></w:document>',
        )
    result = att.extract_text(buf.getvalue(), "docx")
    assert "Hello DOCX" in result


def test_extract_odt():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "content.xml",
            '<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text><text:p>Hello ODT</text:p></office:text></office:body></office:document-content>',
        )
    result = att.extract_text(buf.getvalue(), "odt")
    assert "Hello ODT" in result


def test_extract_too_large():
    with pytest.raises(att.TooLarge):
        att.extract_attachment("big.txt", b"x" * (att.MAX_FILE_SIZE + 1))


def test_extract_malformed_docx():
    with pytest.raises(att.Malformed):
        att.extract_text(b"not a zip", "docx")


def test_extract_malformed_xml():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<invalid xml")
    with pytest.raises(att.Malformed):
        att.extract_text(buf.getvalue(), "docx")


def test_extract_attachment_full():
    result = att.extract_attachment("test.txt", b"Hello world")
    assert result["format"] == "text"
    assert result["text"] == "Hello world"
    assert len(result["sha256"]) == 64
    assert result["size"] == 11
    assert result["filename"] == "test.txt"


def test_no_xxe_in_xml():
    """Vérifie que les entités XML externes sont bloquées."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>',
        )
    # defusedxml doit bloquer l'entité externe
    with pytest.raises(att.Malformed):
        att.extract_text(buf.getvalue(), "docx")
