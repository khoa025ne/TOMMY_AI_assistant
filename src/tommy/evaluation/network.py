"""Process-local socket audit for the offline acceptance runner."""

import ipaddress
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass


class NetworkDenied(OSError):
    pass


@dataclass(eq=False)
class NetworkAudit:
    denied: int = 0


_ACTIVE: list[NetworkAudit] = []
_INSTALLED = False
_ADDRESS_EVENTS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})
_LOOPBACK = frozenset({ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")})


def _loopback(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return ipaddress.ip_address(value) in _LOOPBACK
    except ValueError:
        return False


def _audit(event: str, args: tuple[object, ...]) -> None:
    if not _ACTIVE or not event.startswith("socket."):
        return
    host = None
    if event in _ADDRESS_EVENTS or event == "socket.getnameinfo":
        address = args[0] if event == "socket.getnameinfo" else args[-1]
        if isinstance(address, tuple) and address:
            host = address[0]
    elif event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = args[0]
    else:
        return
    if not _loopback(host):
        for audit in _ACTIVE:
            audit.denied += 1
        raise NetworkDenied("outbound network denied by offline evaluation")


@contextmanager
def offline_network() -> Iterator[NetworkAudit]:
    global _INSTALLED
    if not _INSTALLED:
        sys.addaudithook(_audit)
        _INSTALLED = True
    audit = NetworkAudit()
    _ACTIVE.append(audit)
    try:
        yield audit
    finally:
        _ACTIVE.remove(audit)
