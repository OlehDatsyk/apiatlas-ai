"""Outbound URL validation and SSRF protection for the request engine.

Every URL the engine contacts goes through ``check_url``: the original request and every redirect hop. The
engine then connects to one of the *validated* IP addresses (the connection is pinned, see engine.py), so a
second DNS answer cannot redirect it elsewhere (DNS rebinding).

Blocked always: non-HTTP(S) schemes, credentials in URLs, cloud metadata and link-local addresses, multicast,
unspecified and reserved ranges, and database/cache/mail/remote-shell ports. Loopback and private networks are
blocked unless the host is in TARGET_ALLOWLIST, or ALLOW_PRIVATE_TARGETS=true outside production.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.config import get_settings

ALLOWED_SCHEMES = ("http", "https")
MAX_URL_LENGTH = 4000
# Database, cache, mail, remote-shell, container-runtime and similar service ports.
BLOCKED_PORTS = frozenset(
    {
        0, 21, 22, 23, 25, 53, 110, 111, 135, 139, 143, 389, 445, 465, 587, 636, 873, 993, 995, 1433, 1521,
        2049, 2375, 2376, 2379, 2380, 3306, 3389, 4369, 5432, 5672, 5984, 6379, 6443, 7001, 8500,
        9042, 9092, 9200, 9300, 10250, 10255, 11211, 15672, 25565, 27017, 27018, 28017,
    }
)  # fmt: skip
_HOST_RE = re.compile(r"^(?=.{1,253}$)(?!-)[a-z0-9_-]{1,63}(?<!-)(\.(?!-)[a-z0-9_-]{1,63}(?<!-))*$")
# Always blocked, even when private targets are allowed.
_ALWAYS_BLOCKED = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "169.254.0.0/16",  # link-local, incl. 169.254.169.254 cloud metadata (AWS, GCP, Azure, ...)
        "100.100.100.200/32",  # Alibaba Cloud metadata
        "192.0.0.0/24",  # IETF protocol assignments (incl. Oracle Cloud 192.0.0.192)
        "224.0.0.0/4",
        "240.0.0.0/4",
        "255.255.255.255/32",
        "::/128",
        "fe80::/10",
        "fd00:ec2::254/128",  # AWS IPv6 metadata
        "ff00::/8",
    )
]
# Host names that always mean cloud metadata services.
_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata",
        "metadata.azure.internal",
        "instance-data",
        "instance-data.ec2.internal",
    }
)


class TargetError(ValueError):
    """The URL may not be contacted. The message is safe to show to the user."""


@dataclass
class Target:
    url: str
    scheme: str
    host: str
    port: int
    ips: list[str] = field(default_factory=list)

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.host_for_url}" + (
            "" if self.port == self.default_port else f":{self.port}"
        )

    @property
    def default_port(self) -> int:
        return 443 if self.scheme == "https" else 80

    @property
    def host_for_url(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def host_header(self) -> str:
        return self.host_for_url + ("" if self.port == self.default_port else f":{self.port}")


def _unwrap(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """IPv4-mapped, 6to4, Teredo and NAT64 IPv6 addresses are judged by the IPv4 address they carry."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip.sixtofour:
            return ip.sixtofour
        if ip.teredo:
            return ip.teredo[1]
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip


def private_allowed(host: str) -> bool:
    s = get_settings()
    if host in s.allowlisted_hosts:
        return True
    return s.allow_private_targets and not s.is_production


def blocked_reason(ip_text: str, allow_private: bool) -> str | None:
    try:
        ip = _unwrap(ipaddress.ip_address(ip_text.split("%", 1)[0]))
    except ValueError:
        return "not an IP address"
    if any(ip in net for net in _ALWAYS_BLOCKED if net.version == ip.version):
        return "a link-local, cloud metadata, multicast or reserved address"
    if ip.is_global:
        return None
    if allow_private and (ip.is_loopback or ip.is_private):
        return None
    return "a private, loopback or internal address"


def normalise_host(raw: str) -> str:
    host = raw.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise TargetError("The host name is not valid.") from exc
    if not _HOST_RE.match(host):
        raise TargetError("The host name is not valid.")
    # Decimal, octal and hex shorthands for IP addresses (http://2130706433/, http://0x7f.1/).
    if re.fullmatch(r"[0-9.x]+", host) or re.fullmatch(r"0x[0-9a-f.]+", host):
        raise TargetError("Numeric host names must be written as a normal IP address.")
    if host in _METADATA_HOSTS:
        raise TargetError("Cloud metadata services cannot be contacted.")
    return host


def parse_url(url: str) -> Target:
    url = (url or "").strip()
    if not url:
        raise TargetError("Enter a URL.")
    if len(url) > MAX_URL_LENGTH:
        raise TargetError(f"The URL is too long ({MAX_URL_LENGTH} characters at most).")
    if any(c in url for c in "\r\n\t\\ ") or any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise TargetError("The URL contains characters that are not allowed (encode spaces as %20).")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise TargetError("Only http:// and https:// URLs can be requested.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise TargetError("Credentials in the URL are not allowed. Use the Auth tab or environment secrets.")
    if not parts.hostname:
        raise TargetError("The URL needs a host name.")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise TargetError("The port is not valid.") from exc
    if port in BLOCKED_PORTS:
        raise TargetError(f"Port {port} belongs to a non-web service and cannot be requested.")
    return Target(url=url, scheme=parts.scheme.lower(), host=normalise_host(parts.hostname), port=port)


def resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise TargetError(f"The host {host} could not be resolved.") from exc
    ips = sorted({str(info[4][0]) for info in infos})
    if not ips:
        raise TargetError(f"The host {host} could not be resolved.")
    return ips


def check_url(url: str) -> Target:
    """Validate a URL and its DNS answers. Every resolved address must be allowed (no mixed answers)."""
    target = parse_url(url)
    settings = get_settings()
    if not settings.outbound_host_allowed(target.host):
        approved = ", ".join(settings.outbound_hosts) or "none yet - only this server's mock APIs"
        raise TargetError(
            f"This server only sends requests to hosts its operator approved ({approved}). "
            f"{target.host} is not one of them."
        )
    allow_private = private_allowed(target.host)
    try:
        ipaddress.ip_address(target.host)
        target.ips = [target.host]
    except ValueError:
        target.ips = resolve(target.host, target.port)
    for ip in target.ips:
        reason = blocked_reason(ip, allow_private)
        if reason:
            if target.ips == [target.host]:
                raise TargetError(f"{target.host} is {reason} and cannot be requested from this server.")
            raise TargetError(
                f"{target.host} resolves to {reason}, which cannot be requested from this server."
            )
    return target
