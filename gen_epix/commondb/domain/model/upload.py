"""Define upload payloads, validation, and structured result models.

These base models represent nested parent-child upload batches, enforce identifier and
relationship consistency, and accumulate data issues and ETL outcomes for upload
services and their API responses.
"""

import datetime
import graphlib
import logging
import uuid
from collections.abc import Iterable, Sequence
from typing import Annotated, Any, Callable, ClassVar, Self
from uuid import UUID

from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field, field_serializer, field_validator, model_validator

from gen_epix.commondb.domain import enum
from gen_epix.commondb.domain.enum import DataIssueTypeSet
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.organization import (
    BaseIdentifier,
    IdentifierForUpload,
)
from gen_epix.etl.enum import EtlStatus, EtlStatusSet
from gen_epix.etl.model import (
    LoadResult,
    LogItem,
)
from gen_epix.fastapp import Model
from gen_epix.fastapp.domain import Entity
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.fastapp.enum import LogLevelSet

# Backward-compatible alias: UploadLogItem is now ResultLogItem.
UploadLogItem = LogItem

logger = logging.getLogger(__name__)


class IdentifiersMixin:
    """Encapsulates a mixin that adds identifiers fields and validation.

    Assumes that the inheriting model also has an 'identifiers' field.
    """

    # Must be set in child class
    IDENTIFIER_CLASS: ClassVar[type[BaseIdentifier]] = None  # type: ignore[assignment]

    # Annotation-only: an assigned Field lingers as class attr -> pydantic shadow warning
    identifiers: Annotated[
        list[IdentifierForUpload] | None,
        Field(
            default=None,
            description="Optional identifiers with unique issuer IDs and codes; a code must map to one issuer ID.",
        ),
    ]

    @field_validator("identifiers", mode="after")
    @classmethod
    def _validate_identifiers(
        cls, identifiers: list[IdentifierForUpload] | None
    ) -> list[IdentifierForUpload] | None:
        """Validate identifier issuer uniqueness and consistency."""
        if identifiers is None:
            return identifiers
        if len(identifiers) == 1:
            # Nothing to check
            return identifiers
        identifier_issuer_code_id_map: dict[str, UUID] = {}
        seen_ids: set[UUID] = set()
        seen_codes: set[str] = set()
        for identifier in identifiers:
            cls._validate_identifier(
                identifier,
                identifier_issuer_code_id_map,
                seen_ids,
                seen_codes,
            )
        return identifiers

    @staticmethod
    def _validate_identifier(
        identifier: IdentifierForUpload,
        identifier_issuer_code_id_map: dict[str, UUID],
        seen_ids: set[UUID],
        seen_codes: set[str],
    ) -> None:
        identifier_issuer_id = identifier.identifier_issuer_id
        identifier_issuer_code = identifier.identifier_issuer_code
        if identifier_issuer_id is not None:
            if identifier_issuer_id in seen_ids:
                raise ValueError(
                    f"Duplicate identifier issuer ID found: {identifier_issuer_id}"
                )
            seen_ids.add(identifier_issuer_id)
            if identifier_issuer_code is not None:
                existing_issuer_id = identifier_issuer_code_id_map.get(
                    identifier_issuer_code
                )
                if (
                    existing_issuer_id is not None
                    and existing_issuer_id != identifier_issuer_id
                ):
                    raise ValueError(
                        f"Inconsistent identifier issuer ID for code {identifier_issuer_code}: expected {existing_issuer_id}, got {identifier_issuer_id}."
                    )
                identifier_issuer_code_id_map[identifier_issuer_code] = (
                    identifier_issuer_id
                )
        if identifier_issuer_code is not None:
            if identifier_issuer_code in seen_codes:
                raise ValueError(
                    f"Duplicate identifier issuer code found: {identifier_issuer_code}"
                )
            seen_codes.add(identifier_issuer_code)


class DataIssue(PydanticBaseModel):
    """Represents a validation or transformation issue for one uploaded value."""

    original_value: str | None = Field(description="The original value")
    updated_value: str | None = Field(
        description="The new value after potential resolution of the issue. If not resolved, this will be None.",
    )
    data_issue_type: enum.DataIssueType = Field(
        description="The type of validation issue"
    )
    code: str = Field(description="The code of the data issue")
    message: str | None = Field(description="The details of the data issue")


class UploadResult(LoadResult, Model):
    """Represents the result of an upload operation for one object.

    It includes upload status and logs.

    Model validation:
    - If the status is successful (NOT_FAILED), there must be no error log items.
    - If the status is failed, there must be at least one error log item.
    """

    RESULT_ID: ClassVar[str] = "c4f1a9e2"
    ENTITY: ClassVar = Entity(persistable=False)

    id: UUID | None = Field(
        default=None,
        description="The unique identifier for the specific object instance that this result pertains to, if applicable. E.g. the object that was created or updated as part of the upload.",
    )
    status: EtlStatus = Field(
        default=EtlStatus.PENDING,
        description="Upload status; successful states require no error logs and failed states require an error log.",
    )
    is_new: bool = Field(
        default=False,
        description="Indicates whether the object did not exist before start of the upload. False in case upload failed before this could be determined.",
    )

    @model_validator(mode="after")
    def _validate_upload_result(self) -> Self:
        """Validate consistency between upload status and error logs."""
        has_errors = any(
            x.severity in LogLevelSet.ERROR_OR_WORSE.value for x in self.logs
        )
        if self.status in EtlStatusSet.NOT_FAILED.value:
            if has_errors:
                raise ValueError("Successful results cannot have error information")
        elif not has_errors:
            raise ValueError("Failed results must include error information")
        return self

    def get_identifier_upload_results(self) -> list["UploadResult"] | None:
        """Get the upload results for the identifiers associated with the model, if any."""
        return None


