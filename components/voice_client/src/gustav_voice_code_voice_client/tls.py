"""TLS for public services."""
from __future__ import annotations

import ssl


def public_context() -> ssl.SSLContext:
    """TLS for public services (Discord, Hugging Face): the certificate check of the OS, through truststore."""
    import truststore

    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
