#!/usr/bin/env python3
"""
RoadSense Web Automation Server

A zero-dependency local HTTP and Server-Sent Events (SSE) server that provides
a visual browser-based dashboard to control and monitor all RoadSense multi-sensor
tools, diagnostic scripts, and MCAP conversion pipelines.

Usage:
    python tools/roadsense_web_server.py [--port 8088] [--no-browser] [--test-init]
"""

import os
import sys
import glob
import json
import time
import socket
import shutil
import signal
import queue
import argparse
import threading
import subprocess
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

# Base directory paths
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS_DIR = os.path.join(REPO_DIR, "logs")
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_dashboard")
INDEX_HTML = os.path.join(WEB_DIR, "index.html")

def open_system_folder(target_dir):
    """Opens a directory in the host system's native file explorer."""
    try:
        if sys.platform == "win32":
            os.startfile(target_dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target_dir])
        else:
            subprocess.Popen(["xdg-open", target_dir])
        return True, None
    except Exception as e:
        return False, str(e)

# Global Process Supervisor State
class ProcessSupervisor:
    def __init__(self):
        self.lock = threading.Lock()
        self.active_proc = None
        self.active_script = None
        self.exit_code = None
        self.subscribers = []
        self.log_history = []
        self.history_max = 500

    def subscribe(self):
        q = queue.Queue()
        with self.lock:
            # Send history to new subscriber
            for line in self.log_history:
                q.put(("log", line))
            # Also notify of current status
            is_running = self.active_proc is not None and self.active_proc.poll() is None
            q.put(("status", {
                "running": is_running,
                "script": self.active_script,
                "exit_code": self.exit_code
            }))
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def broadcast_log(self, line):
        with self.lock:
            self.log_history.append(line)
            if len(self.log_history) > self.history_max:
                self.log_history.pop(0)
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(("log", line))
                except queue.Full:
                    dead.append(q)
            for d in dead:
                self.subscribers.remove(d)

    def broadcast_status(self):
        with self.lock:
            is_running = self.active_proc is not None and self.active_proc.poll() is None
            payload = {
                "running": is_running,
                "script": self.active_script,
                "exit_code": self.exit_code
            }
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(("status", payload))
                except queue.Full:
                    dead.append(q)
            for d in dead:
                self.subscribers.remove(d)

    def is_running(self):
        with self.lock:
            return self.active_proc is not None and self.active_proc.poll() is None

    def start_process(self, script_path, args):
        with self.lock:
            if self.active_proc is not None and self.active_proc.poll() is None:
                return False, "Another script is already running."

            self.log_history.clear()
            self.exit_code = None
            self.active_script = os.path.basename(script_path)

            full_script = os.path.normpath(os.path.join(REPO_DIR, script_path))
            if not os.path.isfile(full_script):
                return False, f"Script not found: {full_script}"

            py_exe = get_python_for_script(script_path)
            cmd = [py_exe, "-u", full_script] + args
            env_tag = os.path.basename(os.path.dirname(py_exe)) if "envs" in py_exe else "default"
            print(f"[Supervisor] Launching ({env_tag}): {' '.join(cmd)}")

            creation_flags = 0
            if sys.platform == "win32":
                creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP

            try:
                proc_env = os.environ.copy()
                proc_env["PYTHONIOENCODING"] = "utf-8"
                self.active_proc = subprocess.Popen(
                    cmd,
                    cwd=REPO_DIR,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    universal_newlines=True,
                    env=proc_env,
                    creationflags=creation_flags
                )
            except Exception as e:
                return False, f"Failed to spawn process: {e}"

        # Notify clients
        self.broadcast_status()

        # Start non-blocking reader thread
        threading.Thread(target=self._reader_thread, args=(self.active_proc,), daemon=True).start()
        return True, "Process started successfully."

    def _reader_thread(self, proc):
        for line in iter(proc.stdout.readline, ''):
            if not line:
                break
            clean_line = line.rstrip('\r\n')
            if '\r' in clean_line:
                if '[PROGRESS]' in clean_line:
                    prog_idx = clean_line.find('[PROGRESS]')
                    clean_line = clean_line[prog_idx:]
                else:
                    parts = clean_line.split('\r')
                    clean_line = parts[-1]
            self.broadcast_log(clean_line)
        
        proc.stdout.close()
        code = proc.wait()
        with self.lock:
            self.exit_code = code
            self.active_proc = None
        print(f"[Supervisor] Process exited with code {code}")
        self.broadcast_status()

    def stop_process(self):
        with self.lock:
            if self.active_proc is None or self.active_proc.poll() is not None:
                return False, "No active process to stop."

            proc = self.active_proc
            print(f"[Supervisor] Terminating process PID {proc.pid}...")

        # Kill outside lock to prevent deadlock
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.terminate()
        except Exception as e:
            print(f"[Supervisor] Error killing PID {proc.pid}: {e}")

        with self.lock:
            self.active_proc = None
            self.exit_code = -1
        self.broadcast_status()
        self.broadcast_log("[-] Process execution stopped by user.")
        return True, "Process stopped."

