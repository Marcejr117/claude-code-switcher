"""Platform layer: file locks, process identity and background services.

Linux uses fcntl, /proc and systemd --user. Windows uses LockFileEx and detached processes
tracked by pid files, so csw needs nothing beyond the Python standard library.
"""
import os
from pathlib import Path
import subprocess
import sys

WINDOWS = os.name == "nt"
CSW_BIN = Path.home() / ".local/bin/csw"
# At logon Windows starts csw with pythonw.exe, which has no console; what it starts needs one, hidden.
PYTHON = Path(sys.executable).with_name("python.exe") if Path(sys.executable).name.lower() == "pythonw.exe" else Path(sys.executable)


def script_path(path):
    """Path as written into hook commands: Claude runs hooks through bash on Windows too."""
    return Path(path).as_posix() if WINDOWS else str(path)


if WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    _kernel32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.DWORD, ctypes.POINTER(_OVERLAPPED)]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def flock(stream, exclusive=True, blocking=True):
        flags = (0x2 if exclusive else 0) | (0 if blocking else 0x1)  # LOCKFILE_EXCLUSIVE_LOCK / FAIL_IMMEDIATELY
        handle = msvcrt.get_osfhandle(stream.fileno())
        # The lock lives as long as the handle: closing the stream releases it, like flock.
        if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(_OVERLAPPED())):
            error = ctypes.get_last_error()
            if error == 33:  # ERROR_LOCK_VIOLATION
                raise BlockingIOError(error, "locked")
            raise ctypes.WinError(error)

    def process_start(pid):
        """Creation time of a live process, or None. Same role as /proc starttime."""
        try:
            handle = _kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        except (TypeError, ValueError, OverflowError):
            return None
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            if not _kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return None
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            _kernel32.CloseHandle(handle)
else:
    import fcntl

    def flock(stream, exclusive=True, blocking=True):
        fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB))

    def process_start(pid):
        try:
            # comm can contain spaces and parentheses; starttime is field 22.
            fields = Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()
            return fields[19] if fields[0] != "Z" else None
        except (OSError, ValueError, IndexError, TypeError):
            return None


# --- background services -----------------------------------------------------
# Linux: systemd --user units. Windows: one detached process per unit, its pid
# in ~/.claude/services/<unit>.pid; "enable" adds a per-user Run entry (no admin)
# that starts the unit at logon through pythonw, so no console window appears.
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _set_autostart(unit, state_root, config_root, enabled):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            windowless = PYTHON.with_name("pythonw.exe")
            command = subprocess.list2cmdline([str(windowless if windowless.is_file() else PYTHON), str(Path(__file__).resolve()),
                                               "start", unit, str(state_root), str(config_root)])
            winreg.SetValueEx(key, "csw " + unit, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, "csw " + unit)
            except FileNotFoundError:
                pass


def _service_command(unit, config_root):
    if unit == "csw-router.service":
        return [str(PYTHON), str(Path(__file__).resolve().parent / "router.py")], {}
    if unit == "claude-code-proxy.service":
        return ["claude-code-proxy", "serve", "--no-monitor"], {"CCP_CONFIG_DIR": str(config_root)}
    if unit.startswith("claude-code-proxy@") and unit.endswith(".service"):
        instance = unit[len("claude-code-proxy@"):-len(".service")]
        return (["claude-code-proxy", "serve", "--no-monitor"],
                {"CCP_CONFIG_DIR": str(config_root / "accounts" / instance),
                 "XDG_STATE_HOME": str(Path.home() / ".local/state/claude-code-proxy-accounts" / instance)})
    raise ValueError(f"Servicio desconocido: {unit}")


def _alive(pid_file):
    try:
        pid, start = pid_file.read_text().split()
    except (OSError, ValueError):
        return None
    return int(pid) if process_start(pid) == start else None


def systemctl(args, state_root, config_root, check=False, capture_output=False):
    """subprocess.run(["systemctl", "--user", *args]), and what csw uses of it on Windows."""
    if not WINDOWS:
        subprocess.run(["systemctl", "--user", *args], check=check, capture_output=capture_output)
        return
    action, unit = args[0], args[-1]
    command, extra = _service_command(unit, config_root)
    pid_file = Path(state_root) / "services" / (unit + ".pid")
    if action in ("enable", "disable"):
        _set_autostart(unit, state_root, config_root, action == "enable")
        action = {"enable": "start", "disable": "stop"}[action] if "--now" in args else ""
    if not action:
        return
    pid_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with pid_file.with_suffix(".lock").open("a") as lock:
        flock(lock)  # several sessions may find it stopped at once
        pid = _alive(pid_file)
        if action == "stop":
            if pid and subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True).returncode and _alive(pid_file):
                raise OSError(f"Windows no deja parar {unit} (proceso {pid})")
            pid_file.unlink(missing_ok=True)
        elif not pid:
            with pid_file.with_suffix(".log").open("ab") as output:
                # A console of its own, hidden: with none, every program the service runs would open a window.
                # ponytail: started from inside a job object, it dies with the job; whoever needs it next starts it again.
                process = subprocess.Popen(command, env={**os.environ, **extra}, cwd=Path.home(), stdin=subprocess.DEVNULL,
                                           stdout=output, stderr=subprocess.STDOUT,
                                           creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
            pid_file.write_text(f"{process.pid} {process_start(process.pid)}\n")


if __name__ == "__main__":
    # Logon entry written by "enable": portable.py start <unit> <state_root> <config_root>
    systemctl(sys.argv[1:3], *map(Path, sys.argv[3:5]))
