"""Exercise the packaged Office actions through a disposable official Action Server."""

import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import mcp_client
import pytest
from package_layout import package_files, stage_package

ROOT = Path(__file__).resolve().parents[1]
SERVER = os.environ.get("OFFICE_BRIDGE_TEST_SERVER")


@pytest.mark.skipif(not SERVER, reason="OFFICE_BRIDGE_TEST_SERVER is unset")
def test_packaged_mcp(tmp_path, monkeypatch):
    env = {**os.environ, "LOCALAPPDATA": str(tmp_path / "private")}
    for relative, source in package_files(ROOT).items():
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    stage_package(tmp_path)
    package = tmp_path / ".package"
    subprocess.run(
        [
            SERVER,
            "package",
            "build",
            "--input-dir",
            str(package),
            "--output-dir",
            str(tmp_path),
            "--datadir",
            str(tmp_path / "build"),
            "--json",
        ],
        check=True,
        env=env,
        timeout=300,
    )
    with zipfile.ZipFile(tmp_path / "desktop-office.zip") as archive:
        assert {name for name in archive.namelist() if not name.endswith("/")} == {
            relative.as_posix() for relative in package_files(ROOT)
        } | {"__action_server_metadata__.json"}
        archive.extractall(tmp_path / "installed")

    for mode in ("full", "compact"):
        command = [sys.executable, "-m", "actions.server"] if mode == "full" else [SERVER]
        log = tmp_path / f"{mode}.log"
        with (
            log.open("wb") as output,
            subprocess.Popen(
                [
                    *command,
                    "start",
                    "--dir",
                    str(tmp_path / "installed"),
                    "--datadir",
                    str(tmp_path / mode),
                    "--address",
                    "127.0.0.1",
                    "--port",
                    "0",
                    "--min-processes",
                    "0",
                    "--max-processes",
                    "1",
                    "--mcp-catalog-mode",
                    mode,
                ],
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            ) as server,
        ):
            try:
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline and server.poll() is None:
                    match = re.search(
                        r"Local MCP endpoint:\s*(http://127\.0\.0\.1:\d+/mcp)",
                        log.read_text(errors="replace"),
                    )
                    if match:
                        break
                    time.sleep(0.25)
                else:
                    pytest.fail(log.read_text(errors="replace"))
                endpoint = match[1]
                monkeypatch.setattr(mcp_client, "mcp_url", lambda _: endpoint)
                with mcp_client.MCPClient() as client:
                    verify_catalog(client, mode)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def verify_catalog(client, mode):
    tools = {tool["name"]: tool for tool in client.tools()}
    assert ("teams_list_chats" in tools) == (mode == "full")
    assert {
        "catalog_search",
        "catalog_describe",
        "catalog_call",
        "teams_web_send_chat",
    } <= tools.keys()
    uri = tools["office_present_messages"]["_meta"]["ui"]["resourceUri"]
    resources = client.rpc("resources/list")["resources"]
    assert any(resource["uri"] == uri for resource in resources)
    search = mcp_client.unwrap(client.call("catalog_search", {"query": "teams_list_chats"}))
    description = mcp_client.unwrap(
        client.call(
            "catalog_describe", {"names": ["teams_list_chats"], "revision": search["revision"]}
        )
    )
    assert not description["stale"]
    assert description["results"][0]["name"] == "teams_list_chats"
    assert description["results"][0]["catalog_callable"]
    assert client.call(
        "catalog_call", {"name": "teams_list_chats", "revision": "0" * 64, "arguments": {}}
    )["isError"]
    arguments = {"view": {"cards": [{"heading": "Synthetic card"}]}}
    result = mcp_client.unwrap(client.call("office_present_messages", arguments))
    assert result["view"]["cards"][0]["heading"] == "Synthetic card"
    with pytest.raises(RuntimeError, match=r"MCP tools/call failed"):
        client.call("office_present_messages", {"view": {"cards": [{}]}})
