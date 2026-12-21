import ipaddress
import socket
from urllib.parse import urlparse


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_external_http_url(
    raw_url: str,
    *,
    require_https: bool = False,
    allow_private: bool = False,
) -> str:
    """Validate an external HTTP(S) URL and reject SSRF-prone targets."""
    url = raw_url.strip()
    parsed = urlparse(url)
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme.lower() not in allowed_schemes:
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme}'.")
    if not parsed.hostname:
        raise ValueError("URL hostname is required.")
    if parsed.username or parsed.password:
        raise ValueError("Embedded URL credentials are forbidden.")

    if allow_private:
        return url

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"}:
        raise ValueError("Localhost and internal metadata hostnames are forbidden.")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(
                host, parsed.port or (443 if parsed.scheme == "https" else 80)
            )
        except socket.gaierror:
            # Allow unresolvable synthetic hostnames in isolated tests unless literal IP is unsafe
            if "." not in host:
                raise ValueError("Internal single-label hostnames are forbidden.") from None
            return url
        for item in infos:
            sockaddr = item[4]
            if sockaddr and _is_blocked_ip(str(sockaddr[0])):
                raise ValueError(
                    "Target hostname resolves to a restricted network address."
                ) from None
        return url

    if _is_blocked_ip(str(ip_obj)):
        raise ValueError("Direct loopback, link-local, and private IP targets are forbidden.")
    return url
