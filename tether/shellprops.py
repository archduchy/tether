"""Taskbar identity through the shell's property store (ctypes COM): for the open window and for the shortcut file."""
from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes as W

_MODEL = "9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"  # System.AppUserModel.*: 2 command, 3 icon, 4 name, 5 id
_STORE = "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"  # IPropertyStore


class GUID(ctypes.Structure):
    _fields_ = [("b", ctypes.c_byte * 16)]


class PKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("p", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


def _guid(s: str) -> GUID:
    g = GUID()
    ctypes.memmove(g.b, uuid.UUID(s).bytes_le, 16)
    return g


def _put(store, values: dict) -> None:
    vt = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PKEY),
                                   ctypes.POINTER(PROPVARIANT))(vt[6])
    commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt[7])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])
    try:
        for pid in sorted(values, key=lambda k: k == 5):  # the id goes last: Windows reads the others when it changes
            buf = ctypes.create_unicode_buffer(values[pid])
            pv = PROPVARIANT(vt=31, p=ctypes.cast(buf, ctypes.c_void_p))
            hr = set_value(store, ctypes.byref(PKEY(_guid(_MODEL), pid)), ctypes.byref(pv))
            if hr < 0:
                raise OSError(f"property {pid}: {hr & 0xFFFFFFFF:#x}")
        if commit(store) < 0:
            raise OSError("properties not saved")
    finally:
        release(store)


def set_shortcut_id(lnk: str, app_id: str) -> None:
    ctypes.WinDLL("ole32").CoInitialize(None)
    store = ctypes.c_void_p()
    hr = ctypes.WinDLL("shell32").SHGetPropertyStoreFromParsingName(
        ctypes.c_wchar_p(lnk), None, 2, ctypes.byref(_guid(_STORE)), ctypes.byref(store))  # GPS_READWRITE
    if hr or not store:
        raise OSError(f"no property store: {hr & 0xFFFFFFFF:#x}")
    _put(store, {5: app_id})
