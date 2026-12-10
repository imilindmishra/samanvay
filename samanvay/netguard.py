"""Outbound-call guard: SAMANVAY makes no cloud calls and uses no cloud AI.

install() patches socket.socket.connect / connect_ex / sendto so any connection to a non-loopback address raises
OutboundBlocked. Loopback (127.0.0.0/8, ::1, 'localhost') and Unix sockets stay allowed. Host names other than
'localhost' are refused without a DNS lookup. Call it at the start of every server process (web, worker).
"""
import ipaddress, socket


class OutboundBlocked(OSError):
    pass


_orig = {}


def _allowed(sock, address):
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    if str(host).lower() in ("localhost", "localhost."):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _wrap(name):
    orig = _orig[name]

    def guarded(self, *args):
        address = args[-1]  # connect(addr), connect_ex(addr), sendto(data[, flags], addr)
        if not _allowed(self, address):
            raise OutboundBlocked(f"outbound connection blocked: {address!r} (SAMANVAY makes no outbound calls)")
        return orig(self, *args)
    return guarded


def install():
    """Idempotent."""
    if _orig:
        return
    for name in ("connect", "connect_ex", "sendto"):
        _orig[name] = getattr(socket.socket, name)
        setattr(socket.socket, name, _wrap(name))


def installed():
    return bool(_orig)
