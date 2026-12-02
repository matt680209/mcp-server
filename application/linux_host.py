from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import paramiko

HOSTS_FILE = Path(__file__).resolve().parents[1] / "data" / "host.json"
_LOGGER = logging.getLogger(__name__)


async def _send_ssh_command(host: str,
                           port: int,
                           username: str,
                           command: str,
                           key_file: str | None = None,
                           password: str | None = None) -> tuple[str, str, int]:
    def run() -> tuple[str, str, int]:
        client = paramiko.SSHClient()
        #client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(host,
                           port=port,
                           username=username,
                           key_filename=key_file,
                           #password=password,
                           timeout=10,
            )
            _, stdout, stderr = client.exec_command(command, timeout=60)
            output = stdout.read().decode(errors="replace")
            error = stderr.read().decode(errors="replace")
            return output, error, stdout.channel.recv_exit_status()
        finally:
            client.close()

    return await asyncio.to_thread(run)


async def run_on_available_host(command: str, program: str) -> tuple[str, str, int]:
    hosts = json.loads(HOSTS_FILE.read_text(encoding="utf-8"))
    failures: list[str] = []
    for entry in hosts.values():
        if entry.get("program") != program:
            continue
        try:
            return await _send_ssh_command(
                entry["host"],
                int(entry.get("port")),
                entry["username"],
                command,
                entry.get("key_file") or None,
                entry.get("password") or None,
            )
        except (paramiko.SSHException, OSError) as exc:
            failures.append(f"{entry.get('host')}: {exc}")
            _LOGGER.warning("SSH host %s unavailable: %s", entry.get("host"), exc)
    raise RuntimeError(f"Remote host is not available for program '{program}' in {HOSTS_FILE.name}. " + "; ".join(failures))
