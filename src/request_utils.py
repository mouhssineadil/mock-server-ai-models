"""
This software has been developed by Mediakind.

Copyright (c) 2026 Mediakind.

COPYRIGHT:
    This file is the property of Mediakind.
    It cannot be copied, used, or modified without obtaining
    an authorization from the authors or a mandated
    member of Mediakind.
    If such an authorization is provided, any modified version or
    copy of the software must contain this header.

 WARRANTIES:
    This software is made available by the authors in the hope
    that it will be useful, but without any warranty.
    Mediakind.com is not liable for any consequence related to the
    use of the provided software.

Helpers shared by the provider routers.
"""
from fastapi import Request

from config import settings


def get_base_url(request: Request) -> str:
    """Resolve the externally-visible base URL for building callback URLs.

    Precedence:
      1. ``settings.public_base_url`` – explicit override (e.g. a stable CDN
         or custom domain), when configured.
      2. The incoming request, honouring reverse-proxy forwarding headers
         (``X-Forwarded-Proto`` / ``X-Forwarded-Host``) so the URL reflects
         the host the client actually reached (Azure App Service, ingress,
         load balancer, ...) rather than the internal ``localhost`` bind.
    """
    if settings.public_base_url:
        return settings.public_base_url.rstrip("/")

    forwarded_host = request.headers.get("x-forwarded-host")
    forwarded_proto = request.headers.get("x-forwarded-proto")

    host = forwarded_host or request.headers.get("host")
    if host:
        # X-Forwarded-* may carry a comma-separated list; take the first hop.
        host = host.split(",")[0].strip()
        scheme = (forwarded_proto or request.url.scheme).split(",")[0].strip()
        return f"{scheme}://{host}"

    # Fallback: whatever the ASGI server saw.
    return str(request.base_url).rstrip("/")
