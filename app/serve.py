"""Runs the API on 0.0.0.0 as always, plus the IPv6 loopback.

Windows resolves "localhost" to ::1 first. With nothing listening there, every call to
http://localhost:8000 waits 2 seconds before falling back to IPv4. Only the loopback
address is added, so the server is not exposed to any additional network.
"""

import argparse
import socket

import uvicorn


def open_sockets(port: int) -> list[socket.socket]:
    sockets = [socket.create_server(("0.0.0.0", port))]
    try:
        sockets.append(socket.create_server(("::1", port), family=socket.AF_INET6))
    except OSError as exc:  # IPv6 disabled on this machine: IPv4 is enough
        print(f"No IPv6 loopback: {exc}", flush=True)
    return sockets


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    port = parser.parse_args().port
    sockets = open_sockets(port)
    uvicorn.Server(uvicorn.Config("app.main:app", port=port)).run(sockets=sockets)


if __name__ == "__main__":
    main()
