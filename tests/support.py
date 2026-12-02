"""Shared test helpers for isolated local sockets."""
import socket


def free_port() -> int:
    """Reserve and return an available ephemeral loopback TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]
