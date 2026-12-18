"""Define sequence category models and their shared entity metadata."""

from typing import ClassVar
from uuid import UUID, uuid5

from pydantic import Field

from gen_epix.commondb.domain.model.base import Model
from gen_epix.fastapp.domain import Entity, create_keys, create_links


class SeqCategorySet(Model):
    """Represents related sequence categories grouped under a stable code and name."""

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="seq_category_sets",
        table_name="seq_category_set",
        persistable=True,
        keys=create_keys({1: "code", 2: "name"}),
    )
    code: str = Field(description="The code of the category set", max_length=255)
    name: str = Field(description="The name of the category set", max_length=255)


class SeqCategory(Model):
    """Represents a sequence classification within a named sequence category set.

    Its id can be derived from its set's code and its own code with derive_id. A sample
    upload creates a new category with that id; reference data may use it too.
    """

    # The namespace of the ids derived by derive_id
    ID_NAMESPACE: ClassVar[UUID] = UUID("10cf7b44-957d-42fe-8620-7ba6b3ee4c0d")

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="seq_categories",
        table_name="seq_category",
        persistable=True,
        keys=create_keys({1: "code", 2: "name"}),
        links=create_links(
            {
                1: (
                    "seq_category_set_id",
                    SeqCategorySet,
                    "seq_category_set",
                )
            }
        ),
    )
    code: str = Field(description="The code of the category", max_length=255)
    name: str = Field(description="The name of the category", max_length=255)
    seq_category_set_id: UUID = Field(
        description="The ID of the sequence category set. FOREIGN KEY"
    )
    seq_category_set: SeqCategorySet | None = Field(
        default=None, description="The sequence category set"
    )

    @staticmethod
    def derive_id(seq_category_set_code: str, code: str) -> UUID:
        """Return the reproducible id of a category.

        The id is the uuid5 of "<seq_category_set_code>.<code>" in ID_NAMESPACE, so that
        a category created by a sample upload and the same category in reference data get
        the same id. It depends on the codes only, not on the id of the set. The code is
        used as given: codes that differ only in case give different ids.

        Args:
            seq_category_set_code: The code of the category set.
            code: The code of the category.

        Returns:
            The id derived from the set code and the code.
        """
        return uuid5(SeqCategory.ID_NAMESPACE, f"{seq_category_set_code}.{code}")
