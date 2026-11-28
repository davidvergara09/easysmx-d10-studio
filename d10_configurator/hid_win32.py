"""Pure-ctypes Windows HID and USB device discovery + overlapped MI_02 transport."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import List, Optional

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

setupapi = ctypes.windll.setupapi
hid = ctypes.windll.hid
kernel32 = ctypes.windll.kernel32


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


hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
hid.HidP_GetCaps.restype = ctypes.c_long
hid.HidD_SetNumInputBuffers.argtypes = [wintypes.HANDLE, wintypes.ULONG]
hid.HidD_SetNumInputBuffers.restype = wintypes.BOOLEAN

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


class Win32HidTransport:
    """Overlapped Win32 HID transport for EasySMX D10 MI_02."""

    def __init__(self, path: str) -> None:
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
            err = kernel32.GetLastError()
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
        try:
            kernel32.CancelIoEx(self.handle, ctypes.byref(ov))
        except Exception:
            kernel32.CancelIo(self.handle)
        kernel32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(transferred), True)

    def write_report(self, packet64: bytes) -> None:
        if self._closed or self._broken:
            raise DeviceDisconnectedError("Transporte HID cerrado o desconectado")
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
            err = kernel32.GetLastError()
            if err == ERROR_IO_PENDING:
                wait = kernel32.WaitForSingleObject(ev, 250)
                if wait == WAIT_OBJECT_0:
                    if kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(bw), False
                    ):
                        return
                    async_err = kernel32.GetLastError()
                    self._raise_for_win_error(async_err, "Error al escribir HID")
                self._cancel_overlapped(ov, bw)
                raise TimeoutError("Timeout al escribir paquete HID")
            self._raise_for_win_error(err, "Error al escribir HID")
        finally:
            kernel32.CloseHandle(ev)

    def read_report(self, timeout_ms: int = 40) -> Optional[bytes]:
        if self._closed or self._broken:
            raise DeviceDisconnectedError("Transporte HID cerrado o desconectado")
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
            err = kernel32.GetLastError()
            if err == ERROR_IO_PENDING:
                wait = kernel32.WaitForSingleObject(ev, timeout_ms)
                if wait == WAIT_OBJECT_0:
                    if kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(br), False
                    ):
                        return bytes(buf[: br.value])
                    async_err = kernel32.GetLastError()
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
            self._closed = True
            try:
                kernel32.CancelIoEx(self.handle, None)
            except Exception:
                kernel32.CancelIo(self.handle)
            kernel32.CloseHandle(self.handle)
            self.handle = INVALID_HANDLE_VALUE
