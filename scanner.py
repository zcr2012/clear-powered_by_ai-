"""
Deep Disk Cleaner - Scanner Engine (optimized)
Scans disk drives and directories, categorizes files, and collects statistics.
"""

import os
import sys
import time
import hashlib
import platform
import threading
import concurrent.futures
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple
from dataclasses import dataclass, field, asdict
from enum import Enum

import psutil


class FileCategory(str, Enum):
    """File categories for classification."""
    TEMP = "temp"
    CACHE = "cache"
    LOG = "log"
    SYSTEM = "system"
    BROWSER = "browser"
    RECYCLE_BIN = "recycle_bin"
    DOWNLOADS = "downloads"
    DUPLICATE = "duplicate"
    LARGE_FILE = "large_file"
    EMPTY_FOLDER = "empty_folder"
    DOCUMENT = "document"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    ARCHIVE = "archive"
    EXECUTABLE = "executable"
    OTHER = "other"


@dataclass
class FileInfo:
    """Information about a scanned file."""
    path: str
    size: int
    modified_time: float
    category: FileCategory = FileCategory.OTHER
    is_dir: bool = False
    is_junk: bool = False
    hash_value: Optional[str] = None


@dataclass
class ScanProgress:
    """Current scan progress information."""
    current_path: str = ""
    files_scanned: int = 0
    dirs_scanned: int = 0
    total_size: int = 0
    is_running: bool = False
    is_complete: bool = False
    start_time: float = 0.0
    errors: List[str] = field(default_factory=list)


@dataclass
class DiskInfo:
    """Information about a disk drive."""
    drive: str
    label: str
    total: int
    used: int
    free: int
    percent: float
    fs_type: str


