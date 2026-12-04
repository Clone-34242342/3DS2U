"""The native call stack of another thread of this process, on 64-bit Windows: where a start that never draws its first frame is stuck in Qt
or a driver, which Python's own stack (faulthandler) can't show. The thread is suspended for a moment, its registers read, and its stack
unwound with the unwind tables every 64-bit module carries (RtlVirtualUnwind), as a debugger does; dbghelp then names each address by the
nearest symbol it knows, exports where there are no PDBs (Qt's DLLs export nearly every function)."""
import ctypes
import os
import sys
from ctypes import wintypes

CONTEXT_SIZE = 1232  # CONTEXT on x64, 16-byte aligned
CONTEXT_FULL = 0x10000B  # CONTEXT_AMD64 | CONTROL | INTEGER | FLOATING_POINT
RIP, RSP = 0xF8, 0x98  # offsets in CONTEXT
THREAD_ACCESS = 0x0002 | 0x0008 | 0x0040  # SUSPEND_RESUME, GET_CONTEXT, QUERY_INFORMATION


class SymbolInfo(ctypes.Structure):
    _fields_ = [('SizeOfStruct', wintypes.ULONG), ('TypeIndex', wintypes.ULONG), ('Reserved', ctypes.c_uint64 * 2), ('Index', wintypes.ULONG),
                ('Size', wintypes.ULONG), ('ModBase', ctypes.c_uint64), ('Flags', wintypes.ULONG), ('Value', ctypes.c_uint64),
                ('Address', ctypes.c_uint64), ('Register', wintypes.ULONG), ('Scope', wintypes.ULONG), ('Tag', wintypes.ULONG),
                ('NameLen', wintypes.ULONG), ('MaxNameLen', wintypes.ULONG), ('Name', ctypes.c_char * 512)]


def usable():
    return os.name == 'nt' and sys.maxsize > 2 ** 32


def _k32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenThread.restype = wintypes.HANDLE
    k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.SuspendThread.argtypes = k.ResumeThread.argtypes = [wintypes.HANDLE]
    k.SuspendThread.restype = k.ResumeThread.restype = wintypes.DWORD
    k.GetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.RtlLookupFunctionEntry.restype = ctypes.c_void_p
    k.RtlLookupFunctionEntry.argtypes = [ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p]
    k.RtlVirtualUnwind.restype = ctypes.c_void_p
    k.RtlVirtualUnwind.argtypes = [wintypes.DWORD, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p]
    k.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE)]
    k.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def open_current_thread():
    """a handle to the calling thread that another thread can suspend and read; None where that can't be"""
    if not usable():
        return None
    k = _k32()
    return k.OpenThread(THREAD_ACCESS, False, k.GetCurrentThreadId()) or None


def addresses(handle, limit=64):
    """the return addresses on the thread's stack, innermost first"""
    k = _k32()
    buf = ctypes.create_string_buffer(CONTEXT_SIZE + 16)
    ctx = (ctypes.addressof(buf) + 15) & ~15
    ctypes.c_uint32.from_address(ctx + 0x30).value = CONTEXT_FULL
    if k.SuspendThread(handle) == 0xFFFFFFFF:
        return []
    try:
        if not k.GetThreadContext(handle, ctx):
            return []
        # unwinding reads only the stack, which stays as it is while the thread is suspended
        found = []
        rip, rsp = ctypes.c_uint64.from_address(ctx + RIP), ctypes.c_uint64.from_address(ctx + RSP)
        for _ in range(limit):
            pc = rip.value
            if not pc:
                break
            found.append(pc)
            base = ctypes.c_uint64()
            entry = k.RtlLookupFunctionEntry(pc, ctypes.byref(base), None)
            if entry:
                data, frame = ctypes.c_void_p(), ctypes.c_uint64()
                k.RtlVirtualUnwind(0, base.value, pc, entry, ctx, ctypes.byref(data), ctypes.byref(frame), None)
            else:  # a leaf function: its return address is on top of the stack
                rip.value = ctypes.c_uint64.from_address(rsp.value).value
                rsp.value += 8
        return found
    finally:
        k.ResumeThread(handle)


_symbols = None


def name(pc):
    """module!symbol+0xoffset, or module+0xoffset where dbghelp knows no symbol"""
    global _symbols
    k = _k32()
    module = wintypes.HMODULE()
    if not k.GetModuleHandleExW(0x4 | 0x2, ctypes.c_void_p(pc), ctypes.byref(module)):  # FROM_ADDRESS | UNCHANGED_REFCOUNT
        return f'0x{pc:x}'
    path = ctypes.create_unicode_buffer(260)
    k.GetModuleFileNameW(module, path, 260)
    mod = os.path.basename(path.value)
    if _symbols is None:
        try:
            _symbols = ctypes.WinDLL('dbghelp')
            _symbols.SymSetOptions(0x2 | 0x4)  # UNDNAME, DEFERRED_LOADS
            _symbols.SymInitializeW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.BOOL]
            _symbols.SymFromAddr.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p]
            if not _symbols.SymInitializeW(wintypes.HANDLE(-1), None, True):
                _symbols = False
        except OSError:
            _symbols = False
    if _symbols:
        info = SymbolInfo(SizeOfStruct=88, MaxNameLen=511)
        off = ctypes.c_uint64()
        if _symbols.SymFromAddr(wintypes.HANDLE(-1), pc, ctypes.byref(off), ctypes.byref(info)):
            return f'{mod}!{info.Name.decode(errors="replace")}+0x{off.value:x}'
    return f'{mod}+0x{pc - (module.value or 0):x}'


def describe(handle, limit=64):
    return [name(pc) for pc in addresses(handle, limit)]
