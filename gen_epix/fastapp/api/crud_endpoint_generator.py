"""Generate FastAPI routes that dispatch domain CRUD commands.

The module translates ``CrudEndpointSet`` configuration into GET, POST, PUT,
and DELETE routes. Generated handlers validate input, construct CRUD commands,
dispatch them through ``App.handle``, convert domain models to API models, and
delegate failures to the configured exception handler.
"""

from __future__ import annotations

# Pylint flags the established domain parameter name `filter` as shadowing a builtin.
# pylint: disable=redefined-builtin
import itertools
import json
from collections.abc import Callable, Hashable
from typing import Any, ClassVar, get_type_hints
from uuid import UUID

from fastapi import APIRouter, FastAPI, status

from gen_epix.fastapp import exc, literal, model
from gen_epix.fastapp.api import exc as api_exc
from gen_epix.fastapp.api.crud_endpoint_set import CrudEndpointSet
from gen_epix.fastapp.app import App
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.fastapp.enum import (
    CrudEndpointType,
    CrudOperation,
    CrudOperationSet,
    HttpMethod,
    PermissionType,
    PermissionTypeSet,
    StringCasing,
)
from gen_epix.fastapp.model import Permission
from gen_epix.filter import CompositeFilter, Filter, FilterUnion


class CrudEndpointGenerator:
    """Encapsulates generating command-backed CRUD routes for a configured domain resource.

    Each generator method registers a FastAPI endpoint from a ``CrudEndpointSet``.
    The resulting handler builds the appropriate CRUD command, delegates its
    execution to the application's command lifecycle, and translates domain
    models to configured API response models. It supports single and batch
    operations, pagination, filter queries, and optional identifier-only writes.

    Route construction is transport-only: authorization and domain behavior are
    enforced by the command policies and handlers invoked through ``App.handle``.
    """

    _USER_DEPENDENCY_REQUIRED: ClassVar[str] = "User dependency must be provided"
    _READ_API_MODEL_REQUIRED: ClassVar[str] = "Read API model class must be provided"
    _CREATE_API_MODEL_REQUIRED: ClassVar[str] = (
        "Create API model class must be provided"
    )
    _EXCEPTION_HANDLER_MUST_RAISE: ClassVar[str] = (
        "Exception handler expected to raise exception"
    )
    _OBJECT_ID_PATH_SUFFIX: ClassVar[str] = "/{object_id}"

    DEFAULT_BATCH_ROUTE_SUFFIX: ClassVar[str] = literal.DEFAULT_BATCH_ROUTE_SUFFIX
    DEFAULT_QUERY_ROUTE_SUFFIX: ClassVar[str] = literal.DEFAULT_QUERY_ROUTE_SUFFIX
    DEFAULT_IDS_ROUTE_SUFFIX: ClassVar[str] = literal.DEFAULT_IDS_ROUTE_SUFFIX
    DEFAULT_EXISTS_ROUTE_SUFFIX: ClassVar[str] = literal.DEFAULT_EXISTS_ROUTE_SUFFIX

    CRUD_OPERATION_TO_ENDPOINT_TYPE: ClassVar[dict[CrudOperation, CrudEndpointType]] = {
        CrudOperation.READ_ALL: CrudEndpointType.GET_ALL,
        CrudOperation.READ_SOME: CrudEndpointType.GET_SOME,
        CrudOperation.READ_ONE: CrudEndpointType.GET_ONE,
        CrudOperation.CREATE_ONE: CrudEndpointType.POST_ONE,
        CrudOperation.CREATE_SOME: CrudEndpointType.POST_SOME,
        CrudOperation.UPDATE_ONE: CrudEndpointType.PUT_ONE,
        CrudOperation.UPDATE_SOME: CrudEndpointType.PUT_SOME,
        CrudOperation.DELETE_ONE: CrudEndpointType.DELETE_ONE,
        CrudOperation.DELETE_SOME: CrudEndpointType.DELETE_SOME,
        CrudOperation.DELETE_ALL: CrudEndpointType.DELETE_ALL,
        CrudOperation.EXISTS_ONE: CrudEndpointType.GET_EXISTS_ONE,
        CrudOperation.EXISTS_SOME: CrudEndpointType.GET_EXISTS_SOME,
    }
    CRUD_ENDPOINT_TYPE_ORDER: ClassVar[list[CrudEndpointType]] = [
        CrudEndpointType.GET_ALL,
        CrudEndpointType.DELETE_ALL,
        CrudEndpointType.POST_QUERY,
        CrudEndpointType.POST_QUERY_IDS,
        CrudEndpointType.POST_SOME,
        CrudEndpointType.GET_SOME,
        CrudEndpointType.PUT_SOME,
        CrudEndpointType.DELETE_SOME,
        CrudEndpointType.GET_EXISTS_SOME,
        CrudEndpointType.POST_ONE,
        CrudEndpointType.GET_ONE,
        CrudEndpointType.GET_EXISTS_ONE,
        CrudEndpointType.PUT_ONE,
        CrudEndpointType.DELETE_ONE,
    ]

    @staticmethod
    def _default_validate_query_filter(
        query_filter: Filter,
    ) -> bool:
        """Allow query filters with at most one level of composite filters."""
        if isinstance(query_filter, CompositeFilter):
            for subfilter in query_filter.filters:
                if isinstance(subfilter, CompositeFilter):
                    return False
        return True

    @staticmethod
    def _convert_create_objs(
        route: CrudEndpointSet,
        create_api_model_class: type,
        create_objs: list[Any],
    ) -> list[Any]:
        """Convert create API objects to domain models when their classes differ."""
        if route.model_class is create_api_model_class:
            return create_objs
        return [
            create_api_model_class.to_model(obj)  # type: ignore[attr-defined]
            for obj in create_objs
        ]

    @staticmethod
    def convert_ids_string_to_list(
        id_class: type, ids_str: str
    ) -> tuple[list | None, list[str]]:
        """Parse comma-separated or JSON-encoded identifiers for a route parameter.

        Args:
            id_class: Target type used to convert each identifier.
            ids_str: Comma-separated values or a JSON array.

        Returns:
            Converted identifiers, or ``None`` for an invalid overall representation,
            and identifiers that could not be converted.
        """
        invalid_ids = []
        try:
            ids = [id_class(x) for x in ids_str.split(",")]
        except (ValueError, TypeError):
            try:
                raw_ids = json.loads(ids_str)
                ids = []
                for id_ in raw_ids:
                    try:
                        ids.append(id_class(id_))
                    except (ValueError, TypeError):
                        invalid_ids.append(id_)
            except (json.JSONDecodeError, TypeError):
                invalid_ids.append(ids_str)
                ids = None
        return ids, invalid_ids

    @classmethod
    def generate_get_all(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Generate get all."""
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            limit: int | None = None,
            offset: int | None = None,
        ) -> Any:
            """Endpoint function."""
            obj_ids = None
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.READ_ALL,
                    limit=limit or 0,
                    offset=offset or 0,
                )
            except ValueError as exception:
                error_code = "6fa3d1c9"
                handle_exception_fn(
                    error_code + route.endpoint_basename,
                    user,
                    exc.InvalidArgumentsError(error_code, str(exception)),
                )
                return None
            try:
                retval = route.app.handle(cmd)
                if route.model_class is not read_api_model_class:
                    retval = [read_api_model_class.from_model(x) for x in retval]  # type: ignore[attr-defined]
                return retval
            except Exception as exception:
                handle_exception_fn(
                    "79d26f4f" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=obj_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename,
            endpoint_function,
            HttpMethod.GET,
            list[read_api_model_class],
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__get_all",
        )

    @classmethod
    def generate_get_some(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        batch_route_suffix: str | None = None,
    ) -> None:
        """Generate get some."""
        if not batch_route_suffix:
            batch_route_suffix = cls.DEFAULT_BATCH_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)

        def endpoint_function(user: user_dependency, ids: str) -> Any:  # type: ignore[valid-type]
            """Endpoint function."""
            obj_ids, invalid_obj_ids = cls.convert_ids_string_to_list(id_class, ids)
            if invalid_obj_ids:
                # f-string parsing fails if this is not first passed to a variable
                error_code = "a8abf0e3"
                error_msg = ", ".join([f'"{x}"' for x in invalid_obj_ids])
                handle_exception_fn(
                    error_code,
                    user,
                    exc.InvalidIdsError(
                        error_code,
                        f"Invalid ids in ids query parameter: {error_msg}",
                        invalid_obj_ids,
                    ),
                    request_ids=invalid_obj_ids,
                )
                raise NotImplementedError(cls._EXCEPTION_HANDLER_MUST_RAISE)
            cmd = route.crud_command_class(
                user=user,
                obj_ids=obj_ids,
                operation=CrudOperation.READ_SOME,
            )
            try:
                retval = route.app.handle(cmd)
                if route.model_class is not read_api_model_class:
                    retval = [read_api_model_class.from_model(x) for x in retval]  # type: ignore[attr-defined]
                return retval

            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "fbc53f5d" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=obj_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + batch_route_suffix,
            endpoint_function,
            HttpMethod.GET,
            list[read_api_model_class],
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__get_some",
        )

    @classmethod
    def generate_get_exists_some(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        exists_route_suffix: str | None = None,
    ) -> None:
        """Generate get exists some."""
        if not exists_route_suffix:
            exists_route_suffix = cls.DEFAULT_EXISTS_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class

        def endpoint_function(user: user_dependency, ids: str) -> Any:  # type: ignore[valid-type]
            """Endpoint function."""
            obj_ids, invalid_obj_ids = cls.convert_ids_string_to_list(id_class, ids)
            if invalid_obj_ids:
                # f-string parsing fails if this is not first passed to a variable
                error_code = "d1a5f9c7"
                error_msg = ", ".join([f'"{x}"' for x in invalid_obj_ids])
                handle_exception_fn(
                    error_code,
                    user,
                    exc.InvalidIdsError(
                        error_code,
                        f"Invalid ids in ids query parameter: {error_msg}",
                        invalid_obj_ids,
                    ),
                    request_ids=invalid_obj_ids,
                )
                raise NotImplementedError(cls._EXCEPTION_HANDLER_MUST_RAISE)
            cmd = route.crud_command_class(
                user=user,
                obj_ids=obj_ids,
                operation=CrudOperation.EXISTS_SOME,
            )
            try:
                return route.app.handle(cmd)

            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "7b6e2a4d" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=obj_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + exists_route_suffix,
            endpoint_function,
            HttpMethod.GET,
            list[bool],
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__get_exists_some",
        )

    @classmethod
    def generate_post_query(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        query_route_suffix: str | None = None,
        return_id: bool = False,
        ids_route_suffix: str | None = None,
        validate_query_filter: (
            Callable[[Filter], bool] | None
        ) = _default_validate_query_filter,
    ) -> None:
        """Generate post query."""
        if not query_route_suffix:
            query_route_suffix = cls.DEFAULT_QUERY_ROUTE_SUFFIX
        if not ids_route_suffix:
            ids_route_suffix = cls.DEFAULT_IDS_ROUTE_SUFFIX
        route_suffix = query_route_suffix
        if return_id:
            route_suffix = route_suffix + ids_route_suffix
        operation_id = route.operation_id_basename or route.endpoint_basename
        operation_id += "__post_query"
        if return_id:
            operation_id += "__ids"
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            filter: FilterUnion | CompositeFilter,
            limit: int | None = None,
            offset: int | None = None,
        ) -> Any:
            """Endpoint function."""
            if validate_query_filter and not validate_query_filter(filter):
                error_code = f"cee23041{route.endpoint_basename}"
                handle_exception_fn(
                    error_code,
                    user,
                    exc.InvalidArgumentsError(error_code, "Invalid filter"),
                )
                raise NotImplementedError(cls._EXCEPTION_HANDLER_MUST_RAISE)
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.READ_ALL,
                    return_id=return_id,
                    limit=limit or 0,
                    offset=offset or 0,
                    query_filter=filter,
                )
            except ValueError as exception:
                error_code = "3bd8a4f1"
                handle_exception_fn(
                    error_code + route.endpoint_basename,
                    user,
                    exc.InvalidArgumentsError(error_code, str(exception)),
                )
                return None
            try:
                retval = route.app.handle(cmd)
                if not return_id and route.model_class is not read_api_model_class:
                    retval = [read_api_model_class.from_model(x) for x in retval]  # type: ignore[attr-defined]
                return retval

            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "ca2591fa" + route.endpoint_basename, user, exception
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + route_suffix,
            endpoint_function,
            HttpMethod.POST,
            list[id_class] if return_id else list[read_api_model_class],  # type: ignore[valid-type]
            route,
            operation_id=operation_id,
        )

    @classmethod
    def generate_get_one(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Generate get one."""
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            object_id: id_class,  # type: ignore[valid-type]
        ) -> Any:
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.READ_ONE,
                    obj_ids=object_id,
                )
                obj = route.app.handle(cmd)
                if route.model_class is not read_api_model_class:
                    obj = read_api_model_class.from_model(obj)  # type: ignore[attr-defined]
                return obj

            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "3680417c"
                    + route.endpoint_basename
                    + cls._OBJECT_ID_PATH_SUFFIX.format(object_id=object_id),
                    user,
                    exception,
                    request_ids=[object_id],
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + cls._OBJECT_ID_PATH_SUFFIX,
            endpoint_function,
            HttpMethod.GET,
            read_api_model_class,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__get_one",
        )

    @classmethod
    def generate_get_exists_one(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        exists_route_suffix: str | None = None,
    ) -> None:
        """Generate get exists one."""
        if not exists_route_suffix:
            exists_route_suffix = cls.DEFAULT_EXISTS_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            object_id: id_class,  # type: ignore[valid-type]
        ) -> Any:
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.EXISTS_ONE,
                    obj_ids=object_id,
                )
                return route.app.handle(cmd)

            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "f2c9e1b6"
                    + route.endpoint_basename
                    + cls._OBJECT_ID_PATH_SUFFIX.format(object_id=object_id),
                    user,
                    exception,
                    request_ids=[object_id],
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + cls._OBJECT_ID_PATH_SUFFIX + exists_route_suffix,
            endpoint_function,
            HttpMethod.GET,
            bool,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__get_exists_one",
        )

    @classmethod
    def generate_post_one(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Generate post one."""
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        create_api_model_class = route.create_api_model_class
        if create_api_model_class is None:
            raise ValueError(cls._CREATE_API_MODEL_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            create_obj: create_api_model_class,  # type: ignore[valid-type]
        ) -> Any:
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.CREATE_ONE,
                    objs=(
                        create_obj
                        if route.model_class is create_api_model_class
                        else create_api_model_class.to_model(create_obj)  # type: ignore[attr-defined]
                    ),
                    return_id=route.post_returns_id,
                )
                retval = route.app.handle(cmd)
                if (
                    not route.post_returns_id
                    and route.model_class is not read_api_model_class
                ):
                    retval = read_api_model_class.from_model(retval)  # type: ignore[attr-defined]
                return retval

            except Exception as exception:
                try:
                    request_ids = [create_obj.id]  # type: ignore[attr-defined]
                except (AttributeError, TypeError):
                    request_ids = None
                handle_exception_fn(
                    "02c70ca7" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=request_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename,
            endpoint_function,
            HttpMethod.POST,
            id_class if route.post_returns_id else read_api_model_class,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__post_one",
            status_code=status.HTTP_201_CREATED,
        )

    @classmethod
    def generate_post_some(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        batch_route_suffix: str | None = None,
    ) -> None:
        """Generate post some."""
        if not batch_route_suffix:
            batch_route_suffix = cls.DEFAULT_BATCH_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        create_api_model_class = route.create_api_model_class
        if create_api_model_class is None:
            raise ValueError(cls._CREATE_API_MODEL_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            create_objs: list[create_api_model_class],  # type: ignore[valid-type]
        ) -> Any:
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.CREATE_SOME,
                    objs=cls._convert_create_objs(
                        route, create_api_model_class, create_objs
                    ),
                    return_id=route.post_returns_id,
                )
                retval = route.app.handle(cmd)
                if (
                    not route.post_returns_id
                    and route.model_class is not read_api_model_class
                ):
                    retval = [read_api_model_class.from_model(x) for x in retval]  # type: ignore[attr-defined]
                return retval

            except Exception as exception:
                try:
                    request_ids = [x.id for x in create_objs]  # type: ignore[attr-defined]
                except (AttributeError, TypeError):
                    request_ids = None
                handle_exception_fn(
                    "e96480ac" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=request_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + batch_route_suffix,
            endpoint_function,
            HttpMethod.POST,
            (list[id_class] if route.post_returns_id else list[read_api_model_class]),  # type: ignore[valid-type]
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__post_some",
            status_code=status.HTTP_201_CREATED,
        )

    @classmethod
    def generate_put_one(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Register the single-object update endpoint for a CRUD resource.

        The generated transport handler converts the API model when needed and
        dispatches the update command through ``App.handle``.

        Args:
            fast_api: FastAPI application or router receiving the endpoint.
            route: Resource-specific CRUD endpoint configuration.
            handle_exception_fn: Exception adapter used by generated handlers.
        """
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class
        create_api_model_class = route.create_api_model_class
        if create_api_model_class is None:
            raise ValueError(cls._CREATE_API_MODEL_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            object_id: id_class,  # type: ignore[valid-type]
            update_obj: create_api_model_class,  # type: ignore[valid-type]
        ) -> Any:
            """Dispatch an update for one object addressed by its route identifier.

            Raises:
                BadRequest400HTTPException: If the URL identifier and request body's
                    identifier differ.
            """
            if update_obj.id != object_id:  # type: ignore[attr-defined]
                raise api_exc.BadRequest400HTTPException()
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.UPDATE_ONE,
                    objs=(
                        update_obj
                        if route.model_class is create_api_model_class
                        else create_api_model_class.to_model(update_obj)  # type: ignore[attr-defined]
                    ),
                    return_id=route.put_returns_id,
                )
                retval = route.app.handle(cmd)
                if (
                    not route.put_returns_id
                    and route.model_class is not read_api_model_class
                ):
                    retval = read_api_model_class.from_model(retval)  # type: ignore[attr-defined]
                return retval
            except Exception as exception:
                handle_exception_fn(
                    "1459d302"
                    + route.endpoint_basename
                    + cls._OBJECT_ID_PATH_SUFFIX.format(object_id=object_id),
                    user,
                    exception,
                    request_ids=[object_id],
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + cls._OBJECT_ID_PATH_SUFFIX,
            endpoint_function,
            HttpMethod.PUT,
            id_class if route.put_returns_id else read_api_model_class,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__put_one",
        )

    @classmethod
    def generate_put_some(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        batch_route_suffix: str | None = None,
    ) -> None:
        """Generate put some."""
        if not batch_route_suffix:
            batch_route_suffix = cls.DEFAULT_BATCH_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        create_api_model_class = route.create_api_model_class
        if create_api_model_class is None:
            raise ValueError(cls._CREATE_API_MODEL_REQUIRED)
        read_api_model_class = route.read_api_model_class
        if read_api_model_class is None:
            raise ValueError(cls._READ_API_MODEL_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            update_objs: list[create_api_model_class],  # type: ignore[valid-type]
        ) -> Any:
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.UPDATE_SOME,
                    objs=(
                        update_objs
                        if route.model_class is create_api_model_class
                        else [create_api_model_class.to_model(x) for x in update_objs]  # type: ignore[attr-defined]
                    ),
                    return_id=route.put_returns_id,
                )
                retval = route.app.handle(cmd)
                if (
                    not route.put_returns_id
                    and route.model_class is not read_api_model_class
                ):
                    retval = [read_api_model_class.from_model(x) for x in retval]  # type: ignore[attr-defined]
                return retval
            except Exception as exception:
                handle_exception_fn(
                    "b9359ae3" + route.endpoint_basename,
                    user,
                    exception,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + batch_route_suffix,
            endpoint_function,
            HttpMethod.PUT,
            (list[id_class] if route.put_returns_id else list[read_api_model_class]),  # type: ignore[valid-type]
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__put_some",
        )

    @classmethod
    def generate_delete_one(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Generate delete one."""
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class

        def endpoint_function(user: user_dependency, object_id: id_class) -> Any:  # type: ignore[valid-type]
            # TODO: distinguish between soft and hard delete through hard_delete:
            #  bool = False parameter
            """Endpoint function."""
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.DELETE_ONE,
                    obj_ids=object_id,
                )
                retval = route.app.handle(cmd)
                return retval
            except Exception as exception:
                handle_exception_fn(
                    "ab4df15f"
                    + route.endpoint_basename
                    + cls._OBJECT_ID_PATH_SUFFIX.format(object_id=object_id),
                    user,
                    exception,
                    request_ids=[object_id],
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + cls._OBJECT_ID_PATH_SUFFIX,
            endpoint_function,
            HttpMethod.DELETE,
            id_class,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__delete_one",
        )

    @classmethod
    def generate_delete_all(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
    ) -> None:
        """Generate delete all."""
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class

        def endpoint_function(user: user_dependency) -> Any:  # type: ignore[valid-type]
            """Endpoint function."""
            obj_ids = None
            try:
                cmd = route.crud_command_class(
                    user=user,
                    operation=CrudOperation.DELETE_ALL,
                    return_id=route.delete_all_returns_id,
                )
                retval = route.app.handle(cmd)
                return retval
            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "5dc0b25f" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=obj_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename,
            endpoint_function,
            HttpMethod.DELETE,
            list[id_class] if route.delete_all_returns_id else None,
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__delete_all",
        )

    @classmethod
    def generate_delete_some(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        route: CrudEndpointSet,
        handle_exception_fn: Callable,
        batch_route_suffix: str | None = None,
    ) -> None:
        """Generate delete some."""
        if not batch_route_suffix:
            batch_route_suffix = cls.DEFAULT_BATCH_ROUTE_SUFFIX
        user_dependency = route.user_dependency
        if user_dependency is None:
            raise ValueError(cls._USER_DEPENDENCY_REQUIRED)
        id_class = route.id_class

        def endpoint_function(
            user: user_dependency,  # type: ignore[valid-type]
            ids: str,
        ) -> Any:
            """Endpoint function."""
            obj_ids, invalid_obj_ids = cls.convert_ids_string_to_list(id_class, ids)
            if invalid_obj_ids:
                # f-string parsing fails if this is not first passed to a variable
                error_code = "e73f930b"
                error_msg = ", ".join([f'"{x}"' for x in invalid_obj_ids])
                handle_exception_fn(
                    error_code,
                    user,
                    exc.InvalidIdsError(
                        error_code,
                        f"Invalid ids in ids query parameter: {error_msg}",
                        invalid_obj_ids,
                    ),
                    request_ids=invalid_obj_ids,
                )
                raise NotImplementedError(cls._EXCEPTION_HANDLER_MUST_RAISE)
            try:
                cmd = route.crud_command_class(
                    user=user,
                    obj_ids=obj_ids,
                    operation=CrudOperation.DELETE_SOME,
                    return_id=route.delete_all_returns_id,
                )
                retval = route.app.handle(cmd)
                return retval
            # TODO: Add a specific exception for NotImplementedError
            except Exception as exception:
                handle_exception_fn(
                    "fce475e1" + route.endpoint_basename,
                    user,
                    exception,
                    request_ids=obj_ids,
                )
                raise NotImplementedError(
                    cls._EXCEPTION_HANDLER_MUST_RAISE
                ) from exception

        cls._add_route(
            fast_api,
            route.endpoint_basename + batch_route_suffix,
            endpoint_function,
            HttpMethod.DELETE,
            list[id_class],
            route,
            operation_id=(route.operation_id_basename or route.endpoint_basename)
            + "__delete_some",
        )

    @staticmethod
    def _add_route(
        fast_api: FastAPI | APIRouter,
        endpoint: str,
        endpoint_fn: Callable,
        method: HttpMethod,
        response_model: Any | None,
        route: CrudEndpointSet,
        operation_id: str | None = None,
        status_code: int | None = None,
    ) -> None:
        """Add route."""
        endpoint_fn.__annotations__ = get_type_hints(
            endpoint_fn,
            globalns=globals(),
            localns={
                "user_dependency": route.user_dependency,
                "id_class": route.id_class,
                "create_api_model_class": route.create_api_model_class,
                "read_api_model_class": route.read_api_model_class,
            },
            include_extras=True,
        )
        if not operation_id:
            tokens = endpoint.strip("/").split("/")
            if tokens[-1] == "{object_id}" or method.value.upper() == "POST":
                operation_id = tokens[0] + "__" + method.value.lower() + "_one"
            else:
                operation_id = tokens[0] + "__" + method.value.lower() + "_all"

        fast_api.add_api_route(
            "/" + endpoint,
            endpoint_fn,
            methods=[method.value],
            response_model=response_model,
            name=operation_id,
            description=route.description,
            operation_id=operation_id,
            response_model_exclude_none=bool(route.response_model_exclude_none),
            status_code=status_code,
        )

    @classmethod
    def generate_endpoints(
        cls: type[CrudEndpointGenerator],
        fast_api: FastAPI | APIRouter,
        routes: list[CrudEndpointSet],
        handle_exception_fn: Callable,
        batch_route_suffix: str | None = None,
        query_route_suffix: str | None = None,
        ids_route_suffix: str | None = None,
        exists_route_suffix: str | None = None,
        validate_query_filter: (
            Callable[[Filter], bool] | None
        ) = _default_validate_query_filter,
    ) -> None:
        """Generate endpoints."""
        function_map: dict[CrudEndpointType, Callable] = {
            CrudEndpointType.GET_ALL: cls.generate_get_all,
            CrudEndpointType.GET_SOME: cls.generate_get_some,
            CrudEndpointType.POST_QUERY: cls.generate_post_query,
            CrudEndpointType.POST_QUERY_IDS: cls.generate_post_query,
            CrudEndpointType.GET_ONE: cls.generate_get_one,
            CrudEndpointType.GET_EXISTS_ONE: cls.generate_get_exists_one,
            CrudEndpointType.GET_EXISTS_SOME: cls.generate_get_exists_some,
            CrudEndpointType.POST_ONE: cls.generate_post_one,
            CrudEndpointType.POST_SOME: cls.generate_post_some,
            CrudEndpointType.PUT_ONE: cls.generate_put_one,
            CrudEndpointType.PUT_SOME: cls.generate_put_some,
            CrudEndpointType.DELETE_ALL: cls.generate_delete_all,
            CrudEndpointType.DELETE_SOME: cls.generate_delete_some,
            CrudEndpointType.DELETE_ONE: cls.generate_delete_one,
        }
        # Go over each route and create the endpoints
        for route in routes:
            # Create each endpoint type in order to avoid path conflicts, e.g. if
            # /batch overlaps with /{object_id} then /batch should be created first
            for endpoint_type in cls.CRUD_ENDPOINT_TYPE_ORDER:
                if endpoint_type not in route.endpoint_types:
                    continue
                extra_args = cls._get_endpoint_extra_args(
                    endpoint_type,
                    batch_route_suffix,
                    query_route_suffix,
                    ids_route_suffix,
                    exists_route_suffix,
                    validate_query_filter,
                )
                function_map[endpoint_type](
                    fast_api, route, handle_exception_fn, **extra_args
                )

    @staticmethod
    def _get_endpoint_extra_args(
        endpoint_type: CrudEndpointType,
        batch_route_suffix: str | None,
        query_route_suffix: str | None,
        ids_route_suffix: str | None,
        exists_route_suffix: str | None,
        validate_query_filter: Callable[[Filter], bool] | None,
    ) -> dict[str, Any]:
        """Return optional generator arguments for one CRUD endpoint type."""
        if endpoint_type in {
            CrudEndpointType.POST_QUERY,
            CrudEndpointType.POST_QUERY_IDS,
        }:
            return {
                "query_route_suffix": query_route_suffix,
                "return_id": endpoint_type == CrudEndpointType.POST_QUERY_IDS,
                "ids_route_suffix": ids_route_suffix,
                "validate_query_filter": validate_query_filter,
            }
        if endpoint_type in {
            CrudEndpointType.POST_SOME,
            CrudEndpointType.GET_SOME,
            CrudEndpointType.PUT_SOME,
            CrudEndpointType.DELETE_SOME,
        }:
            return {"batch_route_suffix": batch_route_suffix}
        if endpoint_type in {
            CrudEndpointType.GET_EXISTS_ONE,
            CrudEndpointType.GET_EXISTS_SOME,
        }:
            return {"exists_route_suffix": exists_route_suffix}
        return {}

    @classmethod
    def create_crud_endpoint_set_for_domain(
        cls: type[CrudEndpointGenerator],
        app: App,
        service_type: Hashable | set[Hashable] | None = None,
        user_dependency: Callable | None = None,
        excluded_permissions: (
            set[Permission] | dict[type[model.Model], PermissionTypeSet | None] | None
        ) = None,
        excluded_crud_operations: (
            dict[type[model.Model], set[CrudOperation]] | None
        ) = None,
        excluded_crud_endpoint_types: (
            dict[type[model.Model], set[CrudEndpointType]] | None
        ) = None,
        default_description: str | None = None,
        endpoint_string_casing: StringCasing = StringCasing.SNAKE_CASE,
        query_filter_validator: (
            Callable[[Filter], bool] | None
        ) = _default_validate_query_filter,
    ) -> list[CrudEndpointSet]:
        """Create CRUD endpoint configurations for persistable domain entities.

        Selects entities by service type, derives permitted operations, and applies
        caller-supplied permission, operation, and endpoint exclusions.

        Args:
            app: Application whose domain supplies entity metadata and permissions.
            service_type: Optional service type or set of service types to include.
            user_dependency: Optional FastAPI dependency injected into each endpoint.
            excluded_permissions: Permissions to exclude globally or by model.
            excluded_crud_operations: Operations to exclude by model.
            excluded_crud_endpoint_types: Endpoint types to exclude by model.
            default_description: Description used when a CRUD command lacks one.
            endpoint_string_casing: Casing used for endpoint basenames.
            query_filter_validator: Optional validator for query route filters.

        Returns:
            Endpoint configurations for selected persistable entities.

        Raises:
            DomainException: If ``service_type`` is neither a service identifier nor a
                set of service identifiers.
        """
        # Parse exclusions
        if excluded_permissions is None:
            excluded_permissions = app.domain.get_model_excluded_permissions()  # type: ignore[assignment] # Unclear why raised
        parsed_excluded_permissions: set[Permission] = set()
        if isinstance(excluded_permissions, dict):
            parsed_excluded_permissions = set()
            for model_class, permission_type_set in excluded_permissions.items():
                parsed_excluded_permissions.update(
                    app.domain.get_permissions_for_model(
                        model_class, permission_type_set=permission_type_set
                    )
                )
        elif isinstance(excluded_permissions, set):
            parsed_excluded_permissions = excluded_permissions
        if excluded_crud_operations is None:
            excluded_crud_operations = {}
        if excluded_crud_endpoint_types is None:
            excluded_crud_endpoint_types = {}
        # Create CRUD endpoint sets
        if service_type is None:
            entities = app.domain.get_dag_sorted_entities()
        elif isinstance(service_type, set):
            entities = list(
                itertools.chain.from_iterable(
                    app.domain.get_dag_sorted_entities(service_type=x)
                    for x in service_type
                )
            )
        elif isinstance(service_type, Hashable):
            entities = app.domain.get_dag_sorted_entities(service_type=service_type)
        else:
            raise exc.DomainException(
                "602fbb1b",
                f"Invalid service type {service_type} for CRUD endpoint generation",
            )
        crud_endpoint_sets = []
        for entity in entities:
            if not entity.persistable:
                continue
            assert issubclass(entity.model_class, model.Model)
            crud_endpoint_sets.append(
                cls.get_crud_endpoint_set_for_entity(
                    entity,
                    app,
                    user_dependency=user_dependency,
                    excluded_permissions=parsed_excluded_permissions,
                    excluded_crud_operations=excluded_crud_operations.get(
                        entity.model_class
                    ),
                    excluded_crud_endpoint_types=excluded_crud_endpoint_types.get(
                        entity.model_class
                    ),
                    default_description=default_description,
                    endpoint_string_casing=endpoint_string_casing,
                    query_filter_validator=query_filter_validator,
                )
            )
        return crud_endpoint_sets

    @classmethod
    def get_crud_endpoint_set_for_entity(
        cls: type[CrudEndpointGenerator],
        entity: Entity,
        app: App,
        user_dependency: Callable | None = None,
        add_query_route: bool = True,
        excluded_permissions: set[Permission] | None = None,
        excluded_crud_operations: set[CrudOperation] | None = None,
        excluded_crud_endpoint_types: set[CrudEndpointType] | None = None,
        default_description: str | None = None,
        endpoint_string_casing: StringCasing = StringCasing.SNAKE_CASE,
        endpoint_string_is_plural: bool = True,
        query_filter_validator: (
            Callable[[Filter], bool] | None
        ) = _default_validate_query_filter,
    ) -> CrudEndpointSet:
        """Create the CRUD endpoint configuration for one persistable entity.

        Determines endpoint types from the entity's CRUD permissions after applying
        exclusions, and derives the API basename from the requested casing.

        Args:
            entity: Persistable entity whose routes are configured.
            app: Application supplying domain permissions.
            user_dependency: Optional FastAPI dependency injected into endpoints.
            add_query_route: Whether to include query endpoint types.
            excluded_permissions: Permissions excluded from this entity.
            excluded_crud_operations: CRUD operations excluded from this entity.
            excluded_crud_endpoint_types: Endpoint types excluded from this entity.
            default_description: Description used when the command lacks one.
            endpoint_string_casing: Casing used for the endpoint basename.
            endpoint_string_is_plural: Whether the endpoint basename is pluralized.
            query_filter_validator: Optional validator for query route filters.

        Returns:
            Fully configured CRUD endpoint set for ``entity``.

        Raises:
            DomainException: If the entity lacks a CRUD command class or requested
                endpoint name.
        """
        # Initialize some
        model_class = entity.model_class
        assert issubclass(model_class, model.Model)
        if excluded_crud_endpoint_types is None:
            excluded_crud_endpoint_types = set()
        if excluded_crud_operations is None:
            excluded_crud_operations = set()
        if excluded_permissions is None:
            excluded_permissions = set()
        # Get endpoint types to create, starting from all permissions for the model and removing any excluded ones
        crud_command_class = entity.crud_command_class
        if crud_command_class is None:
            raise exc.DomainException(
                "fce23000", f"Entity {entity.name} does not have a crud command class"
            )
        assert issubclass(crud_command_class, model.CrudCommand)
        permissions = (
            app.domain.get_permissions_for_model(model_class) - excluded_permissions
        )
        crud_operations = (
            cls.get_crud_operations_for_permissions(permissions)
            - excluded_crud_operations
        )
        crud_endpoint_types = (
            cls.get_crud_endpoint_types_for_operations(
                crud_operations, add_query_route=add_query_route
            )
        ) - excluded_crud_endpoint_types
        # Create CRUD endpoint set
        endpoint_basename = cls.get_endpoint_basename(
            entity, endpoint_string_casing, endpoint_string_is_plural
        )
        crud_endpoint_set = CrudEndpointSet(
            model_class=model_class,
            create_api_model_class=entity.create_api_model_class,
            read_api_model_class=entity.read_api_model_class,
            endpoint_basename=endpoint_basename,
            crud_command_class=crud_command_class,
            endpoint_types=crud_endpoint_types,
            # Plural snake_case regardless of endpoint_string_casing/is_plural.
            operation_id_basename=entity.get_name_by_casing(
                StringCasing.SNAKE_CASE, is_plural=True
            )
            or entity.name,
            description=crud_command_class.__doc__ or default_description,
            # description=model_class.model_json_schema().get(
            #     "description", default_description
            # ),
            user_dependency=user_dependency,
            app=app,
            id_class=UUID,
            response_model_exclude_none=True,
            query_filter_validator=query_filter_validator,
        )
        return crud_endpoint_set

    @staticmethod
    def get_crud_operations_for_permissions(
        permissions: set[Permission] | frozenset[Permission],
    ) -> set[CrudOperation]:
        """Map CRUD permissions to the operations needed by generated endpoints.

        Args:
            permissions: Model permissions to translate into CRUD operations.

        Returns:
            CRUD operations enabled by the supplied permissions.

        Raises:
            NotImplementedError: If a permission uses an unsupported permission type.
        """
        crud_operations = set()
        for permission in permissions:
            permission_type = permission.permission_type
            if permission_type == PermissionType.CREATE:
                crud_operations.update(
                    {CrudOperation.CREATE_ONE, CrudOperation.CREATE_SOME}
                )
            elif permission_type == PermissionType.READ:
                crud_operations.update(CrudOperationSet.READ_OR_EXISTS.value)
            elif permission_type == PermissionType.UPDATE:
                crud_operations.update(
                    {CrudOperation.UPDATE_ONE, CrudOperation.UPDATE_SOME}
                )
            elif permission_type == PermissionType.DELETE:
                crud_operations.update(
                    {
                        CrudOperation.DELETE_ALL,
                        CrudOperation.DELETE_SOME,
                        CrudOperation.DELETE_ONE,
                    }
                )
            else:
                raise NotImplementedError(
                    f"Permission type {permission_type} not implemented"
                )
        return crud_operations

    @staticmethod
    def get_endpoint_basename(
        entity: Entity,
        string_casing: StringCasing = StringCasing.SNAKE_CASE,
        is_plural: bool = True,
    ) -> str:
        """Return the endpoint basename derived from entity naming metadata.

        Args:
            entity: Entity providing the configured name.
            string_casing: Casing used for the endpoint name.
            is_plural: Whether to request the plural entity name.

        Returns:
            Endpoint basename for the entity.

        Raises:
            DomainException: If the entity does not define the requested name.
        """
        name = entity.get_name_by_casing(string_casing, is_plural=is_plural)
        if name is None:
            raise exc.DomainException(
                "76435508",
                f"Entity {entity.name} does not have a {string_casing.value} name",
            )
        return name

    @classmethod
    def get_crud_endpoint_types_for_operations(
        cls: type[CrudEndpointGenerator],
        crud_operations: set[CrudOperation],
        add_query_route: bool = True,
    ) -> set[CrudEndpointType]:
        """Return crud endpoint types for operations."""
        crud_endpoint_types = set()
        for crud_operation in crud_operations:
            crud_endpoint_types.add(cls.CRUD_OPERATION_TO_ENDPOINT_TYPE[crud_operation])
            if crud_operation == CrudOperation.READ_ALL and add_query_route:
                crud_endpoint_types.update(
                    {
                        CrudEndpointType.POST_QUERY,
                        CrudEndpointType.POST_QUERY_IDS,
                    }
                )
        return crud_endpoint_types
