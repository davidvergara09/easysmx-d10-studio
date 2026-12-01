"""Pure-ctypes Windows HID and USB device discovery + overlapped MI_02 transport."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .protocol import (
    CONFIG_USAGE,
    CONFIG_USAGE_PAGE,
    DINPUT_PID,
    DINPUT_VID,
    REPORT_SIZE,
    XINPUT_PID,
    XINPUT_VID,
    assert_packet_safe,
)

DIGCF_PRESENT = 0x02
DIGCF_ALLCLASSES = 0x04
DIGCF_DEVICEINTERFACE = 0x10

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x01
FILE_SHARE_WRITE = 0x02
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0

_WIN32_LIBS: Optional[Tuple[Any, Any, Any]] = None


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


def _load_win32() -> Tuple[Any, Any, Any]:
    """Lazily load Win32 DLLs and bind ctypes prototypes (Windows only)."""
    global _WIN32_LIBS
    if _WIN32_LIBS is not None:
        return _WIN32_LIBS
    if sys.platform != "win32":
        raise OSError("Solo Windows")

    # Private WinDLL instances with use_last_error=True: ctypes snapshots the thread's
    # last-error right after each foreign call, so _last_error() is reliable even if
    # the interpreter runs other Win32 calls in between (plain GetLastError() is not).
    # Private instances also avoid clobbering argtypes on the shared ctypes.windll.
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    hid = ctypes.WinDLL("hid", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
    hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
    hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
    hid.HidP_GetCaps.restype = ctypes.c_long
    hid.HidD_SetNumInputBuffers.argtypes = [wintypes.HANDLE, wintypes.ULONG]
    hid.HidD_SetNumInputBuffers.restype = wintypes.BOOLEAN
    hid.HidD_GetProductString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
    hid.HidD_GetProductString.restype = wintypes.BOOLEAN

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(_GUID),
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiEnumDeviceInfo.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_SP_DEVINFO_DATA),
    ]
    setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SP_DEVINFO_DATA),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        wintypes.DWORD,
        ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
    ]
    kernel32.GetOverlappedResult.restype = wintypes.BOOL
    kernel32.CancelIo.argtypes = [wintypes.HANDLE]
    kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.CancelIoEx.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    _WIN32_LIBS = (setupapi, hid, kernel32)
    return _WIN32_LIBS


def _last_error() -> int:
    """Win32 last-error captured by ctypes for the most recent call on this thread."""
    return ctypes.get_last_error()

_DISCONNECT_WIN_ERRORS = {
    2,     # ERROR_FILE_NOT_FOUND
    5,     # ERROR_ACCESS_DENIED (device surprise-removed)
    6,     # ERROR_INVALID_HANDLE
    31,    # ERROR_GEN_FAILURE
    995,   # ERROR_OPERATION_ABORTED (unexpected)
    1167,  # ERROR_DEVICE_NOT_CONNECTED
}


class DeviceDisconnectedError(OSError):
    """Raised when the USB/HID handle becomes invalid (e.g. unplugged or switched to X-Input)."""


@dataclass
class DevicePresence:
    mode: str  # "dinput", "xinput", "dinput_no_mi02", "disconnected"
    mi02_path: Optional[str] = None
    usb_instances: List[str] = field(default_factory=list)


def find_mi02_path(
    vid: int = DINPUT_VID,
    pid: int = DINPUT_PID,
) -> Optional[str]:
    """Find the EasySMX D10 vendor configuration HID interface (MI_02, 0xFFA0)."""
    if sys.platform != "win32":
        return None
    setupapi, hid, kernel32 = _load_win32()
    needle = f"vid_{vid:04x}&pid_{pid:04x}"
    g = _GUID()
    hid.HidD_GetHidGuid(ctypes.byref(g))
    devs = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(g), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not devs or devs == INVALID_HANDLE_VALUE:
        return None
    try:
        idx = 0
        detail_cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            ifdata = _SP_DEVICE_INTERFACE_DATA()
            ifdata.cbSize = ctypes.sizeof(ifdata)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                devs, None, ctypes.byref(g), idx, ctypes.byref(ifdata)
            ):
                break
            idx += 1
            req = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                devs, ctypes.byref(ifdata), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue
            buf = ctypes.create_string_buffer(req.value)
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = detail_cb_size
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                devs, ctypes.byref(ifdata), buf, req.value, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if needle not in path.lower():
                continue
            h = kernel32.CreateFileW(
                path,
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                FILE_FLAG_OVERLAPPED,
                None,
            )
            if h == INVALID_HANDLE_VALUE:
                continue
            try:
                ppd = ctypes.c_void_p()
                caps = _HIDP_CAPS()
                if hid.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                    try:
                        hid.HidP_GetCaps(ppd, ctypes.byref(caps))
                    finally:
                        hid.HidD_FreePreparsedData(ppd)
                    if (
                        caps.UsagePage == CONFIG_USAGE_PAGE
                        and caps.Usage == CONFIG_USAGE
                        and caps.InputReportByteLength == REPORT_SIZE
                        and caps.OutputReportByteLength == REPORT_SIZE
                    ):
                        return path
            finally:
                kernel32.CloseHandle(h)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)
    return None


def scan_usb_controller_instances() -> List[str]:
    """List present USB device instances matching D10 D-Input or X-Input VID/PID."""
    if sys.platform != "win32":
        return []
    setupapi, _hid, _kernel32 = _load_win32()
    dinput_needle = f"vid_{DINPUT_VID:04x}&pid_{DINPUT_PID:04x}"
    xinput_needle = f"vid_{XINPUT_VID:04x}&pid_{XINPUT_PID:04x}"
    found: List[str] = []
    devs = setupapi.SetupDiGetClassDevsW(
        None, "USB", None, DIGCF_ALLCLASSES | DIGCF_PRESENT
    )
    if not devs or devs == INVALID_HANDLE_VALUE:
        return found
    try:
        idx = 0
        info = _SP_DEVINFO_DATA()
        info.cbSize = ctypes.sizeof(info)
        while setupapi.SetupDiEnumDeviceInfo(devs, idx, ctypes.byref(info)):
            idx += 1
            buf = ctypes.create_unicode_buffer(512)
            if setupapi.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), buf, 512, None):
                val = buf.value
                low = val.lower()
                if dinput_needle in low or xinput_needle in low:
                    found.append(val)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)
    return found


def scan_connection_state() -> DevicePresence:
    """Detect D10 USB mode: D-Input (with MI_02), X-Input, or disconnected."""
    if sys.platform != "win32":
        return DevicePresence(mode="disconnected")
    mi02 = find_mi02_path()
    instances = scan_usb_controller_instances()
    if mi02:
        return DevicePresence(mode="dinput", mi02_path=mi02, usb_instances=instances)
    lows = [s.lower() for s in instances]
    dinput_needle = f"vid_{DINPUT_VID:04x}&pid_{DINPUT_PID:04x}"
    xinput_needle = f"vid_{XINPUT_VID:04x}&pid_{XINPUT_PID:04x}"
    if any(dinput_needle in s for s in lows):
        return DevicePresence(mode="dinput_no_mi02", usb_instances=instances)
    if any(xinput_needle in s for s in lows):
        return DevicePresence(mode="xinput", usb_instances=instances)
    return DevicePresence(mode="disconnected", usb_instances=instances)


DEFAULT_DIAG_VIDS: Tuple[int, ...] = (DINPUT_VID, XINPUT_VID)
_RE_VID = re.compile(r"vid[_&](?:[0-9a-f]{4})?([0-9a-f]{4})", re.IGNORECASE)
_RE_PID = re.compile(r"pid[_&]([0-9a-f]{4})", re.IGNORECASE)
_RE_MI = re.compile(r"mi_([0-9a-f]{2})", re.IGNORECASE)


def parse_hid_path_ids(path: str) -> Tuple[Optional[int], Optional[int], Optional[int]]:
    """Extract (vid, pid, mi) integers from a Windows HID device interface path."""
    m_vid = _RE_VID.search(path)
    m_pid = _RE_PID.search(path)
    m_mi = _RE_MI.search(path)
    vid = int(m_vid.group(1), 16) if m_vid else None
    pid = int(m_pid.group(1), 16) if m_pid else None
    mi = int(m_mi.group(1), 16) if m_mi else None
    return vid, pid, mi


def shorten_hid_path(path: str) -> str:
    """Trim leading device namespace prefix and trailing GUID class suffix from HID path."""
    trimmed = path.strip()
    if trimmed.startswith("\\\\?\\"):
        trimmed = trimmed[4:]
    hash_guid_idx = trimmed.rfind("#{")
    if hash_guid_idx > 0 and trimmed.endswith("}"):
        trimmed = trimmed[:hash_guid_idx]
    return trimmed


def is_suspect_hid_interface(
    vid: Optional[int],
    pid: Optional[int],
    path: str,
    product_name: Optional[str] = None,
) -> bool:
    """Flag interfaces matching D10/Xbox VIDs or mentioning EasySMX / D10."""
    if vid in DEFAULT_DIAG_VIDS or (vid == DINPUT_VID and pid == DINPUT_PID) or (vid == XINPUT_VID and pid == XINPUT_PID):
        return True
    haystack = f"{path} {product_name or ''}".lower()
    return ("easysmx" in haystack) or ("d10" in haystack)


def normalize_and_sort_hid_entries(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return stably sorted HID interface records (suspect first, then VID/PID/MI/Usage/path)."""
    return sorted(
        entries,
        key=lambda e: (
            0 if e.get("suspect") else 1,
            e["vid"] if e.get("vid") is not None else 0x10000,
            e["pid"] if e.get("pid") is not None else 0x10000,
            e["mi"] if e.get("mi") is not None else 0x100,
            e["usage_page"] if e.get("usage_page") is not None else 0x10000,
            e["usage"] if e.get("usage") is not None else 0x10000,
            str(e.get("path") or ""),
        ),
    )


