"""Define the repository contract for Casedb ontology reference data."""

import abc

from gen_epix.fastapp import BaseRepository


class BaseOntologyRepository(BaseRepository, abc.ABC):
    """Provide the shared repository base for ontology persistence."""
