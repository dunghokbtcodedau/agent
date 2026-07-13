#!/usr/bin/env python3
"""
Sandbox Monitoring Agent
========================

Continuously collects system metrics with psutil and POSTs them to the
monitoring dashboard's /api/metrics endpoint (Bearer-auth). Real-time
charts and cards on the dashboard update automatically via WebSocket.

Usage
------
    python agent.py --url http://localhost:3000 --key YOUR_API_KEY --interval 2

Requirements
------------
    pip install psutil requests

Arguments
----------
    --url       Dashboard base URL              (default: http://localhost:3000)
    --key       API key used as Bearer token   (required)
    --interval  Seconds between sends          (default: 2.0)
    --disk-path Path to measure disk usage on  (default: /)
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

import psutil
import requests

# How many consecutive failures before we print a louder warning.
RETRY_WARN_AFTER = 5


# This agent's stable sandbox id. Persisted to .sandbox_id so it stays the same
# across restarts (the dashboard groups metrics under this id).
def get_sandbox_id() -> str:
    id_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".sandbox_id")
    if os.path.exists(id_file):
        with open(id_file) as f:
            existing = f.read().strip()
            if existing:
                return existing
    new_id = os.uname().nodename[:8].upper() if hasattr(os, "uname") else ""
    if not new_id:
        import uuid
        new_id = uuid.uuid4().hex[:8].upper()
    with open(id_file, "w") as f:
        f.write(new_id)
    return new_id


SANDBOX_ID = get_sandbox_id()

# Disk usage does not change quickly, so we cache the reading and only re-read
# it every 30 seconds. We prefer fastfetch's exact display string
# ("9.23 GiB / 19.52 GiB (47%)") and fall back to psutil if fastfetch is absent.
_disk_cache = None
_disk_cache_time = 0.0


def get_disk_from_fastfetch():
    """Return disk info, preferring fastfetch's exact display string."""
    try:
        result = subprocess.run(
            ["fastfetch"],
            capture_output=True, text=True, timeout=5,
        )
        output = result.stdout

        # Parse: Disk (/): 9.23 GiB / 19.52 GiB (47%) - ext4
        match = re.search(
            r"Disk\s*\(/\):\s*([\d.]+)\s*GiB\s*/\s*([\d.]+)\s*GiB\s*\((\d+)%\)",
            output,
        )
        if match:
            return {
                "disk_used_gib": float(match.group(1)),
                "disk_total_gib": float(match.group(2)),
                "disk_percent": int(match.group(3)),
                "disk_display": f"{match.group(1)} GiB / {match.group(2)} GiB ({match.group(3)}%)",
            }
    except Exception as e:
        print(f"fastfetch error: {e}")

    # Fallback to psutil if fastfetch is missing or failed.
    d = psutil.disk_usage("/")
    used = round(d.used / (1024 ** 3), 2)
    total = round(d.total / (1024 ** 3), 2)
    pct = int(d.percent)
    return {
        "disk_used_gib": used,
        "disk_total_gib": total,
        "disk_percent": pct,
        "disk_display": f"{used} GiB / {total} GiB ({pct}%)",
    }


def get_disk():
    """Cache the disk reading for 30s so the displayed value never jumps."""
    global _disk_cache, _disk_cache_time
    now = time.time()
    if _disk_cache is None or (now - _disk_cache_time) > 30:
        _disk_cache = get_disk_from_fastfetch()
        _disk_cache_time = now
    return _disk_cache


def parse_args():
    parser = argparse.ArgumentParser(
        description="Metrics agent for the sandbox monitoring dashboard."
    )
    parser.add_argument(
        "--url", default="http://localhost:3000",
        help="Dashboard base URL (default: http://localhost:3000)",
    )
    parser.add_argument(
        "--key", required=True,
        help="API key (sent as 'Authorization: Bearer <key>')",
    )
    parser.add_argument(
        "--interval", type=float, default=2.0,
        help="Seconds between metric sends (default: 2.0)",
    )
    parser.add_argument(
        "--disk-path", default="/",
        help="Mount point to measure disk usage on (default: /)",
    )
    return parser.parse_args()


def collect_metrics(disk_path: str) -> dict:
    """Read current system metrics via psutil."""
    mem = psutil.virtual_memory()
    disk = get_disk()  # fastfetch string, cached 30s
    cpu = psutil.cpu_percent(interval=None)  # % since last call
    cpu_count = psutil.cpu_count() or 0
    uptime = int(time.time() - psutil.boot_time())

    return {
        "cpu": round(float(cpu), 1),
        "cpu_count": int(cpu_count),
        "memory_used": round(mem.used / (1024 * 1024), 1),       # MB
        "memory_total": round(mem.total / (1024 * 1024), 1),     # MB
        "disk_used_gib": disk["disk_used_gib"],
        "disk_total_gib": disk["disk_total_gib"],
        "disk_percent": disk["disk_percent"],
        "disk_display": disk["disk_display"],
        "uptime": uptime,                                         # seconds
        "server_start_time": int(psutil.boot_time()),            # Unix ts of OS boot
        "sandbox_id": SANDBOX_ID,                                # stable per-machine id
    }


def stamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    args = parse_args()
    base = args.url.rstrip("/")
    url = base + "/api/metrics"
    headers = {
        "Authorization": f"Bearer {args.key}",
        "Content-Type": "application/json",
    }

    # First cpu_percent call always returns 0.0; warm it up so the first
    # real reading reflects actual usage.
    psutil.cpu_percent(interval=None)
    # Track the boot time once; psutil.boot_time() is stable for the session.
    boot_time = psutil.boot_time()

    fails = 0
    print(f"[{stamp()}] Agent started → {url} (every {args.interval}s)")
    print(f"[{stamp()}] Sandbox ID: {SANDBOX_ID}")
    print(f"[{stamp()}] Dashboard:  {base}/{SANDBOX_ID}")
    print(f"[{stamp()}] Press Ctrl+C to stop.")

    while True:
        try:
            metrics = collect_metrics(args.disk_path)
            metrics["timestamp"] = datetime.datetime.now().isoformat()

            resp = requests.post(url, json=metrics, headers=headers, timeout=10)

            if resp.status_code == 200:
                fails = 0
                print(
                    f"[{stamp()}] ✓ Sent — "
                    f"CPU: {metrics['cpu']}% | "
                    f"RAM: {metrics['memory_used']}MB | "
                    f"Disk: {metrics['disk_display']} | "
                    f"Uptime: {metrics['uptime']}s"
                )
            else:
                fails += 1
                print(
                    f"[{stamp()}] ✗ Server rejected ({resp.status_code}): {resp.text}"
                )
        except requests.exceptions.RequestException as e:
            fails += 1
            note = " (retrying…)" if fails < RETRY_WARN_AFTER else \
                f" (retrying… — {fails} consecutive failures, check the server/URL/key)"
            print(f"[{stamp()}] ✗ Network error: {e}{note}")
        except Exception as e:  # noqa: BLE001 - keep the agent alive on surprises
            fails += 1
            print(f"[{stamp()}] ✗ Unexpected error: {e}")

        time.sleep(max(0.1, args.interval))

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print(f"\n[{stamp()}] Agent stopped.")
        sys.exit(0)
