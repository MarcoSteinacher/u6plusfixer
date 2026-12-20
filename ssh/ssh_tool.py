#!/usr/bin/env python3
"""
ssh_tool.py - SSH-based diagnostic and management tool for UniFi U6+ access points.

Provides:
  - SSH connection, command execution, and file transfer (without scp).
  - Diagnostic information collection and persistent JSON storage.
  - CSV export and multi-AP batch processing.
"""

import argparse
import csv
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- constants
SSH_OPTS = [
    ("-o", "StrictHostKeyChecking=no"),
    ("-o", "UserKnownHostsFile=/dev/null"),
    ("-o", "LogLevel=ERROR"),
    ("-o", "BatchMode=yes"),
    ("-o", "ConnectTimeout=10"),
]

DEFAULT_USER = "admin"
DEFAULT_JSON_PATH = "ap_diagnostics.json"
DEFAULT_CSV_PATH = "ap_diagnostics.csv"

EMMC_ERROR_MATCH_GREP = "grep -iE 'msdc|mmc|blk|I/O|read-only|cmd_err|timeout|crc'"
EMMC_ERROR_EXCLUDE_GREP = "grep -vE 'daemon.info mcad: |daemon.info stahtd: '"

# --------------------------------------------------------------------------- helpers

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_subprocess(cmd: List[str], stdin: Optional[bytes] = None, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        input=stdin,
        capture_output=capture,
        text=capture,
        check=False,
    )


# --------------------------------------------------------------------------- SSH connection

class SSHConnection:
    """Manages an SSH connection to a UniFi AP using subprocess (no scp)."""

    def __init__(self, ip: str, username: str = DEFAULT_USER, password: Optional[str] = None):
        self.ip = ip
        self.username = username
        self.password = password
        self._target = f"{username}@{ip}"

    def _build_ssh_cmd(self, remote_cmd: str) -> List[str]:
        """Build the base ssh command list."""
        opts = []
        for opt in SSH_OPTS:
            if isinstance(opt, (list,tuple)) and len(opt) > 1:
                if self.password and opt[1] == "BatchMode=yes":
                    # Remove BatchMode=yes when using password auth
                    continue
                for o in opt:
                    opts.append(o)
            else:
                opts.append(opt)
        if self.password:
            cmd = ["sshpass", "-p", self.password, "ssh"] + opts + [self._target]
        else:
            cmd = ["ssh"] + opts + [self._target]
        if remote_cmd:
            cmd.append(remote_cmd)
        return cmd

    def test_connection(self) -> bool:
        """Return True if the AP is reachable over SSH."""
        result = _run_subprocess(self._build_ssh_cmd("true"))
        return result.returncode == 0

    def run(self, remote_cmd: str) -> str:
        """Execute a remote command and return combined stdout+stderr."""
        result = _run_subprocess(self._build_ssh_cmd(remote_cmd))
        return (result.stdout or "") + (result.stderr or "")

    def run_script(self, script_text: str, args: str = "") -> List[str]:
        """Pipe a multi-line shell script to the remote host via stdin."""
        cmd = self._build_ssh_cmd(f"sh -s {args}")
        result = _run_subprocess(cmd, stdin=(script_text + "\n").encode("utf-8"))
        out = (result.stdout or "") + (result.stderr or "")
        return out.strip().splitlines()

    def upload(self, local_path: pathlib.Path, remote_path: str) -> None:
        """Copy a local file to the AP via ssh cat (no scp)."""
        data = local_path.read_bytes()
        l_hash = hashlib.sha256(data).hexdigest()
        for attempt in range(1, 3):
            result = _run_subprocess(
                self._build_ssh_cmd(f"cat > {remote_path}"),
                stdin=data,
            )
            if result.returncode != 0:
                continue
            r_hash = self.run(f"sha256sum {remote_path}").split()[0]
            if l_hash == r_hash:
                return
        raise RuntimeError(f"Upload of {local_path.name} failed after 2 attempts")

    def download(self, remote_path: str, local_path: pathlib.Path) -> None:
        """Copy a remote file from the AP via ssh cat (no scp)."""
        r_hash = self.run(f"sha256sum {remote_path}").split()[0]
        for attempt in range(1, 3):
            result = subprocess.run(
                self._build_ssh_cmd(f"cat {remote_path}"),
                capture_output=True,
                check=False,
            )
            if result.returncode != 0:
                continue
            local_path.write_bytes(result.stdout)
            l_hash = hashlib.sha256(result.stdout).hexdigest()
            if l_hash == r_hash:
                return
        raise RuntimeError(f"Download of {remote_path} failed after 2 attempts")

    def copy_and_execute(self, local_script: pathlib.Path, remote_path: str = "/tmp/remote_script.sh", args: str = "") -> List[str]:
        """Upload a local script and execute it on the AP."""
        self.upload(local_script, remote_path)
        return self.run_script(self.run(f"cat {remote_path}"), args)


