"""Fixed, local Windows 11 probes. No downloads, arbitrary scripts or elevation."""

import ctypes as ct
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .components import sanitize
from .detection import Sample, safe_for_start

# The PS code returns only status values, filtered counts and bounded labels, never messages.
PREAMBLE = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
"""
SERVICE = r"""
$s = Get-CimInstance -ClassName Win32_Service -Filter 'Name=''WSearch''' -OperationTimeoutSec 5
"""
OBSERVE = (
    PREAMBLE
    + r"""
$r = [ordered]@{service=$null; mode=$null; app=$null; scm=$null; storage=$null; capped=@()}
try {
"""
    + SERVICE
    + r"""
    if ($null -eq $s) { $r.service = 'Absent'; $r.mode = 'Absent' }
    else { $r.service = [string]$s.State; $r.mode = [string]$s.StartMode }
} catch { }
# Select only known fields from provider EventData. Missing names never erase counts.
function Add-Component($record, $family) {
    if ($r.components[$family].Count -ge 3) { return }
    try {
        [xml]$doc = $record.ToXml()
        $nodes = @($doc.SelectNodes("//*[local-name()='EventData']/*[local-name()='Data']"))
        if ($nodes.Count -eq 0) { return }
        $value = ''
        $fields = switch ($family) {
            'app' { 'AppName'; 'FaultingApplicationName' }
            'scm' { 'param1'; 'ServiceName' }
            'storage' { 'DriveName'; 'DeviceName'; 'VolumeName'; 'param1' }
        }
        foreach ($name in $fields) {
            $entry = $nodes | Where-Object { $_.GetAttribute('Name') -eq $name } | Select-Object -First 1
            if ($null -ne $entry) { $value = [string]$entry.InnerText; break }
        }
        if (-not $value -and $record.Properties.Count -gt 0) {
            $value = [string]$record.Properties[0].Value
        }
        if ($family -eq 'storage') {
            $value = $value -replace '^\\Device\\',''
            if ($value -notmatch '^(?:[a-z]:|Harddisk\d{1,4}(?:\\DR\d{1,4})?|HarddiskVolume\d{1,4}|PhysicalDrive\d{1,4})$') { return }
        } elseif ($value -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.() +\-]{0,62}$') { return }
        if ($family -eq 'app' -and $value -notmatch '\.exe$') { return }
        if ($r.components[$family] -notcontains $value) { $r.components[$family] += $value }
    } catch { return }
}
$r['components'] = @{app=@(); scm=@(); storage=@()}


$since = (Get-Date).AddMinutes(-15)
foreach ($name in @('System','Application')) {
    $ids = @(7,55,7031,7034)
    if ($name -eq 'Application') { $ids = @(1000) }
    $events = @()
    try {
        $events = @(Get-WinEvent -FilterHashtable @{LogName=$name; Id=$ids; StartTime=$since} -MaxEvents 201 -ErrorAction Stop)
    } catch {
        if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { continue }
    }
    if ($events.Count -gt 200) {
        $r.capped += $name
        $events = @($events | Select-Object -First 200)
    }
    if ($name -eq 'Application') {
        $appEvents = @($events | Where-Object { $_.ProviderName -eq 'Application Error' -and $_.Id -eq 1000 })
        $r.app = $appEvents.Count
        foreach ($entry in $appEvents) { Add-Component $entry 'app' }
    } else {
        $serviceEvents = @($events | Where-Object { $_.ProviderName -eq 'Service Control Manager' -and $_.Id -in @(7031,7034) })
        $r.scm = $serviceEvents.Count
        foreach ($entry in $serviceEvents) { Add-Component $entry 'scm' }
        $storageEvents = @($events | Where-Object {
            ($_.ProviderName -eq 'disk' -and $_.Id -eq 7) -or
            ($_.ProviderName -in @('Ntfs','Microsoft-Windows-Ntfs') -and $_.Id -eq 55)
        })
        $r.storage = $storageEvents.Count
        foreach ($entry in $storageEvents) { Add-Component $entry 'storage' }
    }
}
$r | ConvertTo-Json -Compress -Depth 3
"""
)
START = (
    PREAMBLE
    + SERVICE
    + r"""
if ($null -eq $s -or $s.Name -ne 'WSearch' -or $s.State -ne 'Stopped' -or $s.StartMode -ne 'Auto') {
    'Blocked'
} else {
    try {
        Start-Service -Name 'WSearch' -ErrorAction Stop
        'Requested'
    } catch {
        $err = $_.Exception
        while ($null -ne $err) {
            if ($err -is [System.UnauthorizedAccessException] -or
                ($err -is [System.ComponentModel.Win32Exception] -and $err.NativeErrorCode -eq 5)) {
                'Denied'
                return
            }
            $err = $err.InnerException
        }
        'ServiceError'
    }
}
"""
)
VERIFY = (
    PREAMBLE
    + SERVICE
    + r"""