class UploadResultWithIdentifiers(UploadResult):
    """Represents an upload result with nested identifier results.

    It mirrors a for-upload class that has identifiers.
    """

    RESULT_ID: ClassVar[str] = "06e14d51"
    ENTITY: ClassVar = UploadResult.model_entity().clone()
    NAME: ClassVar = "UploadResultWithIdentifiers"

    identifiers: list[UploadResult] | None = Field(
        default=None,
        description="The upload results for the identifiers associated with the model, if any.",
    )

    def get_identifier_upload_results(self) -> list["UploadResult"] | None:
        """Return the nested upload results for this object's identifiers."""
        return self.identifiers

    def propagate_identifier_failures(self) -> None:
        """Mark this result as failed when an identifier result has failed.

        This ensures a client checking only this result's own status does
        not miss a failure that was only recorded on a nested identifier.
        """
        if self.status == EtlStatus.FAILED:
            return
        if self.has_log_code("d8f21b6a"):
            return
        n_failed = sum(
            1 for x in (self.identifiers or []) if x.status == EtlStatus.FAILED
        )
        if n_failed == 0:
            return
        self.add_error(
            "d8f21b6a",
            f"{n_failed} identifier(s) failed verification; see nested results "
            "for details.",
        )


class ParentForUpload(Model, IdentifiersMixin):
    """Represents a parent model and its linked child models for upload.

    The term "parent" refers to a model that can have linked child models. Other identifiers
    can also be added here, in the "identifiers" field.

    This class must be subclassed for specific parent models, adding the following
    fields:
    - A parent Parent|None field where the parent model that needs to be uploaded, if
      any, will be put
    - For each child model type that can be associated with the parent, a "children"
      list|None field that will contain the actual child models to be uploaded along with
      the parent model.
    Metadata on the parent and child models, allowing introspection, must be provided
    through the class variables.

    Model validation:
    - NULL_ID in the id field is converted to None.
    - If both the ParentForUpload id and the contained Parent model id are provided,
      they must match.
    - For each child model type, if the ParentForUpload id is provided, the parent ID
      field in each child model must either be None/NULL_ID or match the ParentForUpload
      id.
    """

    ENTITY: ClassVar = Entity(persistable=False, id_field_name="id")

    # Must be set in child class
    # The type of identifier for identifiers (inherited from mixin)
    IDENTIFIER_CLASS: ClassVar = None  # type: ignore[assignment]

    # Must be set in child class
    # The actual Parent model child class
    PARENT_CLASS: ClassVar[type[Model]] = None  # type: ignore[assignment]

    # Must be set in child class
    # The name of the field in the child class that contains the actual Parent model
    PARENT_FIELD_NAME: ClassVar[str] = None  # type: ignore[assignment]

    # Must be set in child class
    # Mapping from child model classes to the names of the fields in the ParentForUpload model that contain lists of those child models
    CHILDREN_FIELD_NAME_MAP: ClassVar[dict[type[Model], str]] = {}

    # Must be set in child class
    # Mapping from child model classes to their corresponding ForUpload classes
    CHILD_FOR_UPLOAD_CLASS_MAP: ClassVar[dict[type[Model], type[Model]]] = {}

    # Must be set in child class
    # Mapping from child model classes to the names of the fields in the child models that refer back to the parent ID
    CHILD_PARENT_ID_FIELD_NAME_MAP: ClassVar[dict[type[Model], str]] = {}

    # Must be set in child class
    # Mapping from child model classes to any intra-parent links (from_field_name, to_child_model_class)
    CHILD_INTRA_PARENT_LINKS_MAP: ClassVar[
        dict[type[Model], list[tuple[str, type[Model]]]]
    ] = {}

    # Child model classes in foreign-key dependency order: a child is always
    # listed after every sibling child it links to. None => auto-derived (see
    # get_child_order); set explicitly in a subclass only to override.
    CHILD_ORDER: ClassVar[list[type[Model]] | None] = None

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        """Eagerly derive CHILD_ORDER when the subclass is defined, if possible."""
        super().__pydantic_init_subclass__(**kwargs)
        if cls.__dict__.get("CHILD_ORDER") is not None:
            return  # explicit override in the subclass body: leave it untouched
        try:
            cls.CHILD_ORDER = cls._compute_child_order()
        except Exception:  # pylint: disable=broad-exception-caught
            # Expected case: a child model is not importable yet (circular import
            # while the class body runs); get_child_order() derives it lazily on
            # first use, and re-raises there if it is a genuine bug. Log at debug
            # so a real failure still leaves a trace.
            logger.debug(
                "%s: CHILD_ORDER derivation deferred", cls.__name__, exc_info=True
            )

    @classmethod
    def get_child_order(cls) -> list[type[Model]]:
        """Return the child model classes in foreign-key dependency order.

        A child is always ordered after every sibling child it links to, so that
        processing children in this order never touches a foreign key pointing at
        a not-yet-created row. Derived from the children's ``Entity.links`` and
        ``CHILD_INTRA_PARENT_LINKS_MAP``, cached on ``CHILD_ORDER``.

        Raises:
            ValueError: If ``CHILD_ORDER`` is not a permutation of the child models.
        """
        if not cls.CHILDREN_FIELD_NAME_MAP:
            return []
        child_order = cls.__dict__.get("CHILD_ORDER")
        if child_order is None:
            child_order = cls._compute_child_order()
            cls.CHILD_ORDER = child_order
        child_order = list(child_order)
        unique = set(child_order)
        if len(unique) != len(child_order) or unique != set(
            cls.CHILDREN_FIELD_NAME_MAP
        ):
            raise ValueError(
                f"{cls.__name__}.CHILD_ORDER must be a permutation of the "
                f"CHILDREN_FIELD_NAME_MAP keys (no duplicates, nothing missing or "
                f"extra); got [{', '.join(x.__name__ for x in child_order)}]"
            )
        return child_order

    @classmethod
    def _child_fk_dependencies(cls) -> dict[type[Model], set[type[Model]]]:
        """Map each child model class to the sibling child classes it links to.

        Edges come from each child's ``Entity.links`` (a foreign key to a sibling
        child) and from ``CHILD_INTRA_PARENT_LINKS_MAP``. ``multi_links`` are
        ignored: they are the reverse side of a link already owned by the other
        entity. A link target given as either the domain model class or its
        ForUpload wrapper is resolved to the matching ``CHILDREN_FIELD_NAME_MAP``
        key.
        """
        children = list(cls.CHILDREN_FIELD_NAME_MAP)
        normalize: dict[type, type[Model]] = {child: child for child in children}
        for domain_class, wrapper_class in cls.CHILD_FOR_UPLOAD_CLASS_MAP.items():
            normalize.setdefault(domain_class, domain_class)
            normalize.setdefault(wrapper_class, domain_class)

        dependencies: dict[type[Model], set[type[Model]]] = {}
        for child in children:
            entity: Entity | None = getattr(child, "ENTITY", None)
            linked_classes = (
                [link.link_model_class for link in entity.links.values()]
                if entity is not None
                else []
            )
            linked_classes += [
                to_class
                for _, to_class in cls.CHILD_INTRA_PARENT_LINKS_MAP.get(child, [])
            ]
            targets = {normalize.get(linked) for linked in linked_classes}
            dependencies[child] = {
                target
                for target in targets
                if target is not None and target is not child
            }
        return dependencies

    @classmethod
    def _compute_child_order(cls) -> list[type[Model]]:
        """Topologically sort the child model classes by their foreign-key links.

        Children are added to the sorter in ``CHILDREN_FIELD_NAME_MAP``
        declaration order, so ``graphlib`` keeps that order within each dependency
        layer (edges: see ``_child_fk_dependencies``). A cycle logs a warning and
        returns the declaration order unchanged.
        """
        children: list[type[Model]] = list(cls.CHILDREN_FIELD_NAME_MAP)
        if len(children) <= 1:
            return children
        dependencies = cls._child_fk_dependencies()
        sorter: graphlib.TopologicalSorter[type[Model]] = graphlib.TopologicalSorter()
        for child in children:
            sorter.add(child)
        for child in children:
            for dependency in dependencies[child]:
                sorter.add(child, dependency)
        try:
            return list(sorter.static_order())
        except graphlib.CycleError as exception:
            cycle = ", ".join(sorted({node.__name__ for node in exception.args[1]}))
            logger.warning(
                "%s: cyclic foreign keys between child models (%s); falling back "
                "to declaration order for child upload.",
                cls.__name__,
                cycle,
            )
            return children

    id: UUID | None = Field(
        default=None,
        description="Parent identifier; NULL_ID becomes None and must match the contained parent and child parent IDs when provided.",
    )

    @field_validator("id", mode="before")
    @classmethod
    def _validate_id_field(cls, id: UUID | None) -> UUID | None:
        """Validate the id field, converting NULL_ID to None."""
        if id == NULL_ID:
            return None
        return id

    @model_validator(mode="after")
    def validate_parent_id(self) -> Self:
        """Synchronize this upload ID with the contained parent model ID."""
        parent: Model | None = getattr(self, self.PARENT_FIELD_NAME)
        if parent is None:
            return self
        id_field_name = self.PARENT_CLASS.ENTITY.get_id_field_name()
        parent_id = getattr(parent, id_field_name)
        if parent_id == NULL_ID:
            setattr(parent, id_field_name, None)
            parent_id = None
        has_for_upload_id = self.id is not None
        has_id = parent_id is not None
        if has_for_upload_id:
            if has_id:
                if parent_id != self.id:
                    raise ValueError(
                        f"ParentForUpload.id={self.id} does not match Parent.{id_field_name}={parent_id} of the contained Parent model."
                    )
            else:
                # Set the parent id to match the ForUpload id
                setattr(parent, id_field_name, self.id)
        elif has_id:
            # Set the ForUpload id to match the parent id
            self.id = parent_id
        return self

    @model_validator(mode="after")
    def validate_child_parent_id(self) -> Self:
        """Validate child-parent references and uniqueness within this parent."""
        has_id = self.id is not None and self.id != NULL_ID
        for (
            child_model_class,
            children_field_name,
        ) in self.CHILDREN_FIELD_NAME_MAP.items():
            children: list[Model] | None = getattr(self, children_field_name, None)
            if children is None:
                continue
            self._validate_children_for_parent(
                child_model_class,
                children_field_name,
                children,
                has_id,
            )
        return self

    def _validate_children_for_parent(
        self,
        child_model_class: type[Model],
        children_field_name: str,
        children: list[Model],
        has_parent_id: bool,
    ) -> None:
        child_id_field_name = self.CHILD_FOR_UPLOAD_CLASS_MAP[
            child_model_class
        ].ENTITY.get_id_field_name()
        parent_id_field_name = self.CHILD_PARENT_ID_FIELD_NAME_MAP[child_model_class]
        seen_child_ids: set[UUID] = set()
        seen_child_identifiers: set[IdentifierForUpload] = set()
        child_for_upload_class = self.CHILD_FOR_UPLOAD_CLASS_MAP[child_model_class]
        has_identifiers = issubclass(child_for_upload_class, IdentifiersMixin)
        for child_index, child in enumerate(children):
            # Check for duplicate child IDs
            self._validate_child_id(
                child,
                child_id_field_name,
                children_field_name,
                seen_child_ids,
            )
            # Check child parent ID consistency
            self._validate_child_parent_link(
                child,
                parent_id_field_name,
                children_field_name,
                child_index,
                has_parent_id,
            )
            if has_identifiers:
                # Check for duplicate child identifiers
                self._validate_child_identifiers(
                    child,
                    children_field_name,
                    seen_child_identifiers,
                    child_index,
                )

    @staticmethod
    def _validate_child_id(
        child: Model,
        child_id_field_name: str,
        children_field_name: str,
        seen_child_ids: set[UUID],
    ) -> None:
        child_id = getattr(child, child_id_field_name)
        if not child_id or child_id == NULL_ID:
            return
        if child_id in seen_child_ids:
            raise ValueError(
                f"Duplicate ID {child_id_field_name}={child_id} found in {children_field_name}."
            )
        seen_child_ids.add(child_id)

    def _validate_child_parent_link(
        self,
        child: Model,
        parent_id_field_name: str,
        children_field_name: str,
        child_index: int,
        has_parent_id: bool,
    ) -> None:
        if not has_parent_id:
            return
        child_parent_id = getattr(child, parent_id_field_name)
        if child_parent_id is None or child_parent_id == NULL_ID:
            return
        if child_parent_id != self.id:
            raise ValueError(
                f"{children_field_name}[{child_index}].{parent_id_field_name}={child_parent_id} does not match parent.id={self.id}."
            )

    @staticmethod
    def _validate_child_identifiers(
        child: Model,
        children_field_name: str,
        seen_child_identifiers: set[IdentifierForUpload],
        child_index: int,
    ) -> None:
        assert isinstance(child, IdentifiersMixin)
        if not child.identifiers:
            return
        if len(child.identifiers) != len(set(child.identifiers)):
            raise ValueError(
                f"Duplicate identifiers found in {children_field_name}[{child_index}]."
            )
        for identifier in child.identifiers:
            if identifier in seen_child_identifiers:
                raise ValueError(
                    f"Duplicate identifier {identifier} found in {children_field_name}."
                )
            seen_child_identifiers.add(identifier)

    def get_parent(self) -> Model | None:
        """Get the actual model contained in this for-upload model, if set."""
        parent: Model | None = getattr(self, self.PARENT_FIELD_NAME)
        return parent

    def get_identifiers(self) -> list[IdentifierForUpload] | None:
        """Get the list of identifiers for upload, or an empty list if none are set."""
        return self.identifiers

    def replace_child_id(self, child_for_upload: Model, new_id: UUID) -> None:
        """Replace a child model ID and update its linked child references.

        This replaces an old ID with a new ID for a child model. Any children that
        linked to this child will have their references updated as well. This can be
        used to replace temporary IDs by actual existing IDs after verification.
        """
        # Replace the child ID
        child_model_class = type(child_for_upload)
        # CHILD_INTRA_PARENT_LINKS_MAP uses domain model classes as link targets,
        # while callers pass upload-model instances. Match both representations.
        target_child_classes = {child_model_class}
        for (
            domain_child_class,
            upload_child_class,
        ) in self.CHILD_FOR_UPLOAD_CLASS_MAP.items():
            if upload_child_class == child_model_class:
                target_child_classes.add(domain_child_class)
        old_id = getattr(child_for_upload, child_model_class.ENTITY.get_id_field_name())
        setattr(child_for_upload, child_model_class.ENTITY.get_id_field_name(), new_id)
        # Replace any references to the child ID in intra-parent links
        self._replace_child_references(target_child_classes, old_id, new_id)

    def _replace_child_references(
        self, target_child_classes: set[type[Model]], old_id: UUID, new_id: UUID
    ) -> None:
        for (
            from_child_model_class,
            intra_parent_links,
        ) in self.CHILD_INTRA_PARENT_LINKS_MAP.items():
            children_for_upload: list[Model] | None = None
            for from_field_name, to_child_model_class in intra_parent_links:
                if to_child_model_class not in target_child_classes:
                    continue
                if children_for_upload is None:
                    children_field_name = self.CHILDREN_FIELD_NAME_MAP[
                        from_child_model_class
                    ]
                    children_for_upload = getattr(self, children_field_name, None) or []
                assert children_for_upload is not None
                for from_child_for_upload in children_for_upload:
                    from_field_value = getattr(from_child_for_upload, from_field_name)
                    if from_field_value == old_id:
                        setattr(from_child_for_upload, from_field_name, new_id)


