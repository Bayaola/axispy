"""Abstract base classes for AI media (image/audio) generation providers."""
from __future__ import annotations

from abc import ABC, abstractmethod


class ImageProvider(ABC):
    """Generates image assets. Implementations return raw image bytes."""

    name = "image"

    @abstractmethod
    def generate(self, prompt: str, width: int = 64, height: int = 64,
                 negative_prompt: str = "", seed: int = None) -> bytes:
        """Generate an image and return its encoded bytes (PNG/JPEG)."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the provider is configured and usable."""
        ...

    def describe(self) -> str:
        return self.name


class AudioProvider(ABC):
    """Generates audio assets (SFX / music). Implementations return encoded audio bytes."""

    name = "audio"
    file_extension = ".wav"

    @abstractmethod
    def generate(self, prompt: str, duration: float = 1.0, kind: str = "sfx",
                 seed: int = None) -> bytes:
        """Generate audio and return encoded bytes. kind is 'sfx' or 'music'."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the provider is configured and usable."""
        ...

    def describe(self) -> str:
        return self.name