# --------------------------------------------------------------------------- diagnostic collector

class DiagnosticCollector:
    """Collects diagnostic information from a UniFi U6+ AP over SSH."""

    def __init__(self, ssh: SSHConnection):
        self.ssh = ssh

    def collect(self) -> Dict[str, Any]:
        """Gather all diagnostic data and return it as a dict."""
        data: Dict[str, Any] = {
            "collected_at": _now_iso(),
            "ip": self.ssh.ip,
        }

        data["mac_address"] = self._get_mac()
        data["hostname"] = self._get_hostname()
        data["ap_name"] = self._get_ap_name()
        data["ip_address"] = self._get_ip_address()
        data["emmc"] = self._get_emmc_info()
        data["firmware_version"] = self._get_firmware_version()
        data["kernel_version"] = self._get_kernel_version()
        data["fwupdate_blocked"] = self._is_fwupdate_blocked()
        data["emmc_io_errors"] = self._get_emmc_io_errors()
        data["e2p_sha256sum"] = self._get_e2p_sha256sum()
        data["board_info"] = self._get_board_info()
        data["emmc_status"] = self._get_emmc_status()
        data["storage_writable"] = self._test_storage_writable()
        data["ext_csd_warning"] = self._check_ext_csd_warning()
        data["dmesg_errors"] = self._get_dmesg_storage_errors()

        return data

    def _get_mac(self) -> str:
        out = self.ssh.run("cat /sys/class/net/eth0/address").strip()
        return out.replace(":", "").upper() if out else "UNKNOWN"

    def _get_hostname(self) -> str:
        return self.ssh.run("uname -n").strip() or "UNKNOWN"

    def _get_ap_name(self) -> str:
        out = self.ssh.run("cat /proc/ubnthal/system.info 2>/dev/null | grep -iE 'hostname|name' | head -n1")
        m = re.search(r"=\s*(.+)", out)
        return m.group(1).strip() if m else "UNKNOWN"

    def _get_ip_address(self) -> str:
        out = self.ssh.run("ip addr show dev br0 2>/dev/null | grep 'inet ' | head -n1")
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m:
            return m.group(1)
        out = self.ssh.run("ip addr show dev br-lan 2>/dev/null | grep 'inet ' | head -n1")
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
        return m.group(1) if m else self.ssh.run("ip addr show dev eth0 2>/dev/null | grep 'inet ' | head -n1 | awk '{print $2}' | cut -d/ -f1").strip() or "UNKNOWN"

    def _get_emmc_info(self) -> Dict[str, str]:
        keys = ["name", "cid", "date", "life_time", "pre_eol_info"]
        info: Dict[str, str] = {}
        for key in keys:
            out = self.ssh.run(f"cat /sys/block/mmcblk0/device/{key} 2>/dev/null").strip()
            info[key] = out or "UNKNOWN"
        ext_csd = self.ssh.run("cat /sys/kernel/debug/mmc0/mmc0:0001/ext_csd 2>/dev/null").strip()
        info["ext_csd"] = ext_csd or "UNKNOWN"
        return info

    def _get_firmware_version(self) -> str:
        out = self.ssh.run("cat /etc/version 2>/dev/null").strip()
        if len(out) > 3 and "." in out:
            return out
        out = self.ssh.run("cat /proc/ubnthal/system.info 2>/dev/null | grep -iE 'firmware|version' | head -n1")
        m = re.search(r"=\s*(.+)", out)
        if m:
            return m.group(1).strip()
        out = self.ssh.run("ubntbox info 2>/dev/null | grep -i version | head -n1")
        m = re.search(r":\s*(.+)", out)
        return m.group(1).strip() if m else "UNKNOWN"

    def _get_kernel_version(self) -> str:
        return self.ssh.run("uname -r").strip() or "UNKNOWN"

    def _is_fwupdate_blocked(self) -> bool:
        out = self.ssh.run(f"grep disabled /sbin/fwupdate 2>/dev/null")
        if "Firmware update refused" in out:
            return True
        return False

    def _get_emmc_io_errors(self) -> List[str]:
        out = self.ssh.run(
            f"{ EMMC_ERROR_MATCH_GREP } /var/log/messages* | { EMMC_ERROR_EXCLUDE_GREP } | tail -n 200"
        )
        lines = [l.strip() for l in out.strip().splitlines() if l.strip()]
        return lines

    def _get_e2p_sha256sum(self) -> str:
        out = self.ssh.run("sha256sum /lib/firmware/e2p 2>/dev/null").strip()
        return out.split(" ")[0] or "UNKNOWN"

    def _get_board_info(self) -> Dict[str, str]:
        out = self.ssh.run("cat /proc/ubnthal/system.info 2>/dev/null")
        info: Dict[str, str] = {}
        for line in out.splitlines():
            m = re.match(r"(\w+)\s*=\s*(.+)", line)
            if m:
                info[m.group(1).lower()] = m.group(2).strip()
        return info

    def _get_emmc_status(self) -> Dict[str, str]:
        out = self.ssh.run(
            "cat /sys/kernel/debug/mmc0/ios 2>/dev/null; "
            "echo -n  \"status: \" ; cat /sys/kernel/debug/mmc0/mmc0:0001/status 2>/dev/null"
        )
        status: Dict[str, str] = {}
        for line in out.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                status[k.strip().lower().replace(" ", "_")] = v.strip()
        return status

    def _test_storage_writable(self) -> bool:
        out = self.ssh.run(
            "touch /var/etc/persistent/test_rw 2>/dev/null && rm /var/etc/persistent/test_rw 2>/dev/null && echo WRITABLE"
        ).strip()
        return out == "WRITABLE"

    def _check_ext_csd_warning(self) -> bool:
        ext_csd = self.ssh.run("cat /sys/kernel/debug/mmc0/mmc0:0001/ext_csd 2>/dev/null | cut -c536-539").strip()
        return bool(re.match(r"^[0-9a-fA-F]+b0$", ext_csd))

    def _get_dmesg_storage_errors(self) -> List[str]:
        out = self.ssh.run(
            f"dmesg | { EMMC_ERROR_MATCH_GREP } | { EMMC_ERROR_EXCLUDE_GREP } | tail -n 20"
        )
        lines = [l.strip() for l in out.strip().splitlines() if l.strip()]
        return lines


