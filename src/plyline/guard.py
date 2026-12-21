"""Runs one check and stops it, with everything it started, once its stdin ends: python guard.py "<check command>"

plyline wait holds the other end of that stdin, and the system closes it however wait ends, even by a kill nobody
can catch, so a check never outlives the wait that started it. Exits with the check's exit code.
Run as a script, apart from the plyline package, so it imports only the standard library.
"""
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import threading

POLL = 0.2


def _split_windows(command):
    """Splits a Windows command line using double quotes while preserving backslashes and single quotes."""
    args = []
    token = []
    has_token = False
    in_quotes = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if ch.isspace() and not in_quotes:
            if has_token:
                args.append("".join(token))
                token = []
                has_token = False
            i += 1
        elif ch == "\\":
            slashes = 0
            while i < n and command[i] == "\\":
                slashes += 1
                i += 1
            if i < n and command[i] == '"':
                token.append("\\" * (slashes // 2))
                if slashes % 2:
                    token.append('"')
                else:
                    in_quotes = not in_quotes
                i += 1
            else:
                token.append("\\" * slashes)
            has_token = True
        elif ch == '"':
            in_quotes = not in_quotes
            has_token = True
            i += 1
        else:
            token.append(ch)
            has_token = True
            i += 1
    if in_quotes:
        raise ValueError("No closing quotation")
    if has_token:
        args.append("".join(token))
    return args


def _parse(command, windows=False):
    """Splits a check command into argv without invoking a shell."""
    if windows:
        args = _split_windows(command)
        if args:
            resolved = shutil.which(args[0])
            if resolved:
                args[0] = resolved
    else:
        args = shlex.split(command, posix=True)
    if not args:
        raise ValueError("empty check command")
    return args


def _start(command, *, windows=False, **kwargs):
    try:
        args = _parse(command, windows=windows)
    except ValueError as error:
        sys.stderr.write(f"plyline: invalid check command {command!r}: {error}\n")
        return None, 2
    try:
        return subprocess.Popen(args, stdin=subprocess.DEVNULL, **kwargs), 0
    except FileNotFoundError as error:
        sys.stderr.write(f"plyline: check command not found {args[0]!r}: {error}\n")
        return None, 127
    except PermissionError as error:
        sys.stderr.write(f"plyline: check command not executable {args[0]!r}: {error}\n")
        return None, 126
    except OSError as error:
        sys.stderr.write(f"plyline: could not run check {command!r}: {error}\n")
        return None, 1


def _posix(command):
    stopping = threading.Event()
    # Something that ends the whole tree may reach the guard first: then the check goes too
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.set())
    process, error_code = _start(command, start_new_session=True)
    if process is None:
        return error_code
    while process.poll() is None and not stopping.is_set():
        if select.select([0], [], [], POLL)[0] and not os.read(0, 4096):
            break
    if process.returncode is None:
        # The check isn't reaped yet, so its id, and that of its process group, can't belong to anyone else
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    return process.returncode


def _windows(command):
    _join_job_killed_on_close()
    process, error_code = _start(command, windows=True)
    if process is None:
        return error_code

    def end_with_stdin():
        while sys.stdin.buffer.read(4096):
            pass
        os._exit(1)

    threading.Thread(target=end_with_stdin, daemon=True).start()
    # A normal exit shuts the interpreter down while the reader thread still holds stdin's lock, which Python
    # turns into a fatal error and a failing exit code even after the check passed
    os._exit(process.wait())


def _join_job_killed_on_close():
    """Puts the guard in a job object that the system ends, with every process started in it, when the guard ends.
    The check joins it when it starts, so no child can slip out before it does."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits),
                    ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job_object_extended_limit_information = 9
    job_object_limit_kill_on_job_close = 0x2000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = job_object_limit_kill_on_job_close
    if not kernel32.SetInformationJobObject(job, job_object_extended_limit_information, ctypes.byref(limits),
                                            ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())


if __name__ == "__main__":
    sys.exit(_windows(sys.argv[1]) if sys.platform == "win32" else _posix(sys.argv[1]))
