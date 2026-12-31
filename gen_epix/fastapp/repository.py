"""Repository interfaces shared by persistence implementations."""

# Pylint flags the public persistence API names `id` and `filter` as builtin shadows.
# pylint: disable=redefined-builtin

import abc
import logging
import uuid
from collections.abc import Callable, Hashable, Iterable
from itertools import chain
from typing import Any

from gen_epix.fastapp import exc
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.model import Model
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import Filter


class BaseRepository(abc.ABC):
    """Encapsulates defining the persistence contract used by application services."""

    def __init__(
        self,
        id: str | None = None,
        name: str | None = None,
        logger: logging.Logger | None = None,
        **_kwargs: Any,
    ):
        """Initialize repository identity from optional keyword arguments."""
        self._id: str = str(uuid.uuid4()) if id is None else id
        self._name: str = name if name is not None else self._id
        self._logger = logger

    @property
    def id(self) -> str:
        """Return the repository's stable identifier."""
        return self._id

    @property
    def name(self) -> str:
        """Return the repository's display name."""
        return self._name

    @property
    def logger(self) -> logging.Logger | None:
        """Return the repository's logger."""
        return self._logger

    @classmethod
    @abc.abstractmethod
    def create_repository(cls, **kwargs: Any) -> "BaseRepository":
        """Factory method to create a repository instance with the given parameters."""
        raise NotImplementedError()

    @classmethod
    def clear_repository_content(cls, **kwargs: Any) -> None:
        """Remove all contents of the repository."""
        raise NotImplementedError("Method is not implemented for this repository")

    @abc.abstractmethod
    def crud(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        operation: CrudOperation,
        objs: Model | Iterable[Model] | None = None,
        obj_ids: Hashable | Iterable[Hashable] | None = None,
        return_id: bool = False,
        filter: Filter | None = None,
        limit: int = 0,
        offset: int = 0,
        **kwargs: Any,
    ) -> Any:
        """
        Perform CRUD operations on the repository within a unit of work context. The
        user_id corresponds to the user that executes the operation and can e.g. be
        used to determine permissions of the user or to store the executing user as
        metadata.
        The filter can be used to filter the results of the operation, and is only
        applied to read and delete all operations. The filter must have keys that
        correspond to the row class fields and must be convertable into a where clause,
        and can e.g. be created by the split_filter method.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def read_fields(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        field_names: list[str],
        filter: Filter | None = None,
        **kwargs: Any,
    ) -> Iterable[tuple]:
        """
        Reads specific fields of objects of the given model class that match the
        provided filter, if any. The filter must have keys that correspond to the model class
        fields and must be convertable into a where clause, and can e.g. be created by
        the split_filter method.
        An iterable of tuples is returned, where each tuple contains the values of the
        requested fields for one object.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def split_filter(
        self, model_class: type, filter: Filter | None
    ) -> tuple[Filter | None, Filter | None]:
        """
        Splits a filter into two parts: a repository filter that can can be applied by
        this repository directly and presumably efficiently (e.g. as a where clause on
        an SQL database) and a service filter with the remainder that cannot and would
        have to be applied by the service after retrieving results filtered by the
        first part. The input filter must have keys that correspond to the model class
        fields.
        The filters are returned as a tuple[repository_filter, service_filter]. In
        case the filter cannot be split, the first element of the tuple will be None.
        In case the entire filter can be converted into a repository_filter, the second
        element of the tuple will be None.
        """
        raise NotImplementedError()

    def update_association(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        link_field_name1: str,
        link_field_name2: str,
        obj_id1: Hashable | None,
        obj_id2: Hashable | None,
        association_objs: Iterable[Model],
        **kwargs: Any,
    ) -> list[Model] | list[Hashable]:
        """
        Update association objects of the given model class that represent an
        association between two other objects (e.g. a user and a role, or a case and a
        data collection). The association objects are updated to match the provided association_objs, which means that association objects will be created, updated or deleted as needed. The association is determined by the link_field_names and corresponding.
        """
        return_id = kwargs.pop("return_id", False)
        excluded_association_objs: Iterable[Model] = kwargs.pop(
            "excluded_association_objs", []
        )

        def get_id_pair(obj: Model) -> tuple[Hashable, Hashable]:
            return (getattr(obj, link_field_name1), getattr(obj, link_field_name2))

        # Parse input and create some general functions and values
        (
            association_objs,
            id_field_name,
            get_association_id,
            excluded_obj_ids,
            excluded_id_pairs,
        ) = self._parse_update_association_parameters(
            model_class, association_objs, excluded_association_objs, get_id_pair
        )
        # Special case: no association objects, i.e. delete all associations of either obj1 or obj2
        if not association_objs:
            # Go over obj_id1 and obj_id2, only one of both should be provided
            self._delete_without_associations(
                uow,
                user_id,
                model_class,
                link_field_name1,
                link_field_name2,
                obj_id1,
                obj_id2,
                get_association_id,
                excluded_obj_ids,
            )
            return []
        # Get obj_id_pairs and verify uniqueness
        obj_id_pairs, obj_dict = self._get_obj_id_pairs(
            model_class, association_objs, get_id_pair
        )
        # Verify if any excluded ids or id pairs are present
        self._verify_any_excluded_ids_or_pairs(
            model_class,
            association_objs,
            get_association_id,
            excluded_obj_ids,
            excluded_id_pairs,
            obj_id_pairs,
        )

        # Retrieve non-excluded existing objects
        # TODO: replace retrieval of existing objects with a more efficient method
        all_existing_objs: list[Model] = list(
            self.crud(uow, user_id, model_class, CrudOperation.READ_ALL)  # type: ignore
        )
        # Filter to get only associations for the specified relationship (obj_id1 or obj_id2)
        relevant_existing_objs = self._get_relevant_existing_objs(
            model_class,
            link_field_name1,
            link_field_name2,
            obj_id1,
            obj_id2,
            all_existing_objs,
        )
        existing_obj_dict: dict[Hashable, Model] = {
            get_id_pair(x): x
            for x in relevant_existing_objs
            if get_id_pair(x) not in excluded_id_pairs
        }

        # Determine association objects to create, update or delete
        self._handle_association_transactions(
            uow,
            user_id,
            model_class,
            get_id_pair,
            id_field_name,
            get_association_id,
            obj_dict,
            existing_obj_dict,
        )

        return (
            [get_association_id(x) for x in association_objs]
            if return_id
            else association_objs
        )

    def _verify_any_excluded_ids_or_pairs(
        self,
        model_class: type[Model],
        association_objs: Iterable[Model],
        get_association_id: Callable[[Model], Hashable],
        excluded_obj_ids: set[Hashable],
        excluded_id_pairs: set[tuple[Hashable, Hashable]],
        obj_id_pairs: list[tuple[Hashable, Hashable]],
    ) -> None:
        if excluded_obj_ids:
            invalid_association_obj_ids = [
                get_association_id(x)
                for x in association_objs
                if get_association_id(x) in excluded_obj_ids
            ]
            if invalid_association_obj_ids:
                raise exc.InvalidModelIdsError(
                    "fedcd052",
                    f"Model {model_class.__name__}: association objects contains some excluded ids",
                    ids=invalid_association_obj_ids,
                )
        if excluded_id_pairs:
            invalid_id_pairs = [x for x in obj_id_pairs if x in excluded_id_pairs]
            if invalid_id_pairs:
                raise exc.InvalidModelIdsError(
                    "cf19eada",
                    f"Model {model_class.__name__}: association object id pairs contains some excluded pairs",
                )

    def _get_obj_id_pairs(
        self,
        model_class: type[Model],
        association_objs: Iterable[Model],
        get_id_pair: Callable[[Model], tuple[Hashable, Hashable]],
    ) -> tuple[list[tuple[Hashable, Hashable]], dict[tuple[Hashable, Hashable], Model]]:
        obj_id_pairs = [get_id_pair(x) for x in association_objs]
        obj_dict: dict[tuple[Hashable, Hashable], Model] = dict(
            zip(obj_id_pairs, association_objs)
        )
        self._verify_obj_id_pairs_uniqueness(model_class, obj_id_pairs)

        return obj_id_pairs, obj_dict

    def _verify_obj_id_pairs_uniqueness(
        self, model_class: type[Model], obj_id_pairs: list[tuple[Hashable, Hashable]]
    ) -> None:
        if len(obj_id_pairs) != len(frozenset(obj_id_pairs)):
            invalid_ids = list(
                chain.from_iterable(
                    [x for x in obj_id_pairs if obj_id_pairs.count(x) > 1]
                )
            )
            raise exc.DuplicateIdsError(
                "1bbcf7dc",
                f"Model {model_class.__name__}: object id pairs are not unique",
                ids=invalid_ids,
            )

    def _handle_association_transactions(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        get_id_pair: Callable[[Model], tuple[Hashable, Hashable]],
        id_field_name: str,
        get_association_id: Callable[[Model], Hashable],
        obj_dict: dict[tuple[Hashable, Hashable], Model],
        existing_obj_dict: dict[Hashable, Model],
    ) -> None:
        to_create_objs = [y for x, y in obj_dict.items() if x not in existing_obj_dict]
        to_update_objs = [y for x, y in obj_dict.items() if x in existing_obj_dict]
        to_delete_objs = [y for x, y in existing_obj_dict.items() if x not in obj_dict]

        # Verify that objects to create have an id
        if any(get_association_id(x) is None for x in to_create_objs):
            raise exc.InvalidModelIdsError(
                "440b9bd4",
                f"Model {model_class.__name__}: object(s) to create have no id",
                ids=[
                    get_association_id(x)
                    for x in to_create_objs
                    if get_association_id(x) is None
                ],
            )

        # Create association objects
        if to_create_objs:
            self.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.CREATE_SOME,
                objs=to_create_objs,
            )

        # Update association objects
        to_update_obj_ids = [
            get_association_id(existing_obj_dict[get_id_pair(x)])
            for x in to_update_objs
        ]
        if to_update_obj_ids:
            for obj, obj_id in zip(to_update_objs, to_update_obj_ids):
                # Set actual ids of objects to update, so that this is also corrected in the caller
                setattr(obj, id_field_name, obj_id)
            self.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.UPDATE_SOME,
                objs=to_update_objs,
            )

        # Delete association objects
        if to_delete_objs:
            self.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.DELETE_SOME,
                obj_ids=[get_association_id(x) for x in to_delete_objs],
            )

    def _delete_without_associations(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        link_field_name1: str,
        link_field_name2: str,
        obj_id1: Hashable | None,
        obj_id2: Hashable | None,
        get_association_id: Callable[[Model], Hashable],
        excluded_obj_ids: set[Hashable],
    ) -> None:
        for obj_id, link_field_name in zip(
            [obj_id1, obj_id2], [link_field_name1, link_field_name2]
        ):
            if obj_id is None:
                continue
            to_delete_obj_ids = [
                get_association_id(x)  # type: ignore
                for x in self.crud(  # type: ignore
                    uow,
                    user_id,
                    model_class,
                    CrudOperation.READ_ALL,
                )
                if getattr(x, link_field_name) == obj_id
                and get_association_id(x) not in excluded_obj_ids  # type: ignore
            ]
            self.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.DELETE_SOME,
                obj_ids=to_delete_obj_ids,
            )

    def _parse_update_association_parameters(
        self,
        model_class: type[Model],
        association_objs: Iterable[Model],
        excluded_association_objs: Iterable[Model],
        get_id_pair: Callable[[Model], tuple[Hashable, Hashable]],
    ) -> tuple[
        Iterable[Model],
        str,
        Callable[[Model], Hashable],
        set[Hashable],
        set[tuple[Hashable, Hashable]],
    ]:
        association_objs = list(association_objs)
        assert model_class.ENTITY is not None
        id_field_name = model_class.ENTITY.id_field_name
        if not isinstance(id_field_name, str):
            raise exc.RepositoryServiceError(
                "29eeb9e2",
                f"Model {model_class.__name__}: id_field_name other than string not implemented",
            )
        get_association_id: Callable[[Model], Hashable] = lambda x: getattr(
            x, id_field_name
        )
        excluded_obj_ids = {get_association_id(x) for x in excluded_association_objs}
        excluded_id_pairs = {get_id_pair(x) for x in excluded_association_objs}
        return (
            association_objs,
            id_field_name,
            get_association_id,
            excluded_obj_ids,
            excluded_id_pairs,
        )

    def _get_relevant_existing_objs(
        self,
        model_class: type[Model],
        link_field_name1: str,
        link_field_name2: str,
        obj_id1: Hashable | None,
        obj_id2: Hashable | None,
        all_existing_objs: list[Model],
    ) -> list[Model]:
        if obj_id1 is not None:
            relevant_existing_objs = [
                x for x in all_existing_objs if getattr(x, link_field_name1) == obj_id1
            ]
        elif obj_id2 is not None:
            relevant_existing_objs = [
                x for x in all_existing_objs if getattr(x, link_field_name2) == obj_id2
            ]
        else:
            # Neither obj_id1 nor obj_id2 specified
            raise exc.InvalidArgumentsError(
                "3969974a",
                f"Model {model_class.__name__}: update_association requires either "
                f"obj_id1 ({link_field_name1}) or obj_id2 ({link_field_name2}) to be specified. ",
            )

        return relevant_existing_objs

    @abc.abstractmethod
    def verify_valid_ids(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable,
        model_class: type[Model],
        obj_ids: Iterable[Hashable],
        verify_exists: bool = True,
        verify_duplicate: bool = True,
    ) -> None:
        """
        Verify that the given object ids are valid for the given model class, which
        means that they exist in the repository if verify_exists is True and that they
        are not duplicated if verify_duplicate is True.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def uow(self, **kwargs: Any) -> BaseUnitOfWork:
        """Return a unit of work for this repository."""
        raise NotImplementedError()

    @staticmethod
    def raise_on_duplicate_ids(obj_ids: Iterable[Hashable]) -> None:
        """Raise an error when the iterable contains duplicate identifiers."""
        set_ = set()
        duplicate_ids = [x for x in obj_ids if x in set_ or set_.add(x)]  # type: ignore
        if duplicate_ids:
            duplicate_ids_str = ", ".join([f'"{x}"' for x in duplicate_ids])
            raise exc.DuplicateIdsError(
                "10f81460",
                f"Object ids are not unique: {duplicate_ids_str}",
                ids=duplicate_ids,
            )

    @staticmethod
    def verify_crud_args(
        model_class: type[Model],
        objs: Model | Iterable[Model] | None,
        obj_ids: Hashable | Iterable[Hashable] | None,
        operation: CrudOperation,
    ) -> None:
        """Validate that CRUD arguments match the requested operation."""

        def _verify_no_objs() -> None:
            if objs is not None:
                raise exc.InvalidArgumentsError(
                    "7aa2d000", f"Invalid objs: expected None, got {type(objs)}"
                )

        def _verify_no_obj_ids() -> None:
            if obj_ids is not None:
                raise exc.InvalidArgumentsError(
                    "cde8ce1e",
                    f"Invalid obj_ids: expected None, got {type(obj_ids)}",
                )

        def _verify_no_data() -> None:
            _verify_no_objs()
            _verify_no_obj_ids()

        def _verify_one_obj() -> None:
            if not isinstance(objs, model_class):
                raise exc.InvalidArgumentsError(
                    "b8054f11",
                    f"Invalid objs: expected single object, got {type(objs)}",
                )
            _verify_no_obj_ids()

        def _verify_one_id() -> None:
            _verify_no_objs()
            if not isinstance(obj_ids, Hashable):
                raise exc.InvalidArgumentsError(
                    "be5ac373",
                    f"Invalid obj_ids: expected single obj_id, got {type(obj_ids)}",
                )

        def _verify_some_objs() -> None:
            if not isinstance(objs, Iterable) or isinstance(objs, model_class):
                raise exc.InvalidArgumentsError(
                    "95cc83b1",
                    f"Invalid objs: expected iterable of objs, got {type(objs)}",
                )
            _verify_no_obj_ids()

        def _verify_some_ids() -> None:
            _verify_no_objs()
            if not isinstance(obj_ids, Iterable):
                raise exc.InvalidArgumentsError(
                    "31d25ea3",
                    "Invalid obj_ids: expected iterable of obj_ids, "
                    f"got {type(obj_ids)}",
                )

        match operation:
            case CrudOperation.CREATE_ONE:
                _verify_one_obj()
            case CrudOperation.CREATE_SOME:
                _verify_some_objs()
            case CrudOperation.READ_ONE:
                _verify_one_id()
            case CrudOperation.READ_SOME:
                _verify_some_ids()
            case CrudOperation.READ_ALL:
                _verify_no_data()
            case CrudOperation.UPDATE_ONE:
                _verify_one_obj()
            case CrudOperation.UPDATE_SOME:
                _verify_some_objs()
            case CrudOperation.UPSERT_ONE:
                _verify_one_obj()
            case CrudOperation.UPSERT_SOME:
                _verify_some_objs()
            case CrudOperation.DELETE_ONE:
                _verify_one_id()
            case CrudOperation.DELETE_SOME:
                _verify_some_ids()
            case CrudOperation.DELETE_ALL:
                _verify_no_data()
            case CrudOperation.UNDELETE_ONE:
                _verify_one_id()
            case CrudOperation.UNDELETE_SOME:
                _verify_some_ids()
            case CrudOperation.UNDELETE_ALL:
                _verify_no_data()
            case CrudOperation.EXISTS_ONE:
                _verify_one_id()
            case CrudOperation.EXISTS_SOME:
                _verify_some_ids()
            case _:
                raise NotImplementedError(f"Operation {operation} not implemented")