if ($s.State -ne 'Running') { 'Failed' }
else {
    $connection = New-Object System.Data.OleDb.OleDbConnection
    try {
        $connection.ConnectionString = 'Provider=Search.CollatorDSO;Extended Properties=''Application=Windows'';'
        $connection.Open()
        $cmd = $connection.CreateCommand()
        $cmd.CommandText = 'SELECT TOP 1 System.Size FROM SystemIndex'
        $reader = $cmd.ExecuteReader()
        try { $null = $reader.Read() } finally { $reader.Close() }
        'Passed'
    } finally { $connection.Dispose() }
}
"""
)


class Memory(ct.Structure):
    _fields_ = [("length", ct.c_uint32), ("load", ct.c_uint32)] + [
        (x, ct.c_uint64)
        for x in (
            "total",
            "available",
            "page",
            "pageFree",
            "virt",
            "virtFree",
            "extended",
        )
    ]


POWER = (
    PREAMBLE
    + r"""
try {
    $ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=41; ProviderName='Microsoft-Windows-Kernel-Power'; StartTime=(Get-Date).AddDays(-1)} -MaxEvents 50 -ErrorAction Stop)
    $ev.Count
} catch {
    if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') { '0' } else { 'Unknown' }
}
"""
)


def power_count():
    try:
        n = int(powershell(POWER))
        return n if 0 <= n <= 50 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def system_dir():
    buf = ct.create_unicode_buffer(32768)
    n = ct.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if n <= 0 or n >= len(buf):
        raise OSError("System directory unavailable")
    return Path(buf.value)


def child_env():
    return {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            ("DESKPULSE_", "OPENAI_", "LANGSMITH_", "LANGCHAIN_")
        )
    }


def powershell(script):
    if os.name != "nt" or script not in (OBSERVE, START, VERIFY, POWER):
        raise ValueError("Only built-in Windows probes are allowed")
    ps = system_dir() / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    # No user data is interpolated into any command.
    p = subprocess.run(
        [str(ps), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=str(system_dir()),
        env=child_env(),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    if p.returncode or len(p.stdout) > 2048:
        raise OSError("Windows probe failed")
    return p.stdout.decode("utf-8-sig").strip()


def cpu_ticks():
    idle, kernel, user = ct.c_uint64(), ct.c_uint64(), ct.c_uint64()
    if not ct.windll.kernel32.GetSystemTimes(
        ct.byref(idle), ct.byref(kernel), ct.byref(user)
    ):
        raise OSError("CPU unavailable")
    return idle.value, kernel.value + user.value


def cpu_load():
    idle, total = cpu_ticks()
    time.sleep(1)
    idle2, total2 = cpu_ticks()
    delta = total2 - total
    if delta <= 0 or not 0 <= idle2 - idle <= delta:
        return None
    return round(100 * (1 - (idle2 - idle) / delta), 2)


def ram_load():
    m = Memory()
    m.length = ct.sizeof(m)
    if not ct.windll.kernel32.GlobalMemoryStatusEx(ct.byref(m)):
        raise OSError("RAM unavailable")
    return round(100 * (1 - m.available / m.total), 2)


def uptime():
    fn = ct.windll.kernel32.GetTickCount64
    fn.restype = ct.c_uint64
    return fn() // 1000


def status():
    empty = dict(
        service=None,
        mode=None,
        app=None,
        storage=None,
        scm=None,
        partial=(),
        components={},
    )
    try:
        v = json.loads(powershell(OBSERVE))
        allowed_states = (
            "Running",
            "Stopped",
            "Paused",
            "Start Pending",
            "Stop Pending",
            "Pause Pending",
            "Continue Pending",
            "Absent",
        )
        if v.get("service") in allowed_states:
            empty["service"] = v["service"]
        if v.get("mode") in ("Auto", "Manual", "Disabled", "Absent", "Boot", "System"):
            empty["mode"] = v["mode"]
        for k in ("app", "scm", "storage"):
            if type(v.get(k)) is int and 0 <= v[k] <= 200:
                empty[k] = v[k]
        empty["components"] = {
            k: x for k, x in sanitize(v.get("components")).items() if empty[k]
        }
        if not isinstance(v.get("capped"), list):
            empty["partial"] = ("window status",)
        else:
            empty["partial"] = tuple(
                n + " cap" for n in ("Application", "System") if n in v["capped"]
            )
    except (ValueError, AttributeError, TypeError, OSError, subprocess.SubprocessError):
        empty["partial"] = ("Windows probe",)
    return empty


def read():
    if os.name != "nt":
        raise OSError("Live observation needs Windows. Use demo on this host.")

    def metric(fn):
        try:
            return fn()
        except (OSError, AttributeError, ZeroDivisionError):
            return None

    data = status()
    cpu = metric(cpu_load)
    ram = metric(ram_load)
    free = metric(lambda: round(shutil.disk_usage(system_dir().anchor).free / 2**30, 3))
    return Sample(int(time.time()), cpu, ram, free, uptime=metric(uptime), **data)


class SearchStart:
    """Explicit session-scoped approval. Any exception is terminal for this episode."""

    mode = "live"

    def __init__(self):
        self.expires = time.monotonic() + 1800
        self.used = False

    def now(self):
        return int(time.time())

    def ready(self):
        return (
            not self.used
            and time.monotonic() < self.expires
            and safe_for_start(read())
            and time.monotonic() < self.expires
        )

    def start(self):
        if self.used or time.monotonic() >= self.expires:
            return "Permission expired"
        self.used = True
        outcome = powershell(START)
        if outcome == "Denied":
            return START_DENIED
        if outcome == "ServiceError":
            return "Windows rejected the WSearch start. Ask IT to check service dependencies and policy."
        return (
            "Start requested"
            if outcome == "Requested"
            else "Blocked by final service check"
        )

    def verify(self):
        time.sleep(10)
        return powershell(VERIFY) == "Passed"


def doctor():
    """Parse even the opt-in scripts WITHOUT executing them. Read only the observation."""
    import sys

    if sys.maxsize < 2**32:
        print("Tip: use 64-bit CPython for the native Windows adapter.")
    parser = r"""
