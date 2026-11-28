"""TLS context helpers for desktop Python and python-for-android (Cached)."""

import ssl
from functools import lru_cache

try:
    import certifi
except ImportError:
    certifi = None


@lru_cache(maxsize=1)
def create_verified_context() -> ssl.SSLContext:
    """Create and cache a hostname-validating SSLContext with bundled CA certificates."""
    context = ssl.create_default_context()
    if certifi is not None:
        try:
            context.load_verify_locations(cafile=certifi.where())
        except (OSError, ssl.SSLError):
            pass
    return context
