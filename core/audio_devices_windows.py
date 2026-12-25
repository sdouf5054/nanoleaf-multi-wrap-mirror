"""Sound outputs of Windows through the Core Audio COM interfaces.

output_devices() -> (id of the default output or None, *ids of all connected ones), or None if they cannot be read

PortAudio reads the devices only when it is initialised, so a running one does not notice changes.
"""

import ctypes
import uuid
from ctypes import wintypes

_POINTER = ctypes.c_void_p
_ole32 = ctypes.OleDLL("ole32")
_ole32.CoUninitialize.restype = None
_ole32.CoTaskMemFree.argtypes = [_POINTER]
_ole32.CoTaskMemFree.restype = None
# OleDLL raises an exception for a failed call, even with another restype
_CoInitializeEx = ctypes.WinDLL("ole32").CoInitializeEx

# From mmdeviceapi.h
_CLSID_ENUMERATOR = uuid.UUID("BCDE0395-E52F-467C-8E3D-C4579291692E").bytes_le
_IID_ENUMERATOR = uuid.UUID("A95664D2-9614-4F35-A746-DE8DB63617E6").bytes_le
_CLSCTX_INPROC_SERVER = 1
_RENDER = 0
_MULTIMEDIA = 1                  # the role that PortAudio uses for its default device
_STATE_ACTIVE = 1

# Positions in the method tables
_RELEASE = 2
_ENUMERATOR_ENUM_ENDPOINTS, _ENUMERATOR_GET_DEFAULT = 3, 4
_COLLECTION_GET_COUNT, _COLLECTION_ITEM = 3, 4
_DEVICE_GET_ID = 5


def _call(this, method, *args, types=()):
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, _POINTER, *types)(table[method])(this, *args)


def _get_object(this, method, *args, types=()):
    result = _POINTER()
    _call(this, method, *args, ctypes.byref(result), types=(*types, _POINTER))
    return result


def _release(this):
    table = ctypes.cast(this, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents
    ctypes.WINFUNCTYPE(wintypes.ULONG, _POINTER)(table[_RELEASE])(this)


def _take_id(device):
    try:
        text = _get_object(device, _DEVICE_GET_ID)
        try:
            return ctypes.wstring_at(text)
        finally:
            _ole32.CoTaskMemFree(text)
    finally:
        _release(device)


def _read(enumerator):
    try:
        default = _take_id(_get_object(
            enumerator, _ENUMERATOR_GET_DEFAULT, _RENDER, _MULTIMEDIA, types=(ctypes.c_int, ctypes.c_int)))
    except OSError:      # no output is connected
        default = None
    collection = _get_object(
        enumerator, _ENUMERATOR_ENUM_ENDPOINTS, _RENDER, _STATE_ACTIVE, types=(ctypes.c_int, wintypes.DWORD))
    try:
        count = wintypes.UINT()
        _call(collection, _COLLECTION_GET_COUNT, ctypes.byref(count), types=(_POINTER,))
        return (default, *(_take_id(_get_object(collection, _COLLECTION_ITEM, i, types=(wintypes.UINT,)))
                           for i in range(count.value)))
    finally:
        _release(collection)


def output_devices():
    initialised = _CoInitializeEx(None, 0) >= 0      # fails after PortAudio set another mode, which works as well
    try:
        enumerator = _POINTER()
        _ole32.CoCreateInstance(
            _CLSID_ENUMERATOR, None, _CLSCTX_INPROC_SERVER, _IID_ENUMERATOR, ctypes.byref(enumerator))
        try:
            return _read(enumerator)
        finally:
            _release(enumerator)
    except OSError:
        return None
    finally:
        if initialised:
            _ole32.CoUninitialize()