# Module-level extension and browser maps built once
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".webp", ".svg", ".ico", ".raw"})
_VIDEO_EXTS = frozenset({".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg"})
_AUDIO_EXTS = frozenset({".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a", ".opus"})
_ARCHIVE_EXTS = frozenset({".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".zst"})
_DOC_EXTS = frozenset({".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".txt", ".rtf", ".md", ".csv"})
_EXE_EXTS = frozenset({".exe", ".msi", ".dll", ".bat", ".cmd", ".ps1", ".vbs"})
_JUNK_EXTS = frozenset({".tmp", ".temp", ".bak", ".old", ".log", ".etl", ".cache"})
_JUNK_NAME_PATTERNS = ("~$", ".tmp", ".temp", ".bak", ".old", "thumbcache",
                       "desktop.ini", "thumbs.db", ".ds_store")

# Batch flush threshold — how many buffered files before writing under lock
_FLUSH_BATCH = 500

# Max thread workers for parallel subdirectory scanning
_MAX_SCAN_WORKERS = 16


class DiskScanner:
    """Core scanning engine for disk analysis and cleanup."""

    def __init__(self):
        self.progress = ScanProgress()
        self._stop_flag = threading.Event()
        self._lock = threading.Lock()
        self.results: List[FileInfo] = []
        self.category_totals: Dict[str, Dict] = {}
        self.large_files: List[FileInfo] = []
        self.empty_folders: List[str] = []

        # ── Precomputed caches (built once per instance, lowercased for
        #    case-insensitive Windows path comparisons) ──
        self._temp_dirs: List[str] = [
            d.lower() for d in (os.environ.get("TEMP", ""), os.environ.get("TMP", "")) if d
        ]
        self._browser_flat: List[str] = []
        for dirs in [
            # Chrome
            [
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data", "Default", "Cache"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data", "Default", "Code Cache"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data", "Default", "Service Worker", "Cache Storage"),
            ],
            # Edge
            [
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data", "Default", "Cache"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data", "Default", "Code Cache"),
            ],
            # Firefox
            [os.path.join(os.environ.get("APPDATA", ""), "Mozilla", "Firefox", "Profiles")],
            # Brave
            [os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware", "Brave-Browser", "User Data", "Default", "Cache")],
        ]:
            for d in dirs:
                d_lower = d.lower() if d else ""
                if d_lower and d_lower not in self._browser_flat:
                    self._browser_flat.append(d_lower)

    # ── Disk info (unchanged) ─────────────────────────────────────

    def get_disk_info(self) -> List[DiskInfo]:
        """Get information about all available drives."""
        disks = []
        for part in psutil.disk_partitions():
            try:
                usage = psutil.disk_usage(part.mountpoint)
                label = self._get_volume_label(part.device)
                disks.append(DiskInfo(
                    drive=part.device,
                    label=label,
                    total=usage.total,
                    used=usage.used,
                    free=usage.free,
                    percent=usage.percent,
                    fs_type=part.fstype,
                ))
            except (PermissionError, OSError):
                continue
        return disks

    def _get_volume_label(self, device: str) -> str:
        """Get volume label for a drive."""
        try:
            import ctypes
            import ctypes.wintypes
            if platform.system() == "Windows":
                volume_name_buffer = ctypes.create_unicode_buffer(256)
                ctypes.windll.kernel32.GetVolumeInformationW(
                    ctypes.c_wchar_p(device),
                    volume_name_buffer,
                    ctypes.sizeof(volume_name_buffer),
                    None, None, None, None, 0
                )
                return volume_name_buffer.value or ""
        except Exception:
            pass
        return ""

    # ── Scan orchestration ─────────────────────────────────────────

    def start_scan(self, paths: List[str], callback: Optional[Callable] = None):
        """Start scanning the specified paths."""
        self.progress = ScanProgress(
            is_running=True,
            start_time=time.time()
        )
        self._stop_flag.clear()
        self.results = []
        self.category_totals = {}
        self.large_files = []
        self.empty_folders = []

        thread = threading.Thread(
            target=self._scan_worker,
            args=(paths, callback),
            daemon=True
        )
        thread.start()
        return self.progress

    def stop_scan(self):
        """Stop the current scan."""
        self._stop_flag.set()
        with self._lock:
            self.progress.is_running = False

    def _scan_worker(self, paths: List[str], callback: Optional[Callable]):
        """Worker thread — queue-based parallel scan.

        Replaces the recursive `pool.submit(...).result()` design that
        deadlocked when directory branching exceeded pool size. Each worker
        processes one directory at a time and enqueues its subdirs WITHOUT
        blocking. An atomic `pending` counter tracks unfinished dirs.
        """
        import queue

        try:
            work_q: "queue.Queue[str]" = queue.Queue()
            pending = [0]                      # [0] = dirs queued + in-progress
            state_lock = threading.Lock()
            done_event = threading.Event()

            def enqueue(path: str):
                with state_lock:
                    pending[0] += 1
                work_q.put(path)

            def task_done():
                with state_lock:
                    pending[0] -= 1
                    if pending[0] == 0:
                        done_event.set()

            def worker_loop():
                while not self._stop_flag.is_set():
                    if done_event.is_set():
                        return
                    try:
                        p = work_q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    try:
                        self._scan_single_directory(p, callback, enqueue)
                    except Exception:
                        pass
                    finally:
                        task_done()

            # Seed with user paths.
            for p in paths:
                enqueue(p)

            threads = [
                threading.Thread(target=worker_loop, daemon=True)
                for _ in range(_MAX_SCAN_WORKERS)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self._find_empty_folders()

            with self._lock:
                self.progress.is_running = False
                self.progress.is_complete = True

            if callback:
                callback(self.progress)

        except Exception as e:
            with self._lock:
                self.progress.errors.append(str(e))
                self.progress.is_running = False
                self.progress.is_complete = True
            if callback:
                callback(self.progress)

    def _scan_single_directory(self, path: str, callback: Optional[Callable],
                                enqueue: Callable[[str], None]):
        """Scan files in `path` (non-recursively); enqueue subdirs for workers."""
        # Thread-local buffer keeps per-file results off the shared lock.
        buf: List[FileInfo] = []
        buf_large: List[FileInfo] = []
        buf_total = [0]

        def flush():
            if not buf:
                return
            with self._lock:
                self.results.extend(buf)
                for fi in buf:
                    cat = fi.category.value
                    d = self.category_totals.get(cat)
                    if d is None:
                        d = {"count": 0, "size": 0}
                        self.category_totals[cat] = d
                    d["count"] += 1
                    d["size"] += fi.size
                self.progress.total_size += buf_total[0]
                self.progress.files_scanned += len(buf)
                if buf_large:
                    self.large_files.extend(buf_large)
            buf.clear()
            buf_large.clear()
            buf_total[0] = 0

        try:
            with self._lock:
                self.progress.current_path = path

            if self._stop_flag.is_set():
                return

            subdirs: List[str] = []

            try:
                scan_it = os.scandir(path)
            except (PermissionError, OSError):
                scan_it = None

            if scan_it is not None:
                with scan_it:   # ensures DirEntry handles are closed on exit
                    for entry in scan_it:
                        if self._stop_flag.is_set():
                            break
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                subdirs.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                fi = self._process_file_inline(entry)
                                if fi:
                                    buf.append(fi)
                                    buf_total[0] += fi.size
                                    if fi.size > 100 * 1024 * 1024:
                                        buf_large.append(fi)
                        except (PermissionError, OSError):
                            continue

            flush()

            # Enqueue subdirs for other workers — never block here.
            # Count only those actually enqueued (stop_flag may abort early).
            enqueued = 0
            for d in subdirs:
                if self._stop_flag.is_set():
                    break
                enqueue(d)
                enqueued += 1

            if enqueued:
                fired_cb = False
                with self._lock:
                    self.progress.dirs_scanned += enqueued
                    if callback and self.progress.files_scanned % (_FLUSH_BATCH * 3) == 0:
                        fired_cb = True
                if fired_cb:
                    callback(self.progress)

        except (PermissionError, OSError):
            pass

    def _process_file_inline(self, entry: os.DirEntry) -> Optional[FileInfo]:
        """Process a single file entry (no lock — returns FileInfo or None)."""
        try:
            stat = entry.stat(follow_symlinks=False)
        except (PermissionError, OSError):
            return None

        fi = FileInfo(
            path=entry.path,
            size=stat.st_size,
            modified_time=stat.st_mtime,
            is_dir=False,
        )
        fi.category = self._categorize_file_fast(entry.name, entry.path)
        fi.is_junk = self._is_junk_file_fast(entry.name, entry.path, fi.category)
        return fi

    # ── Fast category helpers (precomputed caches) ─────────────────

    def _categorize_file_fast(self, name: str, path: str) -> FileCategory:
        ext = os.path.splitext(name)[1].lower()
        # Normalise to lowercase for case-insensitive Windows path comparison
        path_lower = path.lower()

        # Browser cache — check pre-baked flat list
        for d in self._browser_flat:
            if path_lower.startswith(d):
                return FileCategory.BROWSER

        # Recycle Bin
        if "$recycle.bin" in path_lower:
            return FileCategory.RECYCLE_BIN

        # Temp directories
        for d in self._temp_dirs:
            if path_lower.startswith(d):
                return FileCategory.TEMP

        # Extension-based
        if ext in _IMAGE_EXTS:
            return FileCategory.IMAGE
        if ext in _VIDEO_EXTS:
            return FileCategory.VIDEO
        if ext in _AUDIO_EXTS:
            return FileCategory.AUDIO
        if ext in _ARCHIVE_EXTS:
            return FileCategory.ARCHIVE
        if ext in _DOC_EXTS:
            return FileCategory.DOCUMENT
        if ext in _EXE_EXTS:
            return FileCategory.EXECUTABLE
        if ext in _JUNK_EXTS:
            return FileCategory.TEMP

        return FileCategory.OTHER

    def _is_junk_file_fast(self, name: str, path: str, category: FileCategory) -> bool:
        if category in {FileCategory.TEMP, FileCategory.CACHE, FileCategory.LOG,
                        FileCategory.BROWSER, FileCategory.RECYCLE_BIN}:
            return True

        name_lower = name.lower()
        for pattern in _JUNK_NAME_PATTERNS:
            if pattern in name_lower:
                return True

        return False

    # ── Query helpers ──────────────────────────────────────────────

    def _find_empty_folders(self):
        pass

    def get_junk_files(self) -> List[FileInfo]:
        return [f for f in self.results if f.is_junk]

    def get_files_by_category(self, category: FileCategory) -> List[FileInfo]:
        return [f for f in self.results if f.category == category]

    def get_category_summary(self) -> Dict:
        return dict(self.category_totals)

    def get_scan_summary(self) -> Dict:
        with self._lock:
            junk = [f for f in self.results if f.is_junk]   # compute once
            return {
                "total_files": len(self.results),
                "total_size": self.progress.total_size,
                "junk_files": len(junk),
                "junk_size": sum(f.size for f in junk),
                "categories": self.get_category_summary(),
                "scan_time": time.time() - self.progress.start_time,
                "errors": self.progress.errors,
            }

    def find_large_files(self, min_size_mb: int = 100, top_n: int = 50) -> List[Dict]:
        large = [f for f in self.results if f.size >= min_size_mb * 1024 * 1024]
        large.sort(key=lambda x: x.size, reverse=True)
        return [
            {
                "path": f.path,
                "size": f.size,
                "size_mb": round(f.size / (1024 * 1024), 2),
                "modified": f.modified_time,
                "category": f.category.value,
            }
            for f in large[:top_n]
        ]

    # ── Duplicate detection (single-pass hash) ─────────────────────

    _QUICK_BYTES = 65536

    @staticmethod
    def _hash_file_single_pass(filepath: str) -> Optional[Tuple[str, str]]:
        """Return (quick_hash, full_hash) with one file open, or None."""
        try:
            hasher_q = hashlib.sha256()
            hasher_f = hashlib.sha256()
            with open(filepath, "rb") as fh:
                chunk = fh.read(DiskScanner._QUICK_BYTES)
                hasher_q.update(chunk)
                hasher_f.update(chunk)
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    hasher_f.update(chunk)
            return hasher_q.hexdigest(), hasher_f.hexdigest()
        except Exception:
            return None

    def find_duplicate_files(self, min_size_kb: int = 1024) -> List[Dict]:
        min_bytes = min_size_kb * 1024

        # Group by size
        size_groups: Dict[int, List[FileInfo]] = {}
        for f in self.results:
            if f.size >= min_bytes:
                size_groups.setdefault(f.size, []).append(f)

        duplicates = []
        for files in size_groups.values():
            if len(files) < 2:
                continue

            # Phase 1: quick hash
            qhash_groups: Dict[str, List[FileInfo]] = {}
            for f in files:
                h = self._hash_file_single_pass(f.path)
                if h:
                    qhash, fhash = h
                    qhash_groups.setdefault(qhash, []).append((f, fhash))

            # Phase 2: for groups with same quick hash, compare full hash
            for entries in qhash_groups.values():
                if len(entries) < 2:
                    continue
                fhash_groups: Dict[str, List[str]] = {}
                for fi, fhash in entries:
                    fhash_groups.setdefault(fhash, []).append(fi.path)

                for fhash_val, dupe_paths in fhash_groups.items():
                    if len(dupe_paths) >= 2:
                        # Re-read the first file to get size info; use cached hash
                        size_val = 0
                        for fi, _ in entries:
                            if fi.path == dupe_paths[0]:
                                size_val = fi.size
                                break
                        duplicates.append({
                            "hash": fhash_val,
                            "size": size_val,
                            "size_mb": round(size_val / (1024 * 1024), 2),
                            "files": dupe_paths,
                        })

        return duplicates

    # ── Tree & junk util ───────────────────────────────────────────

    def get_disk_usage_tree(self, path: str, max_depth: int = 3) -> Dict:
        # Clear stop_flag so a previous stop_scan() doesn't silently
        # abort tree-building requests that come after it.
        self._stop_flag.clear()
        return self._build_size_tree(path, max_depth, 0)

    def _build_size_tree(self, path: str, max_depth: int, depth: int) -> Dict:
        if depth > max_depth:
            return {"name": os.path.basename(path), "size": 0, "children": []}

        result = {
            "name": os.path.basename(path) or path,
            "path": path,
            "size": 0,
            "children": [],
            "is_dir": True,
        }

        try:
            total_size = 0
            for entry in os.scandir(path):
                if self._stop_flag.is_set():
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        child = self._build_size_tree(entry.path, max_depth, depth + 1)
                        if child["size"] > 0 or child["children"]:
                            result["children"].append(child)
                            total_size += child["size"]
                    elif entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        ext = os.path.splitext(entry.name)[1].lower()
                        child = {
                            "name": entry.name,
                            "path": entry.path,
                            "size": stat.st_size,
                            "is_dir": False,
                            "ext": ext,
                        }
                        result["children"].append(child)
                        total_size += stat.st_size
                except (PermissionError, OSError):
                    continue

            result["size"] = total_size
            result["children"].sort(key=lambda x: x["size"], reverse=True)

        except (PermissionError, OSError):
            pass

        return result

    def find_system_junk(self) -> Dict[str, List[Dict]]:
        junk_locations = {}

        temp_folders = [
            os.environ.get("TEMP", ""),
            os.environ.get("TMP", ""),
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Temp"),
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Prefetch"),
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "SoftwareDistribution", "Download"),
        ]

        system_junk = []
        for folder in temp_folders:
            if os.path.exists(folder):
                system_junk.extend(self._scan_folder_for_junk(folder))
        junk_locations["system_temp"] = system_junk

        browser_junk = []
        for d in self._browser_flat:
            if os.path.exists(d):
                browser_junk.extend(self._scan_folder_for_junk(d))
        junk_locations["browser_cache"] = browser_junk

        recycle_junk = []
        for part in psutil.disk_partitions():
            recycle_path = os.path.join(part.device.rstrip(":\\"), "$Recycle.Bin")
            if os.path.exists(recycle_path):
                try:
                    for entry in os.scandir(recycle_path):
                        try:
                            if entry.is_dir():
                                recycle_junk.extend(self._scan_folder_for_junk(entry.path))
                        except (PermissionError, OSError):
                            continue
                except (PermissionError, OSError):
                    continue
        junk_locations["recycle_bin"] = recycle_junk

        return junk_locations

    def _scan_folder_for_junk(self, folder: str) -> List[Dict]:
        junk_files = []
        try:
            for root, dirs, files in os.walk(folder, topdown=True):
                rel_depth = root[len(folder):].count(os.sep)
                if rel_depth > 10:
                    dirs.clear()
                    continue
                for f in files:
                    try:
                        fpath = os.path.join(root, f)
                        stat = os.stat(fpath)
                        junk_files.append({
                            "path": fpath,
                            "size": stat.st_size,
                            "modified": stat.st_mtime,
                            "is_dir": False,
                        })
                    except (PermissionError, OSError):
                        continue
        except (PermissionError, OSError):
            pass
        return junk_files

    def get_scan_status(self) -> Dict:
        with self._lock:
            elapsed = time.time() - self.progress.start_time if self.progress.start_time else 0
            return {
                "current_path": self.progress.current_path,
                "files_scanned": self.progress.files_scanned,
                "dirs_scanned": self.progress.dirs_scanned,
                "total_size": self.progress.total_size,
                "is_running": self.progress.is_running,
                "is_complete": self.progress.is_complete,
                "elapsed": round(elapsed, 1),
                "errors": self.progress.errors,
            }
