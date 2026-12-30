"""The few Windows calls the server's side of the window needs, on private DLL handles (other code shares ctypes.windll
untyped). Cut down from Overarch's hub/winapi.py. Other programs are only looked at: their exe, arguments, folder and
ports. No console program is started for any of it."""
from __future__ import annotations

import ctypes
import msvcrt
import os
import struct
import subprocess
from ctypes import wintypes as W

QUERY, VM_READ = 0x1000, 0x0010  # PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_VM_READ
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_nt = ctypes.WinDLL("ntdll")
_sh = ctypes.WinDLL("shell32")
_ip = ctypes.WinDLL("iphlpapi")
_vp = ctypes.c_void_p


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD),
                ("szExeFile", W.WCHAR * 260)]


class _Basic(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
    _fields_ = [("time1", ctypes.c_int64), ("time2", ctypes.c_int64), ("flags", W.DWORD), ("min_ws", ctypes.c_size_t),
                ("max_ws", ctypes.c_size_t), ("active", W.DWORD), ("affinity", ctypes.c_size_t), ("prio", W.DWORD),
                ("sched", W.DWORD)]


class _StartupInfo(ctypes.Structure):  # STARTUPINFOEXW
    _fields_ = [("cb", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR),
                ("place", W.DWORD * 7), ("flags", W.DWORD), ("show", W.WORD), ("cb2", W.WORD), ("reserved2", _vp),
                ("std", W.HANDLE * 3), ("attributes", _vp)]


class _ProcessInfo(ctypes.Structure):  # PROCESS_INFORMATION
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class _Extended(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("basic", _Basic), ("io", ctypes.c_uint64 * 6), ("proc_mem", ctypes.c_size_t),
                ("job_mem", ctypes.c_size_t), ("peak1", ctypes.c_size_t), ("peak2", ctypes.c_size_t)]


def _sig(dll, name, args, res):
    f = getattr(dll, name)
    f.argtypes, f.restype = args, res


for _n, _a, _r in (
        ("CreateToolhelp32Snapshot", [W.DWORD, W.DWORD], W.HANDLE),
        ("Process32FirstW", [W.HANDLE, ctypes.POINTER(PROCESSENTRY32W)], W.BOOL),
        ("Process32NextW", [W.HANDLE, ctypes.POINTER(PROCESSENTRY32W)], W.BOOL),
        ("OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE), ("CloseHandle", [W.HANDLE], W.BOOL),
        ("GetExitCodeProcess", [W.HANDLE, ctypes.POINTER(W.DWORD)], W.BOOL),
        ("QueryFullProcessImageNameW", [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)], W.BOOL),
        ("ReadProcessMemory", [W.HANDLE, _vp, _vp, ctypes.c_size_t, _vp], W.BOOL),
        ("LocalFree", [_vp], _vp),
        ("CreateJobObjectW", [_vp, W.LPCWSTR], W.HANDLE),
        ("SetInformationJobObject", [W.HANDLE, ctypes.c_int, _vp, W.DWORD], W.BOOL),
        ("QueryInformationJobObject", [W.HANDLE, ctypes.c_int, _vp, W.DWORD, _vp], W.BOOL),
        ("GetCurrentProcess", [], W.HANDLE), ("TerminateProcess", [W.HANDLE, W.UINT], W.BOOL),
        ("WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
        ("DuplicateHandle", [W.HANDLE, W.HANDLE, W.HANDLE, _vp, W.DWORD, W.BOOL, W.DWORD], W.BOOL),
        ("InitializeProcThreadAttributeList", [_vp, W.DWORD, W.DWORD, ctypes.POINTER(ctypes.c_size_t)], W.BOOL),
        ("UpdateProcThreadAttribute", [_vp, W.DWORD, ctypes.c_size_t, _vp, ctypes.c_size_t, _vp, _vp], W.BOOL),
        ("DeleteProcThreadAttributeList", [_vp], None),
        ("CreateProcessW", [W.LPCWSTR, W.LPWSTR, _vp, _vp, W.BOOL, W.DWORD, _vp, W.LPCWSTR, _vp, _vp], W.BOOL),
        ("TerminateJobObject", [W.HANDLE, W.UINT], W.BOOL)):
    _sig(_k, _n, _a, _r)
_sig(_nt, "NtQueryInformationProcess", [W.HANDLE, ctypes.c_int, _vp, W.ULONG, ctypes.POINTER(W.ULONG)], ctypes.c_long)
_sig(_sh, "CommandLineToArgvW", [W.LPCWSTR, ctypes.POINTER(ctypes.c_int)], ctypes.POINTER(W.LPWSTR))
_sig(_ip, "GetExtendedTcpTable", [_vp, ctypes.POINTER(W.DWORD), W.BOOL, W.ULONG, ctypes.c_int, W.ULONG], W.DWORD)


# ---- processes -------------------------------------------------------------------------------------------------------
def processes() -> dict[int, tuple[str, int]]:
    """{pid: (exe file name in lower case, parent's pid)} of every process."""
    snap = _k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == W.HANDLE(-1).value:
        raise OSError("the process list could not be read")
    out = {}
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = _k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.szExeFile.lower(), e.th32ParentProcessID)
            ok = _k.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k.CloseHandle(snap)
    return out


def split_command_line(text: str) -> list[str]:
    if not text.strip():
        return []
    n = ctypes.c_int()
    p = _sh.CommandLineToArgvW(text, ctypes.byref(n))
    if not p:
        return []
    try:
        return [p[i] for i in range(n.value)]
    finally:
        _k.LocalFree(ctypes.cast(p, _vp))


def _command_line(h) -> str:
    size = W.ULONG(0)
    _nt.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(size))  # ProcessCommandLineInformation
    if not size.value:
        return ""
    buf = ctypes.create_string_buffer(size.value + 16)
    if _nt.NtQueryInformationProcess(h, 60, buf, size.value, ctypes.byref(size)) != 0:
        return ""
    length = struct.unpack_from("H", buf.raw, 0)[0]  # UNICODE_STRING: Length, MaximumLength, (pad), Buffer
    at = struct.unpack_from("P", buf.raw, ctypes.sizeof(_vp))[0]
    return ctypes.wstring_at(at, length // 2) if at and length else ""


def _folder(pid: int) -> str:
    """The folder a process works in ("" when Windows won't say), so that a bare "server.py" can be placed."""
    h = _k.OpenProcess(QUERY | VM_READ, False, pid)
    if not h:
        return ""
    try:
        def read(at, n):
            buf = ctypes.create_string_buffer(n)
            return buf.raw if at and _k.ReadProcessMemory(h, at, buf, n, None) else None
        info = (_vp * 6)()  # PROCESS_BASIC_INFORMATION; [1] is the PEB
        if _nt.NtQueryInformationProcess(h, 0, info, ctypes.sizeof(info), None) != 0 or not info[1]:
            return ""
        raw = read(info[1] + 0x20, 8)  # ProcessParameters, 64-bit layout
        raw = raw and read(struct.unpack("P", raw)[0] + 0x38, 16)  # CurrentDirectory.DosPath
        if not raw:
            return ""
        n, at = struct.unpack_from("H", raw, 0)[0], struct.unpack_from("P", raw, 8)[0]
        text = read(at, n) if n else None
        return text.decode("utf-16-le", "replace") if text else ""
    finally:
        _k.CloseHandle(h)


def process(pid: int) -> dict | None:
    """{pid, exe, argv, folder}, or None when it is gone or not ours to look at."""
    h = _k.OpenProcess(QUERY, False, pid)
    if not h:
        return None
    try:
        size = W.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        exe = buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
        argv = split_command_line(_command_line(h))
    finally:
        _k.CloseHandle(h)
    return {"pid": pid, "exe": exe, "argv": argv, "folder": _folder(pid)}


def alive(pid: int) -> bool:
    h = _k.OpenProcess(QUERY, False, pid)
    if not h:
        return False
    try:
        code = W.DWORD()
        return bool(_k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        _k.CloseHandle(h)


# ---- a job: what ends together ---------------------------------------------------------------------------------------
class Job:
    """Every process in it, and every process those start, ends when its last handle closes. This process has one, and
    so has the first process in it (Process): when this one ends, however it ends, the server gets the time to let go of
    the mouse and to end by itself (its stdin has ended too), and with it goes everything it started."""

    def __init__(self):
        self.h = _k.CreateJobObjectW(None, None)
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _k.SetInformationJobObject(self.h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            e = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise e

    def pids(self) -> set[int]:
        buf = ctypes.create_string_buffer(8 + 8 * 256)
        if not self.h or not _k.QueryInformationJobObject(self.h, 3, buf, len(buf), None):  # JobObjectBasicProcessIdList
            return set()
        n = struct.unpack_from("I", buf, 4)[0]
        return set(struct.unpack_from(f"{n}N", buf, 8))

    def end(self) -> None:
        if self.h:
            _k.TerminateJobObject(self.h, 1)

    def close(self) -> None:
        h, self.h = self.h, None
        if h:
            _k.CloseHandle(h)


class Process:
    """A program without a console window, with pipes for stdin, stdout and stderr, in a job from its first moment on.
    (subprocess can only put it in afterwards: if this process ended in between, it would stay behind.)"""

    def __init__(self, command: list[str], folder: str, env: dict[str, str], job: Job):
        ours, theirs, self.h = [], [], None
        try:
            for i in range(3):
                pair = os.pipe()  # (to read, to write), not inheritable
                ours.append(pair[i == 0])
                theirs.append(pair[i != 0])
            handles = (W.HANDLE * 3)(*(msvcrt.get_osfhandle(fd) for fd in theirs))
            for h in handles:
                os.set_handle_inheritable(h, True)
            size = ctypes.c_size_t()
            _k.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            attributes, jobs = ctypes.create_string_buffer(size.value), (W.HANDLE * 1)(job.h)
            if not _k.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                for what, value in ((0x20002, handles), (0x2000D, jobs)):  # ..._HANDLE_LIST, ..._JOB_LIST
                    if not _k.UpdateProcThreadAttribute(attributes, 0, what, value, ctypes.sizeof(value), None, None):
                        raise ctypes.WinError(ctypes.get_last_error())
                start, made = _StartupInfo(), _ProcessInfo()
                start.cb, start.flags, start.std = ctypes.sizeof(start), 0x100, handles  # STARTF_USESTDHANDLES
                start.attributes = ctypes.addressof(attributes)
                variables = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in env.items()) + "\0")
                if not _k.CreateProcessW(None, ctypes.create_unicode_buffer(subprocess.list2cmdline(command)), None, None,
                                         True, 0x08000000 | 0x00080000 | 0x00000400,  # no window, attributes, Unicode
                                         variables, folder, ctypes.byref(start), ctypes.byref(made)):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _k.DeleteProcThreadAttributeList(attributes)
            _k.CloseHandle(made.thread)
            self.h, self.pid = made.process, made.pid
            theirs_too = W.HANDLE()
            if not _k.DuplicateHandle(_k.GetCurrentProcess(), job.h, self.h, ctypes.byref(theirs_too), 0, False, 2):
                e = ctypes.WinError(ctypes.get_last_error())
                job.end()
                raise e
            self.stdin, self.stdout, self.stderr = (open(ours.pop(0), mode) for mode in ("wb", "rb", "rb"))
        finally:
            for fd in ours + theirs:
                os.close(fd)

    def wait(self) -> int:
        """Its exit code, once it has ended. Only for one thread: the handle is closed then."""
        code = W.DWORD()
        _k.WaitForSingleObject(self.h, 0xFFFFFFFF)
        _k.GetExitCodeProcess(self.h, ctypes.byref(code))
        _k.CloseHandle(self.h)
        self.h = None
        return ctypes.c_int32(code.value).value


# ---- ports -----------------------------------------------------------------------------------------------------------
def listeners(first: int, last: int) -> dict[int, int]:
    """{port: pid} of the programs listening on these IPv4 ports."""
    size = W.DWORD(0)
    _ip.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 3, 0)  # AF_INET, TCP_TABLE_OWNER_PID_LISTENER
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value + 1024)
        size = W.DWORD(len(buf))
        r = _ip.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 3, 0)
        if r == 0:
            out = {}
            for i in range(struct.unpack_from("I", buf, 0)[0]):
                _state, _addr, lport, _ra, _rp, pid = struct.unpack_from("6I", buf, 4 + i * 24)
                port = (lport & 0xFF) << 8 | (lport >> 8) & 0xFF
                if first <= port <= last:
                    out[port] = pid
            return dict(sorted(out.items()))
        if r != 122:  # ERROR_INSUFFICIENT_BUFFER
            break
    raise ctypes.WinError(r)