# --------------------------------------------------------------------------- JSON storage

class JSONStorage:
    """Persistent JSON storage keyed by MAC address with history support."""

    def __init__(self, path: pathlib.Path):
        self.path = path
        self._data: Dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                print(f"Warning: could not load {self.path}: {e}", file=sys.stderr)
                self._data = {}
        else:
            self._data = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)

    def get(self, mac: str) -> Optional[Dict[str, Any]]:
        return self._data.get(mac.upper())

    def store(self, mac: str, data: Dict[str, Any]) -> bool:
        """
        Store diagnostic data for a MAC address.
        If the record exists and differs, move the old record to history.
        Returns True if a new/updated record was written.
        """
        mac = mac.upper()
        existing = self._data.get(mac)

        if existing is None:
            self._data[mac] = {
                "current": data,
                "history": [],
            }
            self.save()
            return True

        # Compare current data (excluding collected_at timestamp)
        current_copy = {k: v for k, v in data.items() if k != "collected_at"}
        existing_copy = {k: v for k, v in existing["current"].items() if k != "collected_at"}

        if current_copy == existing_copy:
            return False

        # Move existing current to history
        existing["history"].append(existing["current"])
        existing["current"] = data
        self.save()
        return True

    def all_macs(self) -> List[str]:
        return list(self._data.keys())

    def get_current(self, mac: str) -> Optional[Dict[str, Any]]:
        record = self.get(mac)
        return record["current"] if record else None

    def get_last_ip(self, mac: str) -> Optional[str]:
        record = self.get_current(mac)
        return record.get("ip") if record else None


# --------------------------------------------------------------------------- CSV exporter

