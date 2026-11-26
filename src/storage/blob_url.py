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

Split blob URLs for both Azure (virtual-hosted) and Azurite (path-style).

Azure:   https://{account}.blob.core.windows.net/{container}/{blob}
Azurite: http://{host}:{port}/{account}/{container}/{blob}
"""
from urllib.parse import urlparse

_VIRTUAL_HOSTED_MARKER = ".blob.core."


def is_path_style_host(netloc: str) -> bool:
    """True when the account name is the first path segment, not the host."""
    return _VIRTUAL_HOSTED_MARKER not in netloc


def split_blob_url(url: str) -> tuple[str, str, str]:
    """Split a blob URL into (account_url, container, blob_path); any query is ignored."""
    parsed = urlparse(url.split("?", 1)[0])
    segments = [segment for segment in parsed.path.split("/") if segment]
    account_url = f"{parsed.scheme}://{parsed.netloc}"
    if is_path_style_host(parsed.netloc) and segments:
        account_url = f"{account_url}/{segments[0]}"
        segments = segments[1:]
    container = segments[0] if segments else ""
    blob_path = "/".join(segments[1:])
    return account_url, container, blob_path
