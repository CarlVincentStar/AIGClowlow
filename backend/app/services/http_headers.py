import re
from pathlib import Path
from urllib.parse import quote


def attachment_content_disposition(filename: str) -> str:
    normalized = filename.replace("\\", "/").replace("\r", "").replace("\n", "")
    safe_name = Path(normalized).name or "download"
    suffix = Path(safe_name).suffix
    fallback = (
        f"download{suffix}"
        if re.fullmatch(r"\.[A-Za-z0-9]{1,16}", suffix)
        else "download"
    )
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(safe_name, safe='')}"