class CSVExporter:
    """Export current diagnostic records to a CSV file (one row per MAC)."""

    @staticmethod
    def export(storage: JSONStorage, csv_path: pathlib.Path) -> None:
        if not storage.all_macs():
            print("No records to export.", file=sys.stderr)
            return

        fieldnames = [
            "mac_address",
            "ip",
            "hostname",
            "ap_name",
            "firmware_version",
            "kernel_version",
            "emmc_name",
            "emmc_date",
            "emmc_life_time",
            "emmc_pre_eol_info",
            "emmc_cid",
            "fwupdate_blocked",
            "emmc_io_error_count",
            "storage_writable",
            "dmsg_error_count",
            "ext_csd_warning",
            "collected_at",
            "e2p_sha256sum",
            "board_cpu",
            "board_mfgweek",
            "board_qrid",
            "emmc_status_clock",
            "emmc_status_actual_clock",
            "emmc_status_vdd",
            "emmc_status_bus_mode",
            "emmc_status_chip_select",
            "emmc_status_power_mode",
            "emmc_status_bus_width",
            "emmc_status_timing_spec",
            "emmc_status_signal_voltage",
            "emmc_status_driver_type",
            "emmc_status_status",
        ]

        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for mac in storage.all_macs():
                record = storage.get_current(mac)
                if not record:
                    continue
                emmc = record.get("emmc", {})
                emmc_status = record.get("emmc_status", {})
                board = record.get("board_info", {})
                row = {
                    "mac_address": mac,
                    "ip": record.get("ip_address", record.get("ip", "")),
                    "hostname": record.get("hostname", ""),
                    "ap_name": record.get("ap_name", ""),
                    "firmware_version": record.get("firmware_version", ""),
                    "kernel_version": record.get("kernel_version", ""),
                    "emmc_name": emmc.get("name", ""),
                    "emmc_date": emmc.get("date", ""),
                    "emmc_life_time": emmc.get("life_time", ""),
                    "emmc_pre_eol_info": emmc.get("pre_eol_info", ""),
                    "emmc_cid": emmc.get("cid", ""),
                    "fwupdate_blocked": record.get("fwupdate_blocked", False),
                    "emmc_io_error_count": len(record.get("emmc_io_errors", [])),
                    "storage_writable": record.get("storage_writable", False),
                    "dmsg_error_count": len(record.get("dmesg_errors", [])),
                    "ext_csd_warning": record.get("ext_csd_warning", False),
                    "collected_at": record.get("collected_at", ""),
                    "e2p_sha256sum": record.get("e2p_sha256sum", ""),
                    "board_cpu": board.get("cpu", ""),
                    "board_mfgweek": board.get("mfgweek", ""),
                    "board_qrid": board.get("qrid", ""),
                    "emmc_status_clock": emmc_status.get("clock", ""),
                    "emmc_status_actual_clock": emmc_status.get("actual_clock", ""),
                    "emmc_status_vdd": emmc_status.get("vdd", ""),
                    "emmc_status_bus_mode": emmc_status.get("bus_mode", ""),
                    "emmc_status_chip_select": emmc_status.get("chip_select", ""),
                    "emmc_status_power_mode": emmc_status.get("power_mode", ""),
                    "emmc_status_bus_width": emmc_status.get("bus_width", ""),
                    "emmc_status_timing_spec": emmc_status.get("timing_spec", ""),
                    "emmc_status_signal_voltage": emmc_status.get("signal_voltage", ""),
                    "emmc_status_driver_type": emmc_status.get("driver_type", ""),
                    "emmc_status_status": emmc_status.get("status", ""),
                }
                writer.writerow(row)

        print(f"Exported {len(storage.all_macs())} record(s) to {csv_path}")


# --------------------------------------------------------------------------- multi-AP helper

