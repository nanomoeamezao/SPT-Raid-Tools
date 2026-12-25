import ctypes as c
import subprocess
from ctypes import wintypes as w


class StartupInfo(c.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
        ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
        ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
        ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD), ("lpReserved2", w.LPVOID),
        ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE),
    ]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
user.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPVOID, w.DWORD, w.DWORD, w.LPVOID]
user.CreateDesktopW.restype = w.HDESK
user.CloseDesktop.argtypes = [w.HDESK]
kernel.CreateProcessW.argtypes = [
    w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR,
    c.POINTER(StartupInfo), c.POINTER(ProcessInfo),
]
kernel.DuplicateHandle.argtypes = [w.HANDLE, w.HANDLE, w.HANDLE, w.LPHANDLE, w.DWORD, w.BOOL, w.DWORD]
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]

STARTF_FORCEOFFFEEDBACK = 0x80
CREATE_UNICODE_ENVIRONMENT = 0x400
DESKTOP_CREATEWINDOW = 0x2
DUPLICATE_SAME_ACCESS = 0x2


def launch(args, game, environment, target):
    name = "RaidTools-" + target.hex
    startup = StartupInfo(cb=c.sizeof(StartupInfo), lpDesktop=name, dwFlags=STARTF_FORCEOFFFEEDBACK)
    process = ProcessInfo()
    command = c.create_unicode_buffer(subprocess.list2cmdline(args))
    entries = [f"{key}={environment[key]}" for key in sorted(environment, key=str.upper)]
    block = c.create_unicode_buffer("\0".join(entries) + "\0")
    flags = CREATE_UNICODE_ENVIRONMENT | subprocess.CREATE_NO_WINDOW
    desktop = user.CreateDesktopW(name, None, None, 0, DESKTOP_CREATEWINDOW, None)
    if not desktop:
        raise c.WinError(c.get_last_error())
    try:
        if not kernel.CreateProcessW(args[0], command, None, None, False, flags, block, str(game),
                                    c.byref(startup), c.byref(process)):
            raise c.WinError(c.get_last_error())
        try:
            lifetime = w.HANDLE()
            if not kernel.DuplicateHandle(-1, desktop, process.process, c.byref(lifetime), 0, False, DUPLICATE_SAME_ACCESS):
                error = c.WinError(c.get_last_error())
                kernel.TerminateProcess(process.process, 1)
                raise error
            return process.pid
        finally:
            kernel.CloseHandle(process.thread)
            kernel.CloseHandle(process.process)
    finally:
        user.CloseDesktop(desktop)
