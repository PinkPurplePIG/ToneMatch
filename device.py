"""Choose a DirectML adapter without CUDA, subprocesses or third-party modules."""
import ctypes as C
import os
import sys
from uuid import UUID


class _Desc(C.Structure):
    """DXGI_ADAPTER_DESC1. Keep Win32 widths even in cross-platform tests."""
    _fields_ = [
        ("description", C.c_uint16 * 128),
        ("vendor", C.c_uint32), ("device", C.c_uint32),
        ("subsystem", C.c_uint32), ("revision", C.c_uint32),
        ("vram", C.c_size_t), ("system", C.c_size_t), ("shared", C.c_size_t),
        ("luid", C.c_uint32 * 2), ("flags", C.c_uint32),
    ]


def _method(obj, slot, *args):
    table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(C.c_int32, C.c_void_p, *args)(table[slot])


def _adapters():
    # DXGI factory order is the DirectML device ID. Never renumber after filtering.
    dxgi = C.WinDLL("dxgi.dll", winmode=2048)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    create = dxgi.CreateDXGIFactory1
    create.argtypes = [C.c_void_p, C.POINTER(C.c_void_p)]
    create.restype = C.c_int32
    iid = UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    factory = C.c_void_p()
    if create(iid, C.byref(factory)) < 0 or not factory:
        return []
    adapters = []
    try:
        enum = _method(factory, 12, C.c_uint32, C.POINTER(C.c_void_p))  # EnumAdapters1
        for index in range(128):
            adapter = C.c_void_p()
            if enum(factory, index, C.byref(adapter)) < 0 or not adapter:
                break
            try:
                desc = _Desc()
                get_desc = _method(adapter, 10, C.POINTER(_Desc))  # GetDesc1
                if get_desc(adapter, C.byref(desc)) < 0 or desc.flags & 2:
                    continue  # DXGI_ADAPTER_FLAG_SOFTWARE
                name = bytes(desc.description).decode("utf-16-le", "replace").split("\0", 1)[0].strip()
                adapters.append((index, name or f"DirectML GPU {index}", desc.vendor, desc.vram))
            finally:
                _method(adapter, 2)(adapter)  # IUnknown::Release
    finally:
        _method(factory, 2)(factory)
    return adapters


def pick_device():
    """Return (DXGI index, name), or (None, 'CPU'). TONEMATCH_DEVICE accepts cpu or an index."""
    override = os.getenv("TONEMATCH_DEVICE", "").strip().lower()
    if sys.platform != "win32" or override == "cpu":
        return None, "CPU"
    try:
        adapters = _adapters()
    except (OSError, AttributeError, ValueError, C.ArgumentError):
        adapters = []
    if override.isdecimal() and len(override) <= 10 and int(override) <= 0x7FFFFFFF:
        index = int(override)
        return index, next((name for i, name, *_ in adapters if i == index), f"DirectML GPU {index}")
    if not adapters:
        return 0, "DirectML GPU 0"
    # Prefer NVIDIA hardware, then the largest dedicated VRAM, then earlier DXGI order.
    best = max(adapters, key=lambda d: (d[2] == 0x10DE, d[3], -d[0]))
    return best[0], best[1]
