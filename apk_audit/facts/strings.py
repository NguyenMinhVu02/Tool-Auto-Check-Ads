import hashlib
import re
from ..utils import MAX_TEXT_BYTES, source_files

TEXT_SUFFIXES = {".java", ".kt", ".smali", ".xml", ".json", ".properties"}


def extract_strings(root, extract, files=None, digests=None):
    """Scan quoted literals. When ``digests`` is a dict, the SHA256 of every file read is stored
    in it, so the workspace hash needs no second read of the same files (each first open is
    slow on Windows while the antivirus scans it)."""
    patterns = {key: re.compile(pattern) for key, pattern in extract.get("string_patterns", {}).items()}
    result = {"admob_app_ids": [], "ad_unit_ids": [], "sdk_versions": {}, "candidates": {key: [] for key in patterns}}
    warnings = ["sdk_versions_not_extracted", "strings_from_decoded_text_only"]
    for path in (source_files(root) if files is None else files):
        if path.suffix not in TEXT_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                raise ValueError(f"File quá lớn để đọc: {path.name}")
            data = path.read_bytes()
        except (ValueError, OSError):
            warnings.append(f"strings_unreadable: {path.relative_to(root)}")
            continue
        if digests is not None:
            digests[path] = hashlib.sha256(data).hexdigest()
        content = data.decode("utf-8", errors="replace")
        for line_number, line in enumerate(content.splitlines(), 1):
            for value in re.findall(r'"([^"\n]*)"', line):
                for key, pattern in patterns.items():
                    if pattern.search(value):
                        result["candidates"][key].append({"value": value, "source": path.relative_to(root).as_posix(), "line": line_number})
    return result, warnings