def _normalize_vid_filter(vid_filter: Optional[Any]) -> Set[int]:
    allowed: Set[int] = set(DEFAULT_DIAG_VIDS)
    if vid_filter is None:
        return allowed
    if isinstance(vid_filter, int) and not isinstance(vid_filter, bool):
        allowed.add(vid_filter & 0xFFFF)
        return allowed
    if isinstance(vid_filter, Iterable) and not isinstance(vid_filter, (str, bytes)):
        for item in vid_filter:
            if isinstance(item, int) and not isinstance(item, bool):
                allowed.add(item & 0xFFFF)
        return allowed
    raise ValueError(f"vid_filter inválido: {vid_filter!r}")


def _query_hid_readonly_caps(
    hid: Any, kernel32: Any, path: str
) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int], Optional[int], Optional[int]]:
    """Open HID path with dwDesiredAccess=0 ONLY (never GENERIC_WRITE) to inspect caps/product."""
    h = kernel32.CreateFileW(
        path,
        0,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if h == INVALID_HANDLE_VALUE:
        return None, None, None, None, None, None
    try:
        product_name: Optional[str] = None
        prod_buf = ctypes.create_unicode_buffer(128)
        if hid.HidD_GetProductString(h, prod_buf, ctypes.sizeof(prod_buf)):
            val = prod_buf.value.strip()
            if val:
                product_name = val

        usage_page: Optional[int] = None
        usage: Optional[int] = None
        in_len: Optional[int] = None
        out_len: Optional[int] = None
        feat_len: Optional[int] = None
        ppd = ctypes.c_void_p()
        if hid.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
            try:
                caps = _HIDP_CAPS()
                hid.HidP_GetCaps(ppd, ctypes.byref(caps))
                usage_page = int(caps.UsagePage)
                usage = int(caps.Usage)
                in_len = int(caps.InputReportByteLength)
                out_len = int(caps.OutputReportByteLength)
                feat_len = int(caps.FeatureReportByteLength)
            finally:
                hid.HidD_FreePreparsedData(ppd)
        return product_name, usage_page, usage, in_len, out_len, feat_len
    finally:
        kernel32.CloseHandle(h)


def _read_interface_path(buf: Any) -> str:
    """Read Windows UTF-16LE DevicePath string from SP_DEVICE_INTERFACE_DETAIL_DATA_W."""
    return ctypes.wstring_at(ctypes.addressof(buf) + 4)


def enumerate_hid_interfaces(
    vid_filter: Optional[Any] = None,
    include_all: bool = False,
) -> List[Dict[str, Any]]:
    """Read-only SetupAPI HID interface scan (dwDesiredAccess=0, zero writes)."""
    if sys.platform != "win32":
        return []
    allowed_vids = None if include_all else _normalize_vid_filter(vid_filter)
    setupapi, hid, kernel32 = _load_win32()
    g = _GUID()
    hid.HidD_GetHidGuid(ctypes.byref(g))
    devs = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(g), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not devs or devs == INVALID_HANDLE_VALUE:
        return []

    results: List[Dict[str, Any]] = []
    try:
        idx = 0
        detail_cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            ifdata = _SP_DEVICE_INTERFACE_DATA()
            ifdata.cbSize = ctypes.sizeof(ifdata)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                devs, None, ctypes.byref(g), idx, ctypes.byref(ifdata)
            ):
                break
            idx += 1
            req = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                devs, ctypes.byref(ifdata), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue
            buf = ctypes.create_string_buffer(req.value)
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = detail_cb_size
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                devs, ctypes.byref(ifdata), buf, req.value, None, None
            ):
                continue
            raw_path = _read_interface_path(buf)
            vid, pid, mi = parse_hid_path_ids(raw_path)
            if allowed_vids is not None and (vid not in allowed_vids):
                continue

            product_name, usage_page, usage, in_len, out_len, feat_len = _query_hid_readonly_caps(
                hid, kernel32, raw_path
            )
            short_path = shorten_hid_path(raw_path)
            results.append(
                {
                    "vid": vid,
                    "vid_hex": f"0x{vid:04X}" if vid is not None else None,
                    "pid": pid,
                    "pid_hex": f"0x{pid:04X}" if pid is not None else None,
                    "mi": mi,
                    "mi_label": f"MI_{mi:02X}" if mi is not None else None,
                    "path": short_path,
                    "product_name": product_name,
                    "usage_page": usage_page,
                    "usage_page_hex": f"0x{usage_page:04X}" if usage_page is not None else None,
                    "usage": usage,
                    "usage_hex": f"0x{usage:04X}" if usage is not None else None,
                    "input_report_len": in_len,
                    "output_report_len": out_len,
                    "feature_report_len": feat_len,
                    "suspect": is_suspect_hid_interface(vid, pid, short_path, product_name),
                }
            )
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)

    return normalize_and_sort_hid_entries(results)