$ErrorActionPreference = 'Stop'
$text = [Console]::In.ReadToEnd()
$tokens = $null
$problems = $null
$null = [System.Management.Automation.Language.Parser]::ParseInput($text,[ref]$tokens,[ref]$problems)
if ($problems.Count -gt 0) { exit 1 }
'OK'
"""
    ps = system_dir() / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    checks = dict.fromkeys(("observe", "start", "verify", "power"), False)
    for name, body in (
        ("observe", OBSERVE),
        ("start", START),
        ("verify", VERIFY),
        ("power", POWER),
    ):
        try:
            rc = subprocess.run(
                [
                    str(ps),
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    parser,
                ],
                input=body.encode("ascii"),
                capture_output=True,
                timeout=15,
                env=child_env(),
                cwd=str(system_dir()),
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        except (subprocess.SubprocessError, OSError):
            print("Cannot access Windows PowerShell. Check your IT policy.")
            break
        ok = rc.returncode == 0 and rc.stdout.strip() == b"OK"
        checks[name] = ok
        print("Syntax only:", name, "OK" if ok else "unavailable or invalid")
    s = read()
    print("Observation only. No service changes or ticket exports.")
    print(json.dumps(vars(s), indent=2))
    if s.gaps():
        print("Partial result. Check access with IT:", ", ".join(s.gaps()))
    else:
        print("All requested signals returned. No repair was attempted.")
    return checks


START_DENIED = (
    "Windows denied permission to start WSearch. IT must verify the service start permission "
    "for the managed account. DeskPulse will not elevate or retry."
)


def search_permission():
    """Ask the SCM for exactly SERVICE_START. This never starts or modifies the service."""
    if os.name != "nt":
        return "Cannot check WSearch permissions outside Windows."
    from ctypes import wintypes as w

    try:
        api = ct.WinDLL("advapi32", use_last_error=True)
        open_mgr = api.OpenSCManagerW
        open_mgr.argtypes = [w.LPCWSTR, w.LPCWSTR, w.DWORD]
        open_mgr.restype = w.HANDLE
        open_svc = api.OpenServiceW
        open_svc.argtypes = [w.HANDLE, w.LPCWSTR, w.DWORD]
        open_svc.restype = w.HANDLE
        close = api.CloseServiceHandle
        close.argtypes = [w.HANDLE]
        close.restype = w.BOOL
        mgr = open_mgr(None, None, 0x0001)  # SC_MANAGER_CONNECT
        if not mgr:
            return (
                START_DENIED
                if ct.get_last_error() == 5
                else "Cannot check Windows Service Control Manager access. IT review required."
            )
        try:
            svc = open_svc(mgr, "WSearch", 0x0010)  # SERVICE_START
            if not svc:
                err = ct.get_last_error()
                if err == 5:
                    return START_DENIED
                if err == 1060:
                    return "Windows Search is not installed. Ask IT to check device policy."
                return f"WSearch permission check failed (Windows error {err}). No start requested."
            close(svc)
            return None
        finally:
            close(mgr)
    except (AttributeError, OSError):
        return "Cannot confirm WSearch start permission. Ask IT to check the account and service."
