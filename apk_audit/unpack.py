import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile
from .config import find_jadx
from .errors import AuditError
from .fetch import validate_archive
from .setup_tools import ensure_decompiler
from .utils import digest_json, write_json


class WorkspaceHash:
    """Content hash of a JADX workspace from the unpack cache, kept in its current.json.

    A cached workspace never changes, so hashing its ~40k files on every audit is wasted reading
    (slow on Windows, where each first open is antivirus-scanned). A size/mtime fingerprint
    detects any later edit, and then ``known`` is None so the hash is computed again. Workspaces
    the unpack cache does not own are always hashed and nothing is stored for them.
    """

    def __init__(self, workspace, files):
        workspace = Path(workspace).resolve()
        self.marker = workspace.parent / "current.json"
        self.saved = self.fingerprint = self.known = None
        try:
            saved = json.loads(self.marker.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict) or saved.get("directory") != workspace.name:
            return
        stats = []
        for path in files:
            info = path.stat()
            stats.append((path.relative_to(workspace).as_posix(), info.st_size, info.st_mtime_ns))
        self.saved, self.fingerprint = saved, digest_json(stats)
        content = saved.get("content") if isinstance(saved.get("content"), dict) else {}
        if content.get("fingerprint") == self.fingerprint and content.get("sha256"):
            self.known = content["sha256"]

    def remember(self, sha):
        if self.saved is None or sha == self.known:
            return
        try:
            write_json(self.marker, {**self.saved, "content": {"fingerprint": self.fingerprint, "sha256": sha}})
        except OSError:
            pass  # only an optimisation: the next audit hashes again


def _jadx_version(jadx):
    return subprocess.run([jadx, "--version"], capture_output=True, text=True, timeout=30, check=True).stdout.strip()


def ready_jadx():
    """(path, version) of a JADX that starts; installs JADX/Java first when the machine lacks them."""
    jadx = find_jadx()
    if jadx:
        try:
            return jadx, _jadx_version(jadx)
        except (OSError, subprocess.SubprocessError):
            pass  # usually Java is missing or too old
    try:
        ensure_decompiler(lambda line: print(line, file=sys.stderr))
    except Exception as exc:  # noqa: BLE001 - network, disk and checksum errors all end the same way
        raise AuditError(f"Không tự cài được JADX/Java: {exc}. Kiểm tra mạng rồi chạy lại, "
                         "hoặc mở Thiết lập máy và bấm Cài.", 4) from exc
    jadx = find_jadx()
    if not jadx:
        raise AuditError("Không tìm thấy jadx. Cài jadx rồi đặt JADX_PATH hoặc thêm vào PATH.", 4)
    try:
        return jadx, _jadx_version(jadx)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AuditError(f"Không chạy được jadx: {exc}", 4) from exc


def unpack(archive, cache_dir, refresh=False):
    archive = Path(archive).resolve()
    source = validate_archive(archive)
    jadx, version = ready_jadx()
    base = Path(cache_dir) / "workspaces" / source["sha256"]
    base.mkdir(parents=True, exist_ok=True)
    marker = base / "current.json"
    if marker.exists() and not refresh:
        try:
            saved = json.loads(marker.read_text())
            ws = base / saved["directory"]
            if ws.resolve().is_relative_to(base.resolve()) and saved["jadx"] == version and (ws / "resources/AndroidManifest.xml").is_file():
                return ws, {**source, "split_names": saved.get("split_names", [])}
        except (ValueError, KeyError, OSError):
            pass
    ws = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="apk-input-", dir=base) as staging:
        inputs = [archive]
        if source["is_split"]:
            inputs = []
            with zipfile.ZipFile(archive) as z:
                for name in z.namelist():
                    if name.lower().endswith(".apk"):
                        item = Path(z.extract(name, staging))
                        validate_archive(item)
                        inputs.append(item)
                        source["split_names"].append(name)
        try:
            completed = subprocess.run([jadx, "--no-debug-info", "--no-inline-anonymous", "-d", str(ws), *map(str, inputs)], capture_output=True, text=True, errors="replace", timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            raise AuditError(f"jadx thất bại: {exc}", 4) from exc
    metadata = {"jadx": version, "returncode": completed.returncode,
                "duration_seconds": time.monotonic()-started,
                "warnings": ["smali_unavailable: cung cấp workspace có smali để dùng xrefs bytecode"],
                "stderr": completed.stderr[-12000:], "stdout": completed.stdout[-12000:]}
    write_json(ws / "unpack.json", metadata)
    if not (ws / "resources/AndroidManifest.xml").is_file():
        raise AuditError(f"jadx không tạo manifest đọc được. Xem {ws / 'unpack.json'}", 4)
    if completed.returncode:
        metadata["warnings"].append("jadx_partial_output")
        write_json(ws / "unpack.json", metadata)
    write_json(marker, {"directory": ws.name, "jadx": version, "split_names": source["split_names"]})
    return ws, source
