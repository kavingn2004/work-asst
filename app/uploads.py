"""Files the owner uploads on the page: WA Bot attachments and loop proof files. Kept on this laptop in data/uploads/."""
import mimetypes
import os
import re
import uuid
from datetime import datetime
from email.parser import BytesParser
from email.policy import default
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = Path(os.environ.get("WA_UPLOADS", ROOT / "data/uploads"))
MAX_BYTES = 25 * 1024 * 1024


def parse_multipart(content_type, body):
    """{field: str} and [(name, bytes, mime)] from a multipart/form-data body (stdlib email parser)."""
    if len(body) > MAX_BYTES + 64 * 1024:
        raise ValueError("file too large (25 MB max)")
    msg = BytesParser(policy=default).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ValueError("expected multipart/form-data")
    fields, files = {}, []
    for part in msg.iter_parts():
        name, fname = part.get_param("name", header="content-disposition"), part.get_filename()
        if fname:
            files.append((fname, part.get_payload(decode=True) or b"", part.get_content_type()))
        elif name:
            fields[name] = part.get_content().strip()
    return fields, files


def safe_name(name):
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(name or "file").name).strip(" .") or "file"
    return name[:120]


def save(folder, name, data):
    """Store one file under data/uploads/<folder>/; returns its info. folder is built by the caller, never from input."""
    if len(data) > MAX_BYTES:
        raise ValueError("file too large (25 MB max)")
    d = UPLOADS / folder
    d.mkdir(parents=True, exist_ok=True)
    fname = f"{uuid.uuid4().hex[:8]}_{safe_name(name)}"
    (d / fname).write_bytes(data)
    return {"name": safe_name(name), "file": f"{folder}/{fname}", "size": len(data),
            "type": mimetypes.guess_type(name)[0] or "application/octet-stream",
            "at": datetime.now().astimezone().isoformat(timespec="seconds")}


def path_of(rel):
    """Absolute path of a stored file, refusing anything outside data/uploads."""
    p = (UPLOADS / rel).resolve()
    if not p.is_relative_to(UPLOADS.resolve()) or not p.is_file():
        raise ValueError("no such file")
    return p
