"""
Deep Disk Cleaner - Cleaning Operations
Handles file deletion, recycling, and safe cleanup operations.
"""

import os
import time
import platform
import threading
import subprocess
from typing import Callable, Dict, List, Optional, Set, Tuple
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor

import send2trash


@dataclass
class CleanProgress:
    """Progress information for cleaning operations."""
    total_files: int = 0
    cleaned_files: int = 0
    total_size: int = 0
    cleaned_size: int = 0
    current_file: str = ""
    errors: List[str] = field(default_factory=list)
    is_running: bool = False
    is_complete: bool = False
    start_time: float = 0.0


@dataclass
class CleanResult:
    """Result of a cleaning operation."""
    success: bool
    files_cleaned: int
    size_cleaned: int
    errors: List[str]
    partial_success: bool = False
    files_skipped: int = 0


class DiskCleaner:
    """Handles safe file deletion and system cleanup operations."""

    def __init__(self):
        self.progress = CleanProgress()
        self._stop_flag = threading.Event()

    # Optimal batch size for Windows Shell API (SHFileOperationW).
    # Tested: 200 files/call ≈ 100 files/sec throughput.
    _BATCH_SIZE = 200

    # Callback fires every N files to keep the UI progress bar smooth.
    _PROGRESS_EVERY = 100

    def delete_files(self, file_paths: List[str], use_recycle_bin: bool = True,
                     callback: Optional[Callable] = None,
                     known_sizes: Optional[Dict[str, int]] = None) -> CleanResult:
        """Delete files.  No pre-check loop — passes raw list directly to
        the OS, which is faster than stat-ing every file first.

        - Batch send2trash (200 files/Shell call) for recycle-bin mode.
        - ThreadPoolExecutor for direct-delete mode.
        - Callback fires after every batch so the progress bar stays smooth.
        - ``known_sizes``: optional dict mapping path→bytes (from scanner),
          avoids stat calls during deletion entirely.
        """
        total = len(file_paths)
        size_map = known_sizes or {}  # {path: size_bytes}

        self.progress = CleanProgress(
            total_files=total,
            total_size=sum(size_map.get(p, 0) for p in file_paths),
            is_running=True,
            start_time=time.time(),
        )
        self._stop_flag.clear()

        files_cleaned = 0
        files_skipped = 0
        size_cleaned  = 0
        errors: List[str] = []

        def _emit(progress_msg: str = ""):
            """Fire callback so the UI stays smooth."""
            self.progress.cleaned_files = files_cleaned
            self.progress.cleaned_size  = size_cleaned
            if progress_msg:
                self.progress.current_file = progress_msg
            if callback:
                callback(self.progress)

        def _get_size(path: str) -> int:
            """Return known size or 0 — never stat during deletion."""
            return size_map.get(path, 0)

        if use_recycle_bin:
            # ── Recycle-bin mode: batched Shell API ────────────────────
            for batch_start in range(0, total, self._BATCH_SIZE):
                if self._stop_flag.is_set():
                    break

                batch = file_paths[batch_start: batch_start + self._BATCH_SIZE]

                # One Shell call for the whole batch.
                succeeded = set()
                try:
                    send2trash.send2trash(batch)
                    succeeded = set(batch)   # all succeeded
                except Exception:
                    # Shell rejected the batch — some files may still have
                    # been deleted.  Check each and retry individually.
                    for p in batch:
                        if self._stop_flag.is_set():
                            break
                        if not os.path.exists(p) and not os.path.islink(p):
                            succeeded.add(p)
                        else:
                            try:
                                send2trash.send2trash(p)
                                succeeded.add(p)
                            except PermissionError:
                                files_skipped += 1
                            except FileNotFoundError:
                                succeeded.add(p)
                            except Exception as e:
                                errors.append(f"删除失败 {p}: {e}")

                # Update counters — no stat, just use size_map.
                for p in succeeded:
                    size_cleaned += _get_size(p)
                    files_cleaned += 1

                _emit(batch[-1] if batch else "")

        else:
            # ── Direct-delete mode: parallel ThreadPoolExecutor ────────
            def _remove_one(p: str) -> bool:
                """Return True if deleted. Size comes from size_map."""
                try:
                    os.remove(p)
                    return True
                except PermissionError:
                    return False
                except FileNotFoundError:
                    return False
                except Exception:
                    return False

            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(_remove_one, p): p for p in file_paths}
                done_count = 0
                for fut in futures:
                    if self._stop_flag.is_set():
                        break
                    deleted = fut.result()
                    if deleted:
                        p = futures[fut]
                        files_cleaned += 1
                        size_cleaned  += _get_size(p)
                    done_count += 1
                    # Emit progress periodically
                    if done_count % self._PROGRESS_EVERY == 0:
                        _emit(futures[fut])

            _emit("")

        self.progress.is_running  = False
        self.progress.is_complete = True
        if callback:
            callback(self.progress)

        return CleanResult(
            success=files_cleaned > 0 and len(errors) == 0,
            partial_success=files_cleaned > 0 and len(errors) > 0,
            files_cleaned=files_cleaned,
            files_skipped=files_skipped,
            size_cleaned=size_cleaned,
            errors=errors,
        )

    def _delete_directory(self, dir_path: str, use_recycle_bin: bool):
        """Delete a directory and all its contents."""
        if use_recycle_bin:
            send2trash.send2trash(dir_path)
        else:
            import shutil
            shutil.rmtree(dir_path, ignore_errors=False)

    def stop_cleanup(self):
        """Stop the ongoing cleanup operation."""
        self._stop_flag.set()

    def clean_system_junk(self, categories: Dict[str, List[str]],
                          use_recycle_bin: bool = True,
                          callback: Optional[Callable] = None,
                          known_sizes: Optional[Dict[str, int]] = None) -> CleanResult:
        """Clean system junk by categories."""
        all_files = []
        for category, files in categories.items():
            all_files.extend(files)
        return self.delete_files(all_files, use_recycle_bin, callback,
                                 known_sizes=known_sizes)

    @staticmethod
    def empty_recycle_bin() -> bool:
        """Empty the Windows Recycle Bin."""
        try:
            if platform.system() == "Windows":
                subprocess.run(["cmd", "/c", "rd", "/s", "/q", "%systemdrive%\\$Recycle.Bin"],
                              capture_output=True, shell=True)
                return True
            return False
        except Exception:
            return False

    @staticmethod
    def clean_prefetch() -> int:
        """Clean Windows Prefetch folder. Returns bytes freed."""
        freed = 0
        prefetch_path = os.path.join(
            os.environ.get("WINDIR", "C:\\Windows"), "Prefetch"
        )
        if os.path.exists(prefetch_path):
            try:
                for root, dirs, files in os.walk(prefetch_path):
                    for f in files:
                        try:
                            fpath = os.path.join(root, f)
                            freed += os.path.getsize(fpath)
                            os.remove(fpath)
                        except Exception:
                            continue
            except Exception:
                pass
        return freed

    @staticmethod
    def estimate_cleanable_space() -> Dict[str, Dict]:
        """Estimate how much space can be cleaned from each category."""
        estimates = {}

        # Windows Temp
        temp_paths = [
            os.environ.get("TEMP", ""),
            os.environ.get("TMP", ""),
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Temp"),
        ]
        temp_size = 0
        temp_count = 0
        for path in temp_paths:
            if os.path.exists(path):
                for root, dirs, files in os.walk(path, topdown=True):
                    rel_depth = root[len(path):].count(os.sep)
                    if rel_depth > 5:
                        dirs.clear()
                        continue
                    for f in files:
                        try:
                            temp_size += os.path.getsize(os.path.join(root, f))
                            temp_count += 1
                        except Exception:
                            continue
        estimates["system_temp"] = {"count": temp_count, "size": temp_size}

        # Browser cache estimates
        browser_paths = {
            "Chrome": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data", "Default", "Cache"),
            "Edge": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data", "Default", "Cache"),
        }
        for browser, path in browser_paths.items():
            size = 0
            count = 0
            if os.path.exists(path):
                for root, dirs, files in os.walk(path):
                    for f in files:
                        try:
                            size += os.path.getsize(os.path.join(root, f))
                            count += 1
                        except Exception:
                            continue
            estimates[f"browser_{browser.lower()}"] = {"count": count, "size": size}

        # Recycle Bin
        recycle_size = 0
        recycle_count = 0
        for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            recycle_path = f"{d}:\\$Recycle.Bin"
            if os.path.exists(recycle_path):
                try:
                    for root, dirs, files in os.walk(recycle_path):
                        for f in files:
                            try:
                                recycle_size += os.path.getsize(os.path.join(root, f))
                                recycle_count += 1
                            except Exception:
                                continue
                except Exception:
                    continue
        estimates["recycle_bin"] = {"count": recycle_count, "size": recycle_size}

        # Windows Update cache
        update_path = os.path.join(
            os.environ.get("WINDIR", "C:\\Windows"),
            "SoftwareDistribution", "Download"
        )
        update_size = 0
        update_count = 0
        if os.path.exists(update_path):
            for root, dirs, files in os.walk(update_path):
                for f in files:
                    try:
                        update_size += os.path.getsize(os.path.join(root, f))
                        update_count += 1
                    except Exception:
                        continue
        estimates["windows_update"] = {"count": update_count, "size": update_size}

        # Thumbnail cache
        thumb_path = os.path.join(
            os.environ.get("LOCALAPPDATA", ""),
            "Microsoft", "Windows", "Explorer"
        )
        thumb_size = 0
        thumb_count = 0
        if os.path.exists(thumb_path):
            for root, dirs, files in os.walk(thumb_path):
                for f in files:
                    if f.endswith(".db") or "thumbcache" in f.lower():
                        try:
                            thumb_size += os.path.getsize(os.path.join(root, f))
                            thumb_count += 1
                        except Exception:
                            continue
        estimates["thumbnail_cache"] = {"count": thumb_count, "size": thumb_size}

        return estimates