class ParentUploadResult(UploadResultWithIdentifiers):
    """Represents upload results for a parent payload and its children.

    Subclasses correspond to their ParentForUpload payload type.
    """

    RESULT_ID: ClassVar[str] = "f354e913"
    ENTITY: ClassVar = UploadResultWithIdentifiers.model_entity().clone()
    NAME: ClassVar = "ParentUploadResult"

    # Must be set in child class
    # The ParentForUpload child class corresponding to this result class
    PARENT_FOR_UPLOAD_CLASS: ClassVar[type[ParentForUpload]] = None  # type: ignore[assignment]

    data_issues: list[DataIssue] = Field(
        default_factory=list,
        description="The data issues found for the original content and potential corresponding updates made to it.",
    )

    def get_status_count(self, include_self: bool = True) -> dict[EtlStatus, int]:
        """Count status occurrences across this result and its nested results.

        Args:
            include_self: Whether to include this parent result's status.

        Returns:
            A count for every ETL status.
        """
        status_count_map: dict[EtlStatus, int] = {x: 0 for x in EtlStatus}
        if include_self:
            status_count_map[self.status] += 1
        for field_name in self.get_child_results_field_names():
            child_results: list[UploadResult] = getattr(self, field_name, None) or []
            for child_result in child_results:
                status_count_map[child_result.status] += 1
                # Any child identifiers
                for identifier_result in (
                    child_result.get_identifier_upload_results() or []
                ):
                    status_count_map[identifier_result.status] += 1
        # Parent identifiers
        for identifier_result in self.identifiers or []:
            status_count_map[identifier_result.status] += 1
        return status_count_map

    def propagate_child_failures(self) -> None:
        """Mark this result as failed when nested results have failed.

        It includes nested children so that a client
        checking only a given result's own status does not miss a failure
        that was only recorded on a result nested underneath it.
        """
        for field_name in self.get_child_results_field_names():
            for child_result in getattr(self, field_name, None) or []:
                if isinstance(child_result, UploadResultWithIdentifiers):
                    child_result.propagate_identifier_failures()
        if self.status == EtlStatus.FAILED:
            return
        if self.has_log_code("6a1f3d0c"):
            return
        n_failed = self.get_status_count(include_self=False)[EtlStatus.FAILED]
        if n_failed == 0:
            return
        self.add_error(
            "6a1f3d0c",
            f"{n_failed} nested item(s) failed verification or upload; "
            "see nested results for details.",
        )

    def update_status_with_data_issues(self) -> None:
        """Update this result's status and logs from its data issues.

        Corresponding log items are added.
        """
        # Errors
        error_codes = self._get_data_issue_codes(DataIssueTypeSet.ERROR.value)
        if error_codes:
            error_codes_str = ", ".join(sorted(error_codes))
            self.add_error(
                "d3f5c1a2",
                f"Data has errors: {error_codes_str}",
            )
        # Warnings
        warning_codes = self._get_data_issue_codes(DataIssueTypeSet.WARNING.value)
        if warning_codes:
            warning_codes_str = ", ".join(sorted(warning_codes))
            self.add_warning(
                "b4e6d2c3",
                f"Data has warnings: {warning_codes_str}",
            )
        # Info
        info_codes = self._get_data_issue_codes(DataIssueTypeSet.INFO.value)
        if info_codes:
            info_codes_str = ", ".join(sorted(info_codes))
            self.add_info(
                "c5d7e8f9",
                f"Data has info: {info_codes_str}",
            )

    def _get_data_issue_codes(
        self, data_issue_types: frozenset[enum.DataIssueType]
    ) -> set[str]:
        return {
            issue.code
            for issue in self.data_issues
            if issue.data_issue_type in data_issue_types
        }

    def convert_status(self, from_status: EtlStatus, to_status: EtlStatus) -> None:
        """Replace one status with another across this result and nested results.

        Child, parent, and identifier outcomes are updated in place.
        """
        if self.status == from_status:
            self.status = to_status
        for field_name in self.get_child_results_field_names():
            for child_result in getattr(self, field_name) or []:
                if child_result.status == from_status:
                    child_result.status = to_status
                for identifier_result in (
                    child_result.get_identifier_upload_results() or []
                ):
                    if identifier_result.status == from_status:
                        identifier_result.status = to_status
        for identifier_result in self.identifiers or []:
            if identifier_result.status == from_status:
                identifier_result.status = to_status

    def mark_rolled_back(self, include_children: bool = True) -> None:
        """Mark the results of objects that were written and then rolled back.

        Every CREATED, UPDATED or DELETED result in this result's tree gets an
        error, which makes it FAILED, so that no result claims a change that was
        not stored.

        Args:
            include_children: Whether to mark the child results and their
                identifiers too. False when the children were stored in another
                transaction that the rollback did not undo.
        """
        results: list[UploadResult] = [self, *(self.identifiers or [])]
        if include_children:
            for field_name in self.get_child_results_field_names():
                for child_result in getattr(self, field_name) or []:
                    results.append(child_result)
                    results.extend(child_result.get_identifier_upload_results() or [])
        for result in results:
            if result.status in (
                EtlStatus.CREATED,
                EtlStatus.UPDATED,
                EtlStatus.DELETED,
            ):
                result.add_error(
                    "70eb9e8b",
                    f"Rolled back after another item in the batch failed; "
                    f"was {result.status.value}",
                )

    def get_error_data_issues(self) -> list[DataIssue]:
        """Get all data issues that are errors."""
        return [
            issue
            for issue in self.data_issues
            if issue.data_issue_type in DataIssueTypeSet.ERROR.value
        ]

    @classmethod
    def get_child_results_field_names(cls) -> list[str]:
        """Return fields on this result that contain child result lists.

        The fields correspond to the associated ParentForUpload child mappings.
        """
        return list(cls.PARENT_FOR_UPLOAD_CLASS.CHILDREN_FIELD_NAME_MAP.values())


