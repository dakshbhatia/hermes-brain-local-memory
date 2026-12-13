"""Identify a Hermes dispatch by its provider, transport and complete model endpoint."""

import ipaddress
import re
from urllib.parse import urlsplit


# These are HTTP transports for which stock Hermes supplies a provider and base URL.
# A process name, a model alias, or an inferred default cannot identify a dispatch.
_HTTP_MODES = {"chat_completions", "anthropic_messages"}
_PROVIDER = re.compile(r"[a-z][a-z0-9_-]{0,63}", re.ASCII)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
# Paths outside these common API roots can contain tenant secrets. Do not store
# an unreviewable path, or silently drop it and merge two recipients.
_API_PATH = re.compile(r"(?:/(?:api|openai|v[0-9]{1,2}(?:(?:alpha|beta)[0-9]?)?)){0,4}", re.ASCII)


def dispatch_route(provider, base_url, api_mode):
    """Return a displayable, exact logical route from the execution middleware."""
    if not isinstance(provider, str) or not _PROVIDER.fullmatch(provider):
        return None
    if not isinstance(api_mode, str) or api_mode not in _HTTP_MODES:
        return None
    if not isinstance(base_url, str) or not base_url.isascii() or len(base_url) > 512:
        return None
    if any(ord(c) <= 32 or ord(c) == 127 or c in "\\?#%" for c in base_url):
        return None
    try:
        url = urlsplit(base_url)
        host, port = url.hostname, url.port
    except ValueError:
        return None
    if not host or url.username is not None or url.password is not None:
        return None
    # A trailing slash on the API root is equivalent to the SDK's joined URL.
    path = url.path.removesuffix("/")
    if port == 0 or url.netloc.endswith(":") or not _API_PATH.fullmatch(path):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in host.split(".")):
            return None
        loopback = host == "localhost"
        authority = host
    else:
        loopback = ip.is_loopback
        authority = f"[{ip}]" if ip.version == 6 else str(ip)
    if url.scheme != "https" and not (url.scheme == "http" and loopback):
        return None
    if port is not None:
        authority += f":{port}"
    return f"{provider} at {url.scheme}://{authority}{path} ({api_mode})"
