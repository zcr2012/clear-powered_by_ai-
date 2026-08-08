"""
Deep Disk Cleaner - FastAPI Server
REST API backend for disk scanning and cleaning operations.
"""

import os
import json
import time
import platform
import asyncio
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, BackgroundTasks, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from scanner import DiskScanner, FileCategory
from cleaner import DiskCleaner, CleanResult


# Global state
scanner = DiskScanner()
cleaner = DiskCleaner()
scan_lock = threading.Lock()


# Pydantic models
class ScanRequest(BaseModel):
    paths: List[str]


class CleanRequest(BaseModel):
    files: List[str]
    file_sizes: Dict[str, int] = {}   # {path: size_bytes} — avoids stat during deletion
    use_recycle_bin: bool = True


class CleanCategoryRequest(BaseModel):
    categories: Dict[str, List[str]]
    file_sizes: Dict[str, int] = {}   # {path: size_bytes} — avoids stat during deletion
    use_recycle_bin: bool = True


class LargeFilesRequest(BaseModel):
    min_size_mb: int = 100
    top_n: int = 50


class DuplicatesRequest(BaseModel):
    min_size_kb: int = 1024


class AnalyzeRequest(BaseModel):
    path: str
    max_depth: int = 3


# Background task storage
background_tasks: Dict[str, Any] = {}

# Clean task storage — maps task_id -> progress dict.
# Entries are evicted after TASK_TTL_SECONDS to prevent unbounded growth.
clean_tasks: Dict[str, Any] = {}
TASK_TTL_SECONDS = 300   # 5 minutes

_task_lock = threading.Lock()


def _evict_old_tasks():
    """Remove completed clean tasks older than TASK_TTL_SECONDS."""
    cutoff = time.time() - TASK_TTL_SECONDS
    with _task_lock:
        stale = [k for k, v in clean_tasks.items()
                 if v.get("status") == "complete" and v.get("created_at", 0) < cutoff]
        for k in stale:
            del clean_tasks[k]


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    yield


app = FastAPI(
    title="Deep Disk Cleaner",
    description="Professional disk cleaning and analysis tool",
    version="1.0.0",
    lifespan=lifespan,
)

# Determine the directory where static files are located
STATIC_DIR = Path(__file__).parent / "static"


# ========== API Routes ==========

