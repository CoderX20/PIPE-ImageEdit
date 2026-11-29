"""Windows process-tree ownership using non-inheritable Job Object handles."""

import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock

import psutil

from pipe_engine.core.errors import EngineError

if os.name == "nt":
    api = c.WinDLL("kernel32", use_last_error=True)

    def bind(name, result, *args):
        call = getattr(api, name)
        call.argtypes, call.restype = args, result
        return call

    create = bind("CreateJobObjectW", w.HANDLE, c.c_void_p, w.LPCWSTR)
    configure = bind("SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
    assign = bind("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    close = bind("CloseHandle", w.BOOL, w.HANDLE)
    open_job = bind("OpenJobObjectW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
    current = bind("GetCurrentProcess", w.HANDLE)
    belongs = bind("IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, c.POINTER(w.BOOL))
    snapshot = bind("CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)
    open_thread = bind("OpenThread", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    resume = bind("ResumeThread", w.DWORD, w.HANDLE)

    class Basic(c.Structure):
        _fields_ = [("processTime", c.c_int64), ("jobTime", c.c_int64), ("flags", w.DWORD),
                    ("minWorkingSet", c.c_size_t), ("maxWorkingSet", c.c_size_t),
                    ("activeProcesses", w.DWORD), ("affinity", c.c_size_t),
                    ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class Extended(c.Structure):
        _fields_ = [("basic", Basic), ("io", c.c_uint64 * 6),
                    ("processMemory", c.c_size_t), ("jobMemory", c.c_size_t),
                    ("peakProcessMemory", c.c_size_t), ("peakJobMemory", c.c_size_t)]

    class ThreadEntry(c.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("thread", w.DWORD),
                    ("owner", w.DWORD), ("basePriority", w.LONG), ("deltaPriority", w.LONG),
                    ("flags", w.DWORD)]

    first = bind("Thread32First", w.BOOL, w.HANDLE, c.POINTER(ThreadEntry))
    advance = bind("Thread32Next", w.BOOL, w.HANDLE, c.POINTER(ThreadEntry))


def worker_command(kind, *args):
    if getattr(sys, "frozen", False):
        return [sys.executable, kind, *map(str, args)]
    entry = Path(__file__).resolve().parents[2] / "pipe_main.py"
    return [sys.executable, "-B", str(entry), kind, *map(str, args)]


def verify_owner(pid, created, name):
    if os.name != "nt" or not name:
        raise EngineError("OWNERSHIP_FAILED", "Managed mode requires a Windows owner Job")
    try:
        owner = psutil.Process(pid)
        if abs(owner.create_time() - created) > 0.001 or not owner.is_running():
            raise OSError("Owner identity does not match")
        handle = open_job(4, False, name)
        if not handle:
            raise c.WinError(c.get_last_error())
        try:
            found = w.BOOL()
            if not belongs(current(), handle, c.byref(found)) or not found.value:
                raise OSError("PIPE is outside the owner's Job")
        finally:
            close(handle)
        return owner
    except (OSError, psutil.Error) as error:
        raise EngineError("OWNERSHIP_FAILED", str(error)) from error


def resume_primary(pid):
    handle = snapshot(4, 0)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        entry = ThreadEntry()
        entry.size = c.sizeof(entry)
        more = first(handle, c.byref(entry))
        while more:
            if entry.owner == pid:
                thread = open_thread(2, False, entry.thread)
                if not thread:
                    raise c.WinError(c.get_last_error())
                try:
                    if resume(thread) == 0xffffffff:
                        raise c.WinError(c.get_last_error())
                    return
                finally:
                    close(thread)
            more = advance(handle, c.byref(entry))
        raise OSError("Suspended primary thread was not found")
    finally:
        close(handle)


class ProcessTree:
    def __init__(self, args, *, name=None, **kwargs):
        self.lock = Lock()
        self.job = None
        self.child = None
        try:
            if os.name == "nt":
                self.job = create(None, name)
                if not self.job:
                    raise c.WinError(c.get_last_error())
                limit = Extended()
                limit.basic.flags = 0x2000
                if not configure(self.job, 9, c.byref(limit), c.sizeof(limit)):
                    raise c.WinError(c.get_last_error())
                self.child = subprocess.Popen(args, creationflags=0x4 | 0x08000000, **kwargs)
                if not assign(self.job, int(self.child._handle)):
                    raise c.WinError(c.get_last_error())
                resume_primary(self.child.pid)
            else:
                self.child = subprocess.Popen(args, start_new_session=True, **kwargs)
        except OSError as error:
            if self.child is not None:
                self.child.kill()
                self.child.wait()
            self.terminate()
            raise EngineError("OWNERSHIP_FAILED", f"Could not establish worker ownership: {error}") from error

    def terminate(self):
        with self.lock:
            if self.job:
                close(self.job)
                self.job = None
            elif os.name != "nt" and self.child and self.child.poll() is None:
                import signal
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def finish(self):
        self.terminate()
        if self.child is not None:
            self.child.wait(timeout=10)