class BaseBatchForUpload(Model):
    """Represents a batch ParentForUpload objects to be uploaded.

    This is a base class intended to be subclassed per application.

    A batch is intended as a single unit of work for an upload operation and as such to be
    processed atomically.

    Model validation:
    Parent and child IDs and external identifiers must be unique within the
    batch. Intra-parent child links may not point to children of another parent.
    """

    ENTITY: ClassVar = Entity(persistable=False, id_field_name="id")

    # Must be set in child class
    # The ParentForUpload model class contained in this batch
    PARENT_FOR_UPLOAD_CLASS: ClassVar[type[ParentForUpload]] = None  # type: ignore[assignment]

    # Must be set in child class
    # The name of the field in the child class that contains the list of
    # ParentForUpload models to be uploaded
    PARENTS_FOR_UPLOAD_FIELD_NAME: ClassVar[str] = None  # type: ignore[assignment]

    id: UUID = Field(
        default_factory=uuid.uuid4,
        description="Unique upload batch identifier, serialized as a string UUID.",
    )
    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc),
        description="The UTC timestamp when the upload batch was created.",
    )

    @field_serializer("*_id", "id", mode="wrap", check_fields=False)
    def _serialize_id_fields(
        self, value: UUID | None, serializer: Callable[[Any], str]
    ) -> str:
        """Serialize batch identifier fields as string UUIDs."""
        if isinstance(value, UUID):
            return str(value)
        return serializer(value)

    @model_validator(mode="after")
    def _validate_parent_ids(self) -> Self:
        """Validate unique parent IDs and external identifiers."""
        parents_for_upload = self.get_parents_for_upload()
        self._validate_unique_parent_ids(parents_for_upload)
        self._validate_unique_parent_identifiers(parents_for_upload)
        return self

    @staticmethod
    def _validate_unique_parent_ids(
        parents_for_upload: list[ParentForUpload],
    ) -> None:
        """Reject duplicate non-null parent IDs in one upload batch."""
        parent_ids = [
            x.id for x in parents_for_upload if x.id is not None and x.id != NULL_ID
        ]
        if len(parent_ids) != len(set(parent_ids)):
            duplicate_ids = sorted(
                set(x for x in parent_ids if parent_ids.count(x) > 1)
            )
            duplicate_ids_str = ", ".join(str(x) for x in duplicate_ids)
            raise ValueError(
                f"Duplicate parent IDs found in batch: {duplicate_ids_str}"
            )

    @staticmethod
    def _validate_unique_parent_identifiers(
        parents_for_upload: list[ParentForUpload],
    ) -> None:
        """Reject parent identifiers repeated across upload items."""
        # Verify duplicate parent identifiers
        seen_parent_identifiers: set[IdentifierForUpload] = set()
        for parent_for_upload in parents_for_upload:
            if not parent_for_upload.identifiers:
                continue
            parent_identifiers = set(parent_for_upload.identifiers or [])
            if parent_identifiers.isdisjoint(seen_parent_identifiers):
                seen_parent_identifiers.update(parent_identifiers)
            else:
                raise ValueError("Duplicate parent identifiers found in batch.")

    @model_validator(mode="after")
    def _validate_child_ids(self) -> Self:
        """Validate unique child IDs and external identifiers."""
        # Verify duplicate child IDs and identifiers across all types of children
        seen_child_ids: set[UUID] = set()
        for (
            child_model_class,
            children_field_name,
        ) in self.PARENT_FOR_UPLOAD_CLASS.CHILDREN_FIELD_NAME_MAP.items():
            self._validate_child_ids_for_type(
                child_model_class,
                children_field_name,
                seen_child_ids,
            )
        return self

    def _validate_child_ids_for_type(
        self,
        child_model_class: type[Model],
        children_field_name: str,
        seen_child_ids: set[UUID],
    ) -> None:
        child_id_field_name = child_model_class.ENTITY.get_id_field_name()
        # Get all children
        children_for_upload: list[Model] = [
            child
            for parent in self.get_parents_for_upload()
            for child in (getattr(parent, children_field_name) or [])
        ]
        self._validate_unique_child_ids(
            children_for_upload,
            child_id_field_name,
            children_field_name,
            seen_child_ids,
        )
        child_for_upload_class = (
            self.PARENT_FOR_UPLOAD_CLASS.CHILD_FOR_UPLOAD_CLASS_MAP[child_model_class]
        )
        if issubclass(child_for_upload_class, IdentifiersMixin):
            self._validate_unique_child_identifiers(
                children_for_upload, children_field_name
            )

    @staticmethod
    def _validate_unique_child_ids(
        children_for_upload: list[Model],
        child_id_field_name: str,
        children_field_name: str,
        seen_child_ids: set[UUID],
    ) -> None:
        """Reject duplicate non-null child IDs across all child model types."""
        for child_for_upload in children_for_upload:
            child_id = getattr(child_for_upload, child_id_field_name)
            if child_id is None or child_id == NULL_ID:
                continue
            if child_id in seen_child_ids:
                raise ValueError(
                    f"Duplicate child ID {child_id} found in batch in field {children_field_name}."
                )
            seen_child_ids.add(child_id)

    @staticmethod
    def _validate_unique_child_identifiers(
        children_for_upload: list[Model], children_field_name: str
    ) -> None:
        """Reject duplicate external identifiers among children of one type."""
        seen_child_identifiers: set[IdentifierForUpload] = set()
        for child_for_upload in children_for_upload:
            assert isinstance(child_for_upload, IdentifiersMixin)
            if not child_for_upload.identifiers:
                continue
            child_identifiers = set(child_for_upload.identifiers or [])
            if child_identifiers.isdisjoint(seen_child_identifiers):
                seen_child_identifiers.update(child_identifiers)
                continue
            duplicate_identifiers = child_identifiers.intersection(
                seen_child_identifiers
            )
            duplicate_identifiers_str = ", ".join(
                str(identifier) for identifier in duplicate_identifiers
            )
            raise ValueError(
                f"Duplicate child identifiers found in batch in field {children_field_name}: {duplicate_identifiers_str}"
            )

    @model_validator(mode="after")
    def _validate_intra_parent_links(self) -> Self:
        """Validate that all links between children are within the same parent."""
        # Get all child model classes that have intra-parent links to them
        to_child_model_classes: set[type[Model]] = set()
        for (
            intra_parent_links
        ) in self.PARENT_FOR_UPLOAD_CLASS.CHILD_INTRA_PARENT_LINKS_MAP.values():
            to_child_model_classes.update(x[1] for x in intra_parent_links)
        parents_for_upload = self.get_parents_for_upload()
        parent_map = self._get_child_parent_index_map(
            to_child_model_classes, parents_for_upload
        )
        # Verify that all intra-parent links are indeed within the same parent
        for (
            child_model_class,
            intra_parent_links,
        ) in self.PARENT_FOR_UPLOAD_CLASS.CHILD_INTRA_PARENT_LINKS_MAP.items():
            self._validate_child_intra_parent_links(
                child_model_class,
                intra_parent_links,
                parents_for_upload,
                parent_map,
            )
        return self

    def _get_child_parent_index_map(
        self,
        child_model_classes: set[type[Model]],
        parents_for_upload: list[ParentForUpload],
    ) -> dict[type[Model], dict[UUID, int]]:
        # Get a dict[to_child_model_class, dict[child_id, parent_index]]] for all to child model classes, where parent_index is the index of the parent in the parents_for_upload list that the child belongs to.
        parent_map: dict[type[Model], dict[UUID, int]] = {}
        for child_model_class in child_model_classes:
            parent_map[child_model_class] = {}
            child_id_field_name = (
                self.PARENT_FOR_UPLOAD_CLASS.CHILD_FOR_UPLOAD_CLASS_MAP[
                    child_model_class
                ].ENTITY.get_id_field_name()
            )
            children_field_name = self.PARENT_FOR_UPLOAD_CLASS.CHILDREN_FIELD_NAME_MAP[
                child_model_class
            ]
            for parent_index, parent_for_upload in enumerate(parents_for_upload):
                children_for_upload = (
                    getattr(parent_for_upload, children_field_name) or []
                )
                for child_for_upload in children_for_upload:
                    child_id: UUID | None = getattr(
                        child_for_upload, child_id_field_name
                    )
                    if child_id is None or child_id == NULL_ID:
                        continue
                    parent_map[child_model_class][child_id] = parent_index
        return parent_map

    def _validate_child_intra_parent_links(
        self,
        child_model_class: type[Model],
        intra_parent_links: list[tuple[str, type[Model]]],
        parents_for_upload: list[ParentForUpload],
        parent_map: dict[type[Model], dict[UUID, int]],
    ) -> None:
        children_field_name = self.PARENT_FOR_UPLOAD_CLASS.CHILDREN_FIELD_NAME_MAP[
            child_model_class
        ]
        for parent_index, parent_for_upload in enumerate(parents_for_upload):
            children_for_upload = getattr(parent_for_upload, children_field_name) or []
            for child_for_upload in children_for_upload:
                for from_field_name, to_child_model_class in intra_parent_links:
                    linked_child_id = getattr(child_for_upload, from_field_name)
                    if linked_child_id is None or linked_child_id == NULL_ID:
                        continue
                    if linked_child_id not in parent_map[to_child_model_class]:
                        # Linked child not found, assumed to be to an already existing child rather than one in the batch -> nothing to do
                        continue
                    linked_child_parent_index = parent_map[to_child_model_class][
                        linked_child_id
                    ]
                    if linked_child_parent_index != parent_index:
                        raise ValueError(
                            f"Inconsistent intra-parent link in batch: {child_model_class.__name__}.{from_field_name}={linked_child_id} in parent index {parent_index} links to a {to_child_model_class.__name__} in parent {linked_child_parent_index}."
                        )

    def get_parents_for_upload(self) -> list[ParentForUpload]:
        """Get the list of objects to be uploaded in this batch."""
        parents_for_upload: list[ParentForUpload] = getattr(
            self, self.PARENTS_FOR_UPLOAD_FIELD_NAME
        )
        return parents_for_upload

    def get_n_parents(self) -> int:
        """Get the number of parent objects in this batch."""
        return len(self.get_parents_for_upload())

    def get_all_children_for_upload(
        self, child_model_class: type[Model]
    ) -> list[Model]:
        """Return all uploaded children of one model class across the batch.

        Args:
            child_model_class: The domain child model class to collect.

        Returns:
            The child upload payloads for the requested model class.
        """
        all_children = []
        children_field_name = self.PARENT_FOR_UPLOAD_CLASS.CHILDREN_FIELD_NAME_MAP[
            child_model_class
        ]
        for parent_for_upload in self.get_parents_for_upload():
            children_for_upload = (
                getattr(parent_for_upload, children_field_name, None) or []
            )
            all_children.extend(children_for_upload)
        return all_children

    @classmethod
    def get_parent_class(cls) -> type[ParentForUpload]:
        """Get the ParentForUpload class corresponding to this batch class."""
        return cls.PARENT_FOR_UPLOAD_CLASS

    def _rebuild_with_parents(
        self,
        parents: list[ParentForUpload],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Construct a new batch of this type from an explicit parent list.

        Copies this batch's real fields (not computed_fields), swaps in the given
        parents, and re-runs the batch's own validators. Subclasses that carry
        derived state alongside the parent list (e.g. a pruned allele pool)
        override this to keep that state consistent with the new parent list.
        """
        kwargs = dict(self.__dict__)
        kwargs[self.PARENTS_FOR_UPLOAD_FIELD_NAME] = parents
        kwargs["id"] = uuid.uuid4() if id is None else id
        kwargs["created_at"] = (
            datetime.datetime.now(datetime.timezone.utc)
            if created_at is None
            else created_at
        )
        result = type(self)(**kwargs)
        # type(self)(**kwargs) passes every field explicitly, so pydantic
        # would otherwise mark all of them "set" even if most were only ever
        # sitting at their default on self. Restore that distinction so a
        # future caller can still rely on model_dump(exclude_unset=True).
        result.__pydantic_fields_set__ = self.model_fields_set | {
            self.PARENTS_FOR_UPLOAD_FIELD_NAME,
            "id",
            "created_at",
        }
        return result

    def subset(
        self,
        predicate: Callable[[ParentForUpload], bool],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Return a new batch keeping only the parents matching predicate.

        Whole-parent granularity: a parent is kept with all its children or not
        at all, since splitting one parent across batches would break the
        batch's child-id and intra-parent-link validators.
        """
        parents = [x for x in self.get_parents_for_upload() if predicate(x)]
        return self._rebuild_with_parents(parents, id=id, created_at=created_at)

    def subset_by_index(
        self,
        indices: Iterable[int],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Return a new batch keeping only the parents at the given indices."""
        parents_for_upload = self.get_parents_for_upload()
        parents = [parents_for_upload[i] for i in indices]
        return self._rebuild_with_parents(parents, id=id, created_at=created_at)

    @classmethod
    def _check_mergeable(cls, batches: Sequence[Self]) -> None:
        """Raise if batches is empty or contains a batch of the wrong type.

        Shared by merge() and subclass overrides that add their own
        pre-merge bookkeeping (e.g. allele union), so both paths reject the
        same inputs without duplicating the checks.
        """
        if not batches:
            raise ValueError(
                "Cannot merge an empty sequence of batches: a merge of nothing "
                "has no defensible identity."
            )
        for batch in batches:
            if type(batch) is not cls:
                raise ValueError(
                    f"Cannot merge a batch of type {type(batch).__name__} as a "
                    f"{cls.__name__}."
                )

    @classmethod
    def merge(
        cls,
        batches: Sequence[Self],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Merge several batches of this type into one, concatenating parents.

        A classmethod rather than an instance method: merging N batches is a
        symmetric operation, and an instance method (a.merge(b)) would bias
        id/created_at toward the receiver. id/created_at default to fresh
        values, since a merge produces a genuinely different unit of work and
        propagating a source id would give two distinct batches the same id.
        The merged batch is fully re-validated (duplicate parent/child ids and
        cross-parent links are exactly the violations a merge can manufacture).
        """
        cls._check_mergeable(batches)
        parents = [
            parent for batch in batches for parent in batch.get_parents_for_upload()
        ]
        return batches[0]._rebuild_with_parents(parents, id=id, created_at=created_at)


class BaseBatchUploadResult(UploadResult):
    """Represents the result for an atomic batch upload.

    Subclasses use field names that match their BaseBatchForUpload payload.

    Model validation: ``result_type`` is populated from the concrete class name
    when it is empty.
    """

    RESULT_ID: ClassVar[str] = "6d64fbc3"
    # Must be overridden in child class
    # The BaseBatchForUpload child class corresponding to this result class
    BATCH_FOR_UPLOAD_CLASS: ClassVar[type[BaseBatchForUpload]] = None  # type: ignore[assignment]

    # Must be overridden in child class
    # The ParentUploadResult child class that will contain the results of the parent uploads
    PARENT_RESULT_CLASS: ClassVar[type[ParentUploadResult]] = None  # type: ignore[assignment]

    ENTITY: ClassVar = Entity(persistable=False)
    NAME: ClassVar = "BaseBatchUploadResult"

    batch_id: UUID = Field(
        default_factory=uuid.uuid4,
        description="The unique identifier for the upload batch that this result belongs to.",
    )
    result_type: str = Field(
        default="",
        description=(
            "The concrete result class name, set automatically on validation. "
            "Used to reconstruct the correct subclass when deserialising a "
            "heterogeneous list of upload results."
        ),
    )

    @model_validator(mode="after")
    def _ensure_result_type(self) -> Self:
        """Populate result_type with the concrete class name when unset."""
        if not self.result_type:
            self.result_type = type(self).__name__
        return self

    def get_parent_results(self) -> list[ParentUploadResult]:
        """Get the list of parent upload results in this batch upload result."""
        parent_results: list[ParentUploadResult] = getattr(
            self, self.BATCH_FOR_UPLOAD_CLASS.PARENTS_FOR_UPLOAD_FIELD_NAME
        )
        return parent_results

    def get_status_count(self, include_self: bool = True) -> dict[EtlStatus, int]:
        """Count statuses across this batch result and its parent results.

        Args:
            include_self: Whether to include this batch result's status.

        Returns:
            A count for every ETL status.
        """
        status_count_map: dict[EtlStatus, int] = {x: 0 for x in EtlStatus}
        if include_self:
            status_count_map[self.status] += 1
        for parent_result in self.get_parent_results():
            parent_status_count = parent_result.get_status_count(include_self=True)
            for status, count in parent_status_count.items():
                status_count_map[status] += count
        return status_count_map

    def resolve_status(self) -> None:
        """Set this batch result's status based on the aggregate of its children.

        Only has effect when status is still PENDING.
        """
        if self.status != EtlStatus.PENDING:
            return
        status_count = self.get_status_count(include_self=False)
        n_results = sum(status_count.values())
        if n_results == 0 or status_count[EtlStatus.SKIPPED] == n_results:
            self.status = EtlStatus.SKIPPED
        elif status_count[EtlStatus.CREATED] == n_results:
            self.status = EtlStatus.CREATED
        elif status_count[EtlStatus.UPDATED] == n_results:
            self.status = EtlStatus.UPDATED
        elif status_count[EtlStatus.FAILED] > 0:
            # At least one nested result failed: this must not resolve to a
            # "not failed" status (e.g. PROCESSED) even if other results in
            # the batch succeeded.
            self.add_error(
                "1f8d4c65",
                f"{status_count[EtlStatus.FAILED]} item(s) in the batch failed "
                "verification or upload; see nested results for details.",
            )
        else:
            self.status = EtlStatus.PROCESSED