@app.get("/api/disks")
async def get_disks():
    """Get list of available disk drives."""
    try:
        disks = scanner.get_disk_info()
        return {
            "disks": [
                {
                    "drive": d.drive,
                    "label": d.label,
                    "total": d.total,
                    "used": d.used,
                    "free": d.free,
                    "percent": d.percent,
                    "fs_type": d.fs_type,
                    "total_gb": round(d.total / (1024**3), 2),
                    "used_gb": round(d.used / (1024**3), 2),
                    "free_gb": round(d.free / (1024**3), 2),
                }
                for d in disks
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/scan/status")
async def get_scan_status():
    """Get current scan progress."""
    return scanner.get_scan_status()


@app.post("/api/scan/start")
async def start_scan(request: ScanRequest):
    """Start a disk scan."""
    with scan_lock:
        if scanner.progress.is_running:
            raise HTTPException(status_code=409, detail="Scan already in progress")

        # Validate and normalize paths
        valid_paths = []
        for path in request.paths:
            # Normalize: ensure drive paths like "C:" become "C:\\" on Windows
            normalized = os.path.normpath(path)
            if platform.system() == "Windows" and len(normalized) == 2 and normalized[1] == ":":
                normalized += "\\"
            if os.path.exists(normalized):
                valid_paths.append(normalized)

        if not valid_paths:
            raise HTTPException(status_code=400, detail="No valid paths to scan")

        def on_progress(progress):
            # Progress updates are stored on the scanner object
            pass

        scanner.start_scan(valid_paths, on_progress)

        return {"message": "Scan started", "paths": valid_paths}


@app.post("/api/scan/stop")
async def stop_scan():
    """Stop the current scan."""
    scanner.stop_scan()
    return {"message": "Scan stopped"}


@app.get("/api/scan/results")
async def get_scan_results():
    """Get scan results and summary."""
    if not scanner.progress.is_complete:
        return {"status": "incomplete", "message": "Scan not yet complete"}

    summary = scanner.get_scan_summary()
    junk_files = scanner.get_junk_files()

    # Group junk files by category for easier consumption
    junk_by_category: Dict[str, List[Dict]] = {}
    for f in junk_files:
        cat = f.category.value
        if cat not in junk_by_category:
            junk_by_category[cat] = []
        junk_by_category[cat].append({
            "path": f.path,
            "size": f.size,
            "size_mb": round(f.size / (1024 * 1024), 2),
            "modified": f.modified_time,
        })

    return {
        "status": "complete",
        "summary": summary,
        "junk_by_category": junk_by_category,
    }


@app.post("/api/clean/files")
async def clean_files(request: CleanRequest):
    """Start async delete job. Returns task_id immediately for progress polling."""
    _evict_old_tasks()
    task_id = str(uuid.uuid4())
    with _task_lock:
        clean_tasks[task_id] = {
            "status": "running",
            "files_cleaned": 0,
            "total_files": len(request.files),
            "size_cleaned": 0,
            "errors": [],
            "success": False,
            "partial_success": False,
            "files_skipped": 0,
            "created_at": time.time(),
        }

    def _run():
        task_cleaner = DiskCleaner()   # per-task instance — no shared state

        def _cb(progress):
            clean_tasks[task_id].update({
                "files_cleaned": progress.cleaned_files,
                "size_cleaned": progress.cleaned_size,
                "current_file": progress.current_file,
                "errors": list(progress.errors),
            })

        result = task_cleaner.delete_files(
            request.files, request.use_recycle_bin, callback=_cb,
            known_sizes=request.file_sizes,
        )
        clean_tasks[task_id].update({
            "status": "complete",
            "files_cleaned": result.files_cleaned,
            "files_skipped": result.files_skipped,
            "size_cleaned": result.size_cleaned,
            "size_cleaned_mb": round(result.size_cleaned / (1024 * 1024), 2),
            "size_cleaned_gb": round(result.size_cleaned / (1024 ** 3), 2),
            "errors": result.errors,
            "success": result.success,
            "partial_success": result.partial_success,
            "total_files": len(request.files),
        })

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"task_id": task_id, "total_files": len(request.files)}


@app.get("/api/clean/progress/{task_id}")
async def clean_progress(task_id: str):
    """Poll delete job progress."""
    if task_id not in clean_tasks:
        raise HTTPException(status_code=404, detail="Task not found")
    return clean_tasks[task_id]


@app.post("/api/clean/category")
async def clean_category(request: CleanCategoryRequest):
    """Start async category-clean job. Returns task_id immediately."""
    all_files: list = []
    for files in request.categories.values():
        all_files.extend(files)

    _evict_old_tasks()
    task_id = str(uuid.uuid4())
    with _task_lock:
        clean_tasks[task_id] = {
            "status": "running",
            "files_cleaned": 0,
            "total_files": len(all_files),
            "size_cleaned": 0,
            "errors": [],
            "success": False,
            "partial_success": False,
            "files_skipped": 0,
            "created_at": time.time(),
        }

    def _run():
        task_cleaner = DiskCleaner()   # per-task instance — no shared state

        def _cb(progress):
            clean_tasks[task_id].update({
                "files_cleaned": progress.cleaned_files,
                "size_cleaned": progress.cleaned_size,
                "current_file": progress.current_file,
                "errors": list(progress.errors),
            })

        result = task_cleaner.clean_system_junk(
            request.categories, request.use_recycle_bin, callback=_cb,
            known_sizes=request.file_sizes,
        )
        clean_tasks[task_id].update({
            "status": "complete",
            "files_cleaned": result.files_cleaned,
            "files_skipped": result.files_skipped,
            "size_cleaned": result.size_cleaned,
            "size_cleaned_mb": round(result.size_cleaned / (1024 * 1024), 2),
            "size_cleaned_gb": round(result.size_cleaned / (1024 ** 3), 2),
            "errors": result.errors,
            "success": result.success,
            "partial_success": result.partial_success,
            "total_files": len(all_files),
        })

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"task_id": task_id, "total_files": len(all_files)}


