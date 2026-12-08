#!/usr/bin/env python3
"""Start the existing Daymark demo and share only the storefront on this Mac's Wi-Fi."""

import argparse
import asyncio
import errno
import ipaddress
import json
import subprocess
import time
import urllib.error
import urllib.request

PROJECT = "adaptive-shield"
SERVICES = ("redis", "backend", "worker", "gateway", "gateway-b", "proxy")
JUDGE = "http://127.0.0.1:8082"
DASHBOARD = "http://127.0.0.1:8083/dashboard"
LAN_PORT = 18082
OPEN_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait_until(check, seconds, message):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(2)
    raise RuntimeError(message)


def ready(url):
    try:
        with OPEN_LOCAL.open(url, timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def wifi_network():
    hardware_ports = subprocess.check_output(
        ["/usr/sbin/networksetup", "-listallhardwareports"], text=True
    ).splitlines()
    interface = next(
        (device.partition(":")[2].strip()
         for port, device in zip(hardware_ports, hardware_ports[1:])
         if port.startswith("Hardware Port: Wi-Fi") and device.startswith("Device:")),
        "en0",
    )
    config = subprocess.check_output(["/sbin/ifconfig", interface], text=True)
    for line in config.splitlines():
        fields = line.split()
        if fields[:1] == ["inet"] and "netmask" in fields:
            address = ipaddress.IPv4Address(fields[1])
            mask = ipaddress.IPv4Address(int(fields[fields.index("netmask") + 1], 16))
            network = ipaddress.IPv4Network(f"{address}/{mask}", strict=False)
            allowed = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
            if any(network.subnet_of(ipaddress.IPv4Network(prefix)) for prefix in allowed):
                return address, network
    raise RuntimeError("Connect this Mac to a private IPv4 Wi-Fi network and try again.")


def demo_containers():
    names = [f"{PROJECT}-{service}-1" for service in SERVICES]
    template = '{{json .Name}} {{json .State.Running}} {{json (index .Config.Labels "com.docker.compose.project")}}'
    result = subprocess.run(
        ["docker", "inspect", "--format", template, *names], capture_output=True, text=True
    )
    if result.returncode:
        raise RuntimeError("The existing adaptive-shield containers were not found. This launcher does not create containers.")
    running = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        name, state, project = map(json.loads, line.split())
        if project != PROJECT:
            raise RuntimeError("A named container does not belong to the expected demo project.")
        running[name.removeprefix("/")] = state
    if set(running) != set(names):
        raise RuntimeError("Could not confirm the full set of existing demo containers.")
    return [name for name in names if not running[name]]


def start_demo():
    subprocess.run(["/usr/bin/open", "-a", "Docker"], check=True)

    def docker_is_ready():
        return subprocess.run(
            ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode == 0

    print("Waiting for Docker Desktop…", flush=True)
    wait_until(docker_is_ready, 120, "Docker Desktop did not become ready within two minutes.")
    stopped = demo_containers()
    if stopped:
        subprocess.run(["docker", "start", *stopped], check=True)
    wait_until(lambda: ready(JUDGE + "/api/store/status") and ready(DASHBOARD),
               60, "The existing storefront API or dashboard did not become ready.")


async def copy_stream(reader, writer):
    while data := await asyncio.wait_for(reader.read(65536), timeout=60):
        writer.write(data)
        await asyncio.wait_for(writer.drain(), timeout=15)
    if writer.can_write_eof():
        writer.write_eof()


async def share_storefront(address, network):
    active = 0

    async def relay(reader, writer):
        nonlocal active
        peer = writer.get_extra_info("peername")
        if not peer or ipaddress.IPv4Address(peer[0]) not in network or active >= 48:
            writer.close()
            return
        active += 1
        upstream = None
        upload = None
        try:
            upstream_reader, upstream = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", 8082), timeout=2
            )
            upload = asyncio.create_task(copy_stream(reader, upstream))
            await copy_stream(upstream_reader, writer)
        except (OSError, TimeoutError):
            pass
        finally:
            if upload is not None:
                upload.cancel()
                await asyncio.gather(upload, return_exceptions=True)
            if upstream is not None:
                upstream.close()
            writer.close()
            active -= 1

    try:
        server = await asyncio.start_server(relay, str(address), LAN_PORT)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        # Leave any earlier relay or unrelated service on the preferred port alone.
        server = await asyncio.start_server(relay, str(address), 0)

    async with server:
        port = server.sockets[0].getsockname()[1]
        subprocess.run(["/usr/bin/open", DASHBOARD], check=True)
        print(f"\nOpen on both phones: http://{address}:{port}/demo/security")
        print(f"Private dashboard:   {DASHBOARD}")
        print("Use the same Wi-Fi on both phones. Keep this Terminal open.")
        print("Press Ctrl+C to close this LAN listener and leave Docker running.", flush=True)
        await server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report Wi-Fi settings without starting anything")
    args = parser.parse_args()
    try:
        address, network = wifi_network()
        if args.check:
            print(f"Wi-Fi: {address} ({network}). Preferred phone URL: http://{address}:{LAN_PORT}/demo/security")
            return
        start_demo()
        asyncio.run(share_storefront(address, network))
    except KeyboardInterrupt:
        print("\nLAN listener stopped. The Mac demo is still running.")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Could not start the LAN demo: {error}\n")


if __name__ == "__main__":
    main()
