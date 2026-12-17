"""Future, independently licensed sources. The OHLCV engine imports neither provider."""

from collections.abc import Iterable, Mapping
from typing import Protocol


class DeltaOpenInterest(Protocol):
    def open_interest(self, contract: str, start: int, end: int) -> Iterable[Mapping]:
        """Contract observations, with explicit timestamps and units."""
        ...


class BasisDerivatives(Protocol):
    def exposures(self, underlying: str, expiry: str, as_of: int) -> Iterable[Mapping]:
        """Strike-level open interest and gamma exposure with vendor provenance."""
        ...