class MultiAPHelper:
    """Process a list of APs (IPs or MACs) in a loop."""

    def __init__(self, storage: JSONStorage, username: str = DEFAULT_USER, password: Optional[str] = None):
        self.storage = storage
        self.username = username
        self.password = password

    def process(self, targets: List[str]) -> None:
        for target in targets:
            target = target.strip()
            if not target:
                continue

            ip: Optional[str] = None
            mac: Optional[str] = None

            if re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$", target):
                ip = target
            elif re.match(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$", target):
                mac = target.upper().replace(":", "")
                ip = self.storage.get_last_ip(mac)
                if not ip:
                    print(f"Skipping {target}: no known IP in storage.", file=sys.stderr)
                    continue
            elif re.match(r"^[0-9A-Fa-f]{12}$", target):
                mac = target.upper()
                ip = self.storage.get_last_ip(mac)
                if not ip:
                    print(f"Skipping {target}: no known IP in storage.", file=sys.stderr)
                    continue
            else:
                print(f"Skipping unrecognized target: {target}", file=sys.stderr)
                continue

            print(f"\n--- Processing {target} ({ip}) ---")
            try:
                ssh = SSHConnection(ip, self.username, self.password)
                if not ssh.test_connection():
                    print(f"  SSH unreachable at {ip}", file=sys.stderr)
                    continue

                collector = DiagnosticCollector(ssh)
                data = collector.collect()
                resolved_mac = data.get("mac_address", "UNKNOWN")

                updated = self.storage.store(resolved_mac, data)
                if updated:
                    print(f"  Stored/updated diagnostics for {resolved_mac}")
                else:
                    print(f"  No changes for {resolved_mac}")
            except Exception as e:
                print(f"  Error processing {target}: {e}", file=sys.stderr)


# --------------------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(
        description="SSH diagnostic and management tool for UniFi U6+ APs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Examples:
              python3 ssh_tool.py --ip 192.168.1.20 --collect
              python3 ssh_tool.py --ip 192.168.1.20 --run "cat /proc/version"
              python3 ssh_tool.py --ip 192.168.1.20 --upload local.sh /tmp/remote.sh
              python3 ssh_tool.py --ip 192.168.1.20 --download /tmp/log.txt ./log.txt
              python3 ssh_tool.py --ip 192.168.1.20 --exec-script local.sh
              python3 ssh_tool.py --targets 192.168.1.20,192.168.1.21 --collect-all
              python3 ssh_tool.py --export-csv diagnostics.csv
            """
        ),
    )
    ap.add_argument("--ip", help="Target AP IP address")
    ap.add_argument("--user", default=DEFAULT_USER, help=f"SSH username (default: {DEFAULT_USER})")
    ap.add_argument("--password", default=None, help="SSH password (if required)")
    ap.add_argument("--json", default=DEFAULT_JSON_PATH, help=f"JSON storage path (default: {DEFAULT_JSON_PATH})")

    ap.add_argument("--collect", action="store_true", help="Collect diagnostics and store in JSON")
    ap.add_argument("--run", metavar="CMD", help="Run a remote command and print output")
    ap.add_argument("--upload", nargs=2, metavar=("LOCAL", "REMOTE"), help="Upload local file to remote path")
    ap.add_argument("--download", nargs=2, metavar=("REMOTE", "LOCAL"), help="Download remote file to local path")
    ap.add_argument("--exec-script", metavar="LOCAL_SCRIPT", help="Upload and execute a local script on the AP")
    ap.add_argument("--targets", help="Comma-separated list of IPs or MACs to process")
    ap.add_argument("--collect-all", action="store_true", help="Collect diagnostics for all targets in --targets")
    ap.add_argument("--export-csv", metavar="CSV", help="Export current JSON records to CSV")

    args = ap.parse_args()

    storage = JSONStorage(pathlib.Path(args.json))

    if args.export_csv:
        CSVExporter.export(storage, pathlib.Path(args.export_csv))
        return

    if args.targets and args.collect_all:
        targets = [t.strip() for t in args.targets.split(",")]
        helper = MultiAPHelper(storage, username=args.user, password=args.password)
        helper.process(targets)
        return

    if not args.ip:
        ap.error("--ip is required unless using --targets or --export-csv")

    ssh = SSHConnection(args.ip, username=args.user, password=args.password)

    if not ssh.test_connection():
        print(f"SSH connection to {args.ip} failed.", file=sys.stderr)
        sys.exit(1)

    if args.run:
        print(ssh.run(args.run))
        return

    if args.upload:
        local, remote = args.upload
        ssh.upload(pathlib.Path(local), remote)
        print(f"Uploaded {local} -> {remote}")
        return

    if args.download:
        remote, local = args.download
        ssh.download(remote, pathlib.Path(local))
        print(f"Downloaded {remote} -> {local}")
        return

    if args.exec_script:
        script_path = pathlib.Path(args.exec_script)
        if not script_path.exists():
            ap.error(f"Script not found: {script_path}")
        result = ssh.copy_and_execute(script_path)
        print("\n".join(result))
        return

    if args.collect:
        collector = DiagnosticCollector(ssh)
        data = collector.collect()
        mac = data.get("mac_address", "UNKNOWN")
        updated = storage.store(mac, data)
        print(json.dumps(data, indent=2))
        if updated:
            print(f"\nStored/updated diagnostics for {mac}")
        else:
            print(f"\nNo changes for {mac}")
        return

    ap.print_help()


if __name__ == "__main__":
    main()