class Win32HidTransport:
    """Overlapped Win32 HID transport for EasySMX D10 MI_02."""

    def __init__(self, path: str) -> None:
        if sys.platform != "win32":
            raise OSError("Solo Windows")
        _setupapi, hid, kernel32 = _load_win32()
        self._kernel32 = kernel32
        self._hid = hid
        self.path = path
        self.handle = kernel32.CreateFileW(
            path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if self.handle == INVALID_HANDLE_VALUE:
            err = _last_error()
            raise OSError(f"No se pudo abrir dispositivo HID (WinError {err})")
        # Keep ring buffer compact so 500Hz telemetry cannot accumulate hundreds of stale frames
        hid.HidD_SetNumInputBuffers(self.handle, 16)
        self._closed = False
        self._broken = False

    @property
    def is_alive(self) -> bool:
        return not self._closed and not self._broken and self.handle != INVALID_HANDLE_VALUE

    def _raise_for_win_error(self, err: int, context: str) -> None:
        if err in _DISCONNECT_WIN_ERRORS:
            self._broken = True
            raise DeviceDisconnectedError(f"Mando desconectado o en modo X-Input (WinError {err})")
        raise OSError(f"{context} (WinError {err})")

    def _cancel_overlapped(self, ov: _OVERLAPPED, transferred: wintypes.DWORD) -> None:
        """Cancel pending I/O and wait until the driver finishes touching OVERLAPPED/buffer."""
        kernel32 = self._kernel32
        try:
            kernel32.CancelIoEx(self.handle, ctypes.byref(ov))
        except Exception:
            kernel32.CancelIo(self.handle)
        kernel32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(transferred), True)

    def write_report(self, packet64: bytes) -> None:
        if self._closed or self._broken:
            raise DeviceDisconnectedError("Transporte HID cerrado o desconectado")
        kernel32 = self._kernel32
        assert_packet_safe(packet64)
        padded = bytes(packet64).ljust(REPORT_SIZE, b"\x00")[:REPORT_SIZE]
        buf = ctypes.create_string_buffer(padded, REPORT_SIZE)
        ov = _OVERLAPPED()
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise OSError("CreateEventW falló")
        ov.hEvent = ev
        bw = wintypes.DWORD(0)
        try:
            ok = kernel32.WriteFile(
                self.handle, buf, REPORT_SIZE, ctypes.byref(bw), ctypes.byref(ov)
            )
            if ok:
                return
            err = _last_error()
            if err == ERROR_IO_PENDING:
                wait = kernel32.WaitForSingleObject(ev, 250)
                if wait == WAIT_OBJECT_0:
                    if kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(bw), False
                    ):
                        return
                    async_err = _last_error()
                    self._raise_for_win_error(async_err, "Error al escribir HID")
                self._cancel_overlapped(ov, bw)
                raise TimeoutError("Timeout al escribir paquete HID")
            self._raise_for_win_error(err, "Error al escribir HID")
        finally:
            kernel32.CloseHandle(ev)

    def read_report(self, timeout_ms: int = 40) -> Optional[bytes]:
        if self._closed or self._broken:
            raise DeviceDisconnectedError("Transporte HID cerrado o desconectado")
        kernel32 = self._kernel32
        buf = ctypes.create_string_buffer(REPORT_SIZE)
        ov = _OVERLAPPED()
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            return None
        ov.hEvent = ev
        br = wintypes.DWORD(0)
        try:
            ok = kernel32.ReadFile(
                self.handle, buf, REPORT_SIZE, ctypes.byref(br), ctypes.byref(ov)
            )
            if ok:
                return bytes(buf[: br.value])
            err = _last_error()
            if err == ERROR_IO_PENDING:
                wait = kernel32.WaitForSingleObject(ev, timeout_ms)
                if wait == WAIT_OBJECT_0:
                    if kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(br), False
                    ):
                        return bytes(buf[: br.value])
                    async_err = _last_error()
                    if not self._closed:
                        self._raise_for_win_error(async_err, "Error al leer HID")
                    return None
                self._cancel_overlapped(ov, br)
                return None
            self._raise_for_win_error(err, "Dispositivo desconectado")
        finally:
            kernel32.CloseHandle(ev)

    def drain(self) -> int:
        count = 0
        while count < 250:
            if self.read_report(timeout_ms=1) is None:
                break
            count += 1
        return count

    def close(self) -> None:
        if not self._closed and self.handle != INVALID_HANDLE_VALUE:
            kernel32 = self._kernel32
            self._closed = True
            try:
                kernel32.CancelIoEx(self.handle, None)
            except Exception:
                kernel32.CancelIo(self.handle)
            kernel32.CloseHandle(self.handle)
            self.handle = INVALID_HANDLE_VALUE
