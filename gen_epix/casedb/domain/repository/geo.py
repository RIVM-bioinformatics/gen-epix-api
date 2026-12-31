"""Define the repository contract for Casedb geographic reference data."""

import abc

from gen_epix.fastapp import BaseRepository


class BaseGeoRepository(BaseRepository, abc.ABC):
    """Provide the shared repository base for geographic persistence."""