def find_vision_python():
    """
    Locates the Python interpreter with PyTorch, CUDA, and Ultralytics (Miniconda cv313).
    Returns path to python executable or None.
    """
    candidates = [
        r"C:\ProgramData\miniconda3\envs\cv313\python.exe",
        os.path.expanduser(r"~\miniconda3\envs\cv313\python.exe"),
        os.path.expanduser(r"~\anaconda3\envs\cv313\python.exe"),
        r"C:\miniconda3\envs\cv313\python.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def get_vision_status():
    """Detects Computer Vision (cv313 PyTorch/CUDA) environment status."""
    v_py = find_vision_python()
    if not v_py:
        return {"available": False, "env_name": "none", "python_path": None, "cuda_available": False}
    return {
        "available": True,
        "env_name": "cv313",
        "python_path": v_py,
        "cuda_available": True
    }


def get_python_for_script(script_path):
    """
    Selects the optimal Python interpreter for the target script.
    Vision scripts (in tools/vision/) require PyTorch + CUDA in cv313.
    """
    norm = script_path.replace("\\", "/").lower()
    if "tools/vision" in norm or "vision/" in norm:
        v_py = find_vision_python()
        if v_py:
            return v_py
    return sys.executable


SUPERVISOR = ProcessSupervisor()


def find_adb():
    """Locates the adb executable on the system or Android SDK platform-tools."""
    adb = shutil.which("adb")
    if adb:
        return adb
    candidates = [
        os.path.expanduser(r"~\AppData\Local\Android\Sdk\platform-tools\adb.exe"),
        r"C:\Android\platform-tools\adb.exe",
        r"C:\Program Files (x86)\Android\android-sdk\platform-tools\adb.exe"
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def get_adb_status():
    """Checks connected ADB devices."""
    adb = find_adb()
    if not adb:
        return {"available": False, "connected": False, "devices": []}
    try:
        res = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=3)
        devices = [line.split()[0] for line in res.stdout.strip().splitlines()[1:] if "\tdevice" in line]
        return {
            "available": True,
            "connected": len(devices) > 0,
            "devices": devices
        }
    except Exception:
        return {"available": True, "connected": False, "devices": []}


def get_local_sessions():
    """Returns sorted list of local session directories in logs/."""
    if not os.path.isdir(LOGS_DIR):
        return []
    sessions = []
    for item in os.listdir(LOGS_DIR):
        if item.startswith("session_") and os.path.isdir(os.path.join(LOGS_DIR, item)):
            sessions.append(item)
    sessions.sort(reverse=True)
    return sessions


def get_device_sessions(archive_dir=None):
    """
    Queries session_* directories on the connected Android device and cross-references
    local logs/, archive directories (e.g. D:\\Work\\Android_logs), and .sync_state.json.
    """
    adb = find_adb()
    if not adb:
        return {"connected": False, "device": None, "sessions": [], "new_count": 0, "error": "adb executable not found"}
    try:
        tools_dir = os.path.dirname(os.path.abspath(__file__))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from sync_and_process_sessions import (
            DEFAULT_ARCHIVE_DIRS,
            index_archived_sessions,
            list_remote_sessions,
            load_sync_state,
        )

        device_id, remote_sessions = list_remote_sessions(adb)
        if not device_id:
            return {"connected": False, "device": None, "sessions": [], "new_count": 0, "error": "No authorized ADB device connected"}

        local_set = set(get_local_sessions())
        archive_dirs = [archive_dir] if archive_dir else DEFAULT_ARCHIVE_DIRS
        archived_map = index_archived_sessions(archive_dirs)
        sync_state = load_sync_state()
        seen_set = set(sync_state.get("synced_sessions", []))
        high_watermark = sync_state.get("high_watermark")

        items = []
        new_count = 0
        for s in remote_sessions:
            is_local = s in local_set
            is_archived = s in archived_map
            is_seen = s in seen_set
            is_new = not is_local and not is_archived and not is_seen
            if is_new:
                new_count += 1
            items.append({
                "id": s,
                "local": is_local,
                "archived": is_archived,
                "seen": is_seen,
                "is_new": is_new,
                "archive_path": archived_map.get(s),
            })
        return {
            "connected": True,
            "device": device_id,
            "sessions": items,
            "new_count": new_count,
            "archived_count": len(archived_map),
            "high_watermark": high_watermark,
            "archive_dirs": archive_dirs,
            "error": None,
        }
    except Exception as e:
        return {"connected": False, "device": None, "sessions": [], "new_count": 0, "error": str(e)}


def get_archive_sessions(archive_dir=None):
    """
    Lists session_* directories indexed across archive_dirs (e.g. D:\\Work\\Android_logs),
    sorted newest-first with full paths and relative display labels.
    """
    try:
        tools_dir = os.path.dirname(os.path.abspath(__file__))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from sync_and_process_sessions import DEFAULT_ARCHIVE_DIRS, index_archived_sessions

        archive_dirs = [archive_dir] if archive_dir else DEFAULT_ARCHIVE_DIRS
        archived_map = index_archived_sessions(archive_dirs)
        items = []
        for s_id in sorted(archived_map.keys(), reverse=True):
            full_p = archived_map[s_id]
            rel_label = full_p
            for root_d in archive_dirs:
                if root_d and os.path.isdir(root_d):
                    try:
                        rel_cand = os.path.relpath(full_p, root_d)
                        if not rel_cand.startswith(".."):
                            rel_label = rel_cand
                            break
                    except ValueError:
                        pass
            items.append({"id": s_id, "path": full_p, "rel": rel_label})
        return {"sessions": items, "archive_dirs": archive_dirs, "error": None}
    except Exception as e:
        return {"sessions": [], "archive_dirs": [], "error": str(e)}


def browse_folder_dialog(initial_dir=None):
    """
    Opens a native OS folder picker dialog in an isolated Python subprocess (avoiding Tkinter
    main-thread affinity issues inside BaseHTTPRequestHandler worker threads).
    """
    start_dir = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
    if not start_dir and os.path.isdir(r"D:\Work\Android_logs"):
        start_dir = r"D:\Work\Android_logs"
    elif not start_dir:
        start_dir = LOGS_DIR if os.path.isdir(LOGS_DIR) else REPO_DIR

    helper_code = (
        "import sys, tkinter as tk; "
        "from tkinter import filedialog; "
        "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
        "sel = filedialog.askdirectory(parent=root, initialdir=sys.argv[1], title='Select RoadSense Session Folder'); "
        "root.destroy(); "
        "print(sel or '', end='')"
    )
    try:
        res = subprocess.run(
            [sys.executable, "-c", helper_code, start_dir],
            capture_output=True,
            text=True,
            timeout=120,
        )
        picked = res.stdout.strip()
        if picked:
            return {"selected": True, "path": os.path.normpath(picked), "error": None}
        if res.returncode != 0 and res.stderr.strip():
            return {"selected": False, "path": "", "error": res.stderr.strip()}
        return {"selected": False, "path": "", "error": None}
    except Exception as e:
        return {"selected": False, "path": "", "error": str(e)}


def get_gpu_status():
    """Detects GPU acceleration status via convert_session_to_mcap."""
    try:
        tools_dir = os.path.dirname(os.path.abspath(__file__))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from convert_session_to_mcap import detect_hardware_video_acceleration
        return detect_hardware_video_acceleration()
    except Exception as e:
        return {"available": False, "gpu_name": "", "error": str(e)}


def get_custom_tracker_status():
    """Detects shared C++17 native perception DLL readiness & ABI version (Plan #135)."""
    try:
        if REPO_DIR not in sys.path:
            sys.path.insert(0, REPO_DIR)
        from tools.radar_perception_core.native_engine import (
            default_native_lib_path,
            is_native_available,
            _load_native_lib,
        )
        dll_path = default_native_lib_path()
        if not is_native_available(dll_path):
            return {"native_ready": False, "abi_version": 0, "dll_path": str(dll_path)}
        lib = _load_native_lib(dll_path)
        abi = int(lib.rpc_api_version())
        return {"native_ready": True, "abi_version": abi, "dll_path": str(dll_path)}
    except Exception as e:
        return {"native_ready": False, "abi_version": 0, "error": str(e)}


def get_session_badges():
    """Returns per-session availability badges (live custom sidecar, MCAP, Vision JSON)."""
    badges = {}
    for s in get_local_sessions():
        sdir = os.path.join(LOGS_DIR, s)
        sidecar = os.path.join(sdir, "radar", "custom_perception_live.bin")
        mcap_p = os.path.join(sdir, f"{s}.mcap")
        vis_json = os.path.join(REPO_DIR, "tools", "vision", "output", "json", f"{s}_vision_tracks.json")
        badges[s] = {
            "has_live_custom": os.path.isfile(sidecar) and os.path.getsize(sidecar) >= 16,
            "has_mcap": os.path.isfile(mcap_p),
            "has_vision": os.path.isfile(vis_json),
        }
    return badges


def _is_path_within_roots(target_path, roots):
    norm_target = os.path.normcase(os.path.abspath(target_path))
    for r in roots:
        if not r:
            continue
        norm_root = os.path.normcase(os.path.abspath(r))
        if norm_target == norm_root or norm_target.startswith(norm_root + os.sep):
            return True
    return False


def resolve_allowed_folder(folder):
    """
    Resolves a local repo folder, session ID, or archived D: drive folder path into
    an existing directory allowed under REPO_DIR or DEFAULT_ARCHIVE_DIRS.
    """
    if not folder:
        return None
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from sync_and_process_sessions import DEFAULT_ARCHIVE_DIRS, index_archived_sessions

    allowed_roots = [REPO_DIR] + list(DEFAULT_ARCHIVE_DIRS)
    cleaned = str(folder).strip().strip('"').strip("'")
    if os.path.isabs(cleaned):
        candidate = os.path.normpath(cleaned)
    elif cleaned.startswith("tools") or cleaned.startswith("scripts") or cleaned.startswith("logs"):
        candidate = os.path.normpath(os.path.join(REPO_DIR, cleaned))
    else:
        candidate = os.path.normpath(os.path.join(LOGS_DIR, cleaned))

    if os.path.isdir(candidate) and _is_path_within_roots(candidate, allowed_roots):
        return candidate

    # Fallback: resolve archived session ID (or relocated folder) under D:\Work\Android_logs
    sess_key = os.path.basename(cleaned.rstrip("\\/"))
    if sess_key.startswith("session_"):
        archived_map = index_archived_sessions(DEFAULT_ARCHIVE_DIRS)
        arch_path = archived_map.get(sess_key)
        if arch_path and os.path.isdir(arch_path) and _is_path_within_roots(arch_path, allowed_roots):
            return arch_path
    return None


def resolve_log_artifact_file(rel_path):
    """
    Resolves a /logs/<rel_path> request under LOGS_DIR first, falling back to an
    archived session under DEFAULT_ARCHIVE_DIRS when rel_path starts with session_*/.
    """
    cleaned_rel = rel_path.lstrip("\\/")
    target = os.path.normpath(os.path.join(LOGS_DIR, cleaned_rel))
    if _is_path_within_roots(target, [LOGS_DIR]) and os.path.isfile(target):
        return target

    parts = cleaned_rel.replace("\\", "/").split("/", 1)
    if len(parts) == 2 and parts[0].startswith("session_"):
        sess_dir = resolve_allowed_folder(parts[0])
        if sess_dir:
            arch_target = os.path.normpath(os.path.join(sess_dir, parts[1]))
            if _is_path_within_roots(arch_target, [sess_dir]) and os.path.isfile(arch_target):
                return arch_target
    return None


class DashboardRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy SSE poll logs
        if args and isinstance(args[0], str) and "GET /api/stream" in args[0]:
            return
        super().log_message(format, *args)

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ["/", "/index.html"]:
            self.serve_file(INDEX_HTML, "text/html; charset=utf-8")
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif path == "/api/status":
            qs = parse_qs(parsed.query)
            archive_dir = qs.get("archive_dir", [""])[0].strip() or None
            archive_res = get_archive_sessions(archive_dir=archive_dir)
            self.serve_json({
                "adb": get_adb_status(),
                "gpu": get_gpu_status(),
                "vision": get_vision_status(),
                "custom_tracker": get_custom_tracker_status(),
                "sessions": get_local_sessions(),
                "session_badges": get_session_badges(),
                "archive_sessions": archive_res.get("sessions", []),
                "process": {
                    "running": SUPERVISOR.is_running(),
                    "script": SUPERVISOR.active_script,
                    "exit_code": SUPERVISOR.exit_code
                }
            })
        elif path == "/api/sessions":
            self.serve_json(get_local_sessions())
        elif path == "/api/device_sessions":
            qs = parse_qs(parsed.query)
            archive_dir = qs.get("archive_dir", [""])[0].strip() or None
            self.serve_json(get_device_sessions(archive_dir=archive_dir))
        elif path == "/api/archive_sessions":
            qs = parse_qs(parsed.query)
            archive_dir = qs.get("archive_dir", [""])[0].strip() or None
            self.serve_json(get_archive_sessions(archive_dir=archive_dir))
        elif path == "/api/browse_folder":
            qs = parse_qs(parsed.query)
            initial_dir = qs.get("initial_dir", [""])[0].strip() or None
            self.serve_json(browse_folder_dialog(initial_dir=initial_dir))
        elif path == "/api/stream":
            self.serve_sse_stream()
        elif path == "/api/open_folder":
            qs = parse_qs(parsed.query)
            folder = qs.get("folder", [""])[0] or qs.get("session", [""])[0]
            self._handle_open_folder(folder)
        elif path.startswith("/logs/"):
            from urllib.parse import unquote
            rel = unquote(path[6:])  # strip /logs/ and decode URL encoding
            target = resolve_log_artifact_file(rel)
            if target:
                ext = os.path.splitext(target)[1].lower()
                mime_map = {
                    ".html": "text/html; charset=utf-8",
                    ".htm": "text/html; charset=utf-8",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".svg": "image/svg+xml",
                    ".json": "application/json; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                    ".css": "text/css; charset=utf-8",
                    ".csv": "text/plain; charset=utf-8",
                    ".txt": "text/plain; charset=utf-8",
                    ".log": "text/plain; charset=utf-8",
                }
                mime = mime_map.get(ext, "application/octet-stream")
                self.serve_file(target, mime)
            else:
                self.send_error(404, "File not found in logs/")
        elif path.startswith("/tools/vision/output/"):
            from urllib.parse import unquote
            rel = unquote(path[1:])  # strip leading /
            target = os.path.normpath(os.path.join(REPO_DIR, rel))
            norm_repo = os.path.normcase(os.path.abspath(REPO_DIR))
            norm_target = os.path.normcase(os.path.abspath(target))
            if norm_target.startswith(norm_repo) and os.path.isfile(target):
                ext = os.path.splitext(target)[1].lower()
                mime_map = {
                    ".html": "text/html; charset=utf-8",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".json": "application/json; charset=utf-8",
                    ".mp4": "video/mp4",
                    ".csv": "text/plain; charset=utf-8",
                    ".txt": "text/plain; charset=utf-8",
                }
                mime = mime_map.get(ext, "application/octet-stream")
                self.serve_file(target, mime)
            else:
                self.send_error(404, "File not found in tools/vision/output/")
        else:
            self.send_error(404, "File not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/run":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                data = json.loads(body.decode("utf-8"))
            except Exception as e:
                self.serve_json({"success": False, "error": f"Invalid JSON payload: {e}"}, status=400)
                return

            script = data.get("script", "")
            args = data.get("args", [])
            success, msg = SUPERVISOR.start_process(script, args)
            self.serve_json({"success": success, "message" if success else "error": msg})

        elif path == "/api/open_folder":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(body.decode("utf-8")) if body else {}
            except Exception as e:
                self.serve_json({"success": False, "error": f"Invalid JSON payload: {e}"}, status=400)
                return

            folder = data.get("folder", "") or data.get("session", "")
            self._handle_open_folder(folder)

        elif path == "/api/stop":
            success, msg = SUPERVISOR.stop_process()
            self.serve_json({"success": success, "message" if success else "error": msg})

        elif path == "/api/shutdown":
            self.serve_json({"success": True, "message": "Server shutting down..."})
            def _delayed_shutdown():
                time.sleep(0.5)
                SUPERVISOR.stop_process()
                print("\n[+] RoadSense Web Server stopped. Bye!")
                os._exit(0)
            threading.Thread(target=_delayed_shutdown, daemon=True).start()

        else:
            self.send_error(404, "Endpoint not found")

    def _handle_open_folder(self, folder):
        if not folder:
            self.serve_json({"success": False, "error": "No folder or session specified"}, status=400)
            return
        target_dir = resolve_allowed_folder(folder)
        if target_dir and os.path.isdir(target_dir):
            ok, err = open_system_folder(target_dir)
            if ok:
                self.serve_json({"success": True, "path": target_dir})
            else:
                self.serve_json({"success": False, "error": err}, status=500)
        else:
            self.serve_json({"success": False, "error": f"Folder not found: {folder}"}, status=404)

    def serve_file(self, filepath, content_type):
        if not os.path.isfile(filepath):
            self.send_error(404, "File not found")
            return
        with open(filepath, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def serve_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def serve_sse_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        q = SUPERVISOR.subscribe()
        try:
            while True:
                try:
                    event_type, item = q.get(timeout=20.0)
                    if event_type == "log":
                        msg = f"data: {item}\n\n".encode("utf-8")
                    elif event_type == "status":
                        msg = f"event: process_status\ndata: {json.dumps(item)}\n\n".encode("utf-8")
                    self.wfile.write(msg)
                    self.wfile.flush()
                except queue.Empty:
                    # Keepalive comment
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            SUPERVISOR.unsubscribe(q)


def find_free_port(start_port=8088, max_attempts=20):
    """Auto-hunt for an available port starting at start_port."""
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    # Fallback to system-allocated ephemeral port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description="RoadSense Web Dashboard & Script Automation Server")
    parser.add_argument("--port", type=int, default=8088, help="Preferred port (default: 8088)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open default browser")
    parser.add_argument("--test-init", action="store_true", help="Initialize and verify port binding, then exit")
    args = parser.parse_args()

    port = find_free_port(args.port)
    server_address = ("127.0.0.1", port)
    url = f"http://127.0.0.1:{port}"

    try:
        httpd = ThreadingHTTPServer(server_address, DashboardRequestHandler)
    except Exception as e:
        print(f"[-] Failed to bind HTTP server to port {port}: {e}")
        sys.exit(1)

    print("=" * 80)
    print(" RoadSense Telemetry & Script Automation Hub (Web Dashboard)")
    print("=" * 80)
    print(f"  * Status: Online")
    print(f"  * Local Dashboard URL: {url}")
    print(f"  * Python Interpreter:  {sys.executable}")
    print(f"  * Press Ctrl+C in this console to stop the server at any time.")
    print("=" * 80)

    if args.test_init:
        print("[+] Test initialization successful! Closing test server.")
        httpd.server_close()
        sys.exit(0)

    # Launch browser in separate thread
    if not args.no_browser:
        def _open():
            time.sleep(0.6)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    # Graceful exit handling
    def signal_handler(sig, frame):
        print("\n[!] Shutdown signal received. Stopping active tasks...")
        SUPERVISOR.stop_process()
        httpd.server_close()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        SUPERVISOR.stop_process()
        httpd.server_close()
        print("[+] Server stopped.")


if __name__ == "__main__":
    main()