@app.post("/api/analyze/large-files")
async def analyze_large_files(request: LargeFilesRequest):
    """Find large files from scan results."""
    if not scanner.progress.is_complete:
        raise HTTPException(status_code=400, detail="No scan data available. Run a scan first.")

    large_files = scanner.find_large_files(
        min_size_mb=request.min_size_mb,
        top_n=request.top_n,
    )
    return {"large_files": large_files, "count": len(large_files)}


@app.post("/api/analyze/duplicates")
async def analyze_duplicates(request: DuplicatesRequest):
    """Find duplicate files (runs asynchronously)."""
    if not scanner.progress.is_complete:
        raise HTTPException(status_code=400, detail="No scan data available. Run a scan first.")

    task_id = f"duplicates_{int(time.time())}"

    def find_duplicates():
        try:
            result = scanner.find_duplicate_files(min_size_kb=request.min_size_kb)
            background_tasks[task_id] = {
                "status": "complete",
                "data": result,
                "count": len(result),
            }
        except Exception as e:
            background_tasks[task_id] = {
                "status": "error",
                "error": str(e),
            }

    thread = threading.Thread(target=find_duplicates, daemon=True)
    thread.start()

    background_tasks[task_id] = {"status": "running"}
    return {"task_id": task_id, "message": "Duplicate analysis started"}


@app.get("/api/analyze/duplicates/status/{task_id}")
async def get_duplicate_status(task_id: str):
    """Get status of duplicate analysis task."""
    if task_id not in background_tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    return background_tasks[task_id]


@app.post("/api/analyze/tree")
async def analyze_tree(request: AnalyzeRequest):
    """Get disk usage tree for visualization."""
    try:
        tree = scanner.get_disk_usage_tree(
            path=request.path,
            max_depth=request.max_depth,
        )
        return tree
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/estimate")
async def estimate_cleanable():
    """Estimate cleanable space on the system."""
    try:
        estimates = DiskCleaner.estimate_cleanable_space()
        results = {}
        total_savable = 0
        for category, data in estimates.items():
            results[category] = {
                "count": data["count"],
                "size": data["size"],
                "size_mb": round(data["size"] / (1024 * 1024), 2),
                "size_gb": round(data["size"] / (1024**3), 2),
            }
            total_savable += data["size"]

        return {
            "categories": results,
            "total_savable": total_savable,
            "total_savable_mb": round(total_savable / (1024 * 1024), 2),
            "total_savable_gb": round(total_savable / (1024**3), 2),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/system/info")
async def system_info():
    """Get system information."""
    try:
        import psutil
        cpu_count = psutil.cpu_count()
        cpu_percent = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        return {
            "platform": os.name,
            "processor": platform.processor(),
            "cpu_count": cpu_count,
            "cpu_percent": cpu_percent,
            "memory_total": memory.total,
            "memory_available": memory.available,
            "memory_percent": memory.percent,
            "memory_total_gb": round(memory.total / (1024**3), 2),
            "memory_available_gb": round(memory.available / (1024**3), 2),
            "hostname": platform.node(),
            "python_version": platform.python_version(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== Static File Serving ==========

# Serve static files
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Suppress 404 for favicon requests."""
    return Response(status_code=204)


@app.get("/")
async def serve_index():
    """Serve the main application page."""
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "Frontend not found. Please run with the static directory."}


def run_server(host: str = "127.0.0.1", port: int = 8000):
    """Run the server."""
    import uvicorn
    print(f"\n{'='*60}")
    print(f"  Deep Disk Cleaner")
    print(f"  {'='*60}")
    print(f"  Server started: http://{host}:{port}")
    print(f"  Press Ctrl+C to stop")
    print(f"{'='*60}\n")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    run_server()
