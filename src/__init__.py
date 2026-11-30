"""
EMT (Emilia-tan) Translator
Re:Zero Web Novel Çoklu Kaynak (WCT EN / Syosetu JP) Türkçe Çeviri Aracı
"""

__version__ = "1.2.3"
__author__ = "EMT Project"

from .config import Config, get_config
from .logger import get_logger, setup_logger
from .exceptions import (
    EMTBaseError,
    APIError,
    QuotaExceededError,
    RateLimitError,
    ServiceUnavailableError,
    ModelCooldownError,
    GeminiResponseError,
    AllKeysExhaustedError,
    TranslationError,
    TranslationCancelledError,
    ScrapingError,
    PageNotFoundError,
    ContentParseError,
    SourceNotAvailableError,
    CheckpointError,
    CheckpointNotFoundError,
    CheckpointCorruptedError,
    EPUBError,
    ConfigError,
    GlossaryError,
)

__all__ = [
    "__version__",
    "__author__",
    "Config",
    "get_config",
    "get_logger",
    "setup_logger",
    "EMTBaseError",
    "APIError",
    "QuotaExceededError",
    "RateLimitError",
    "ServiceUnavailableError",
    "ModelCooldownError",
    "GeminiResponseError",
    "AllKeysExhaustedError",
    "TranslationError",
    "TranslationCancelledError",
    "ScrapingError",
    "PageNotFoundError",
    "ContentParseError",
    "SourceNotAvailableError",
    "CheckpointError",
    "CheckpointNotFoundError",
    "CheckpointCorruptedError",
    "EPUBError",
    "ConfigError",
    "GlossaryError",
]
