"""Non-identifying hardware and operating system metadata for benchmarks."""

import os
import platform
import subprocess
from pathlib import Path


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _sysctl(key: str) -> str:
    try:
        return subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", key],
            text=True,
            timeout=2,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _linux_limits() -> dict:
    # A parent cgroup may impose a tighter limit than the process's own group.
    root = Path("/sys/fs/cgroup")
    groups = [root]
    for line in _read(Path("/proc/self/cgroup")).splitlines():
        if line.startswith("0::/") and ".." not in Path(line[3:]).parts:
            for part in Path(line[4:]).parts:
                groups.append(groups[-1] / part)
    cpus, memory = [], []
    for group in groups:
        cpu = _read(group / "cpu.max").split()
        cap = _read(group / "memory.max")
        if len(cpu) == 2 and all(n.isdecimal() for n in cpu) and int(cpu[1]):
            cpus.append(int(cpu[0]) / int(cpu[1]))
        if cap.isdecimal():
            memory.append(int(cap))
    return {
        "cgroup_cpu_quota_cores": min(cpus, default=None),
        "cgroup_memory_limit_bytes": min(memory, default=None),
    }


def machine_info() -> dict:
    """Report host resources separately from any Linux cgroup v2 limits."""
    system = platform.system()
    os_name = f"{system} {platform.release()}"
    cpu = platform.processor()
    limits = {}
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        memory = None
    if system == "Darwin":
        os_name = f"macOS {platform.mac_ver()[0]}"
        cpu = _sysctl("machdep.cpu.brand_string") or cpu
        ram = _sysctl("hw.memsize")
        if ram.isdecimal():
            memory = int(ram)
    elif system == "Linux":
        for line in _read(Path("/proc/cpuinfo")).splitlines():
            key, _, value = line.partition(":")
            if key.strip() in {"model name", "Hardware"} and value.strip():
                cpu = value.strip()
                break
        limits = _linux_limits()
    return {
        "cpu": cpu or None,
        "os": os_name,
        "architecture": platform.machine() or None,
        "logical_cpus": os.cpu_count(),
        "memory_bytes": memory if memory and memory > 0 else None,
        **limits,
    }
