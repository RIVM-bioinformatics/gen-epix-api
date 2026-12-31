"""Expose OmopDB API request schemas used by shared router composition.

The facade exports person and cohort retrieval request bodies and the OmopDB
organization permission schema, including the inherited update-user request.
"""

# pylint: disable=useless-import-alias
from gen_epix.commondb.api import AddTracesRequestBody as AddTracesRequestBody
from gen_epix.commondb.api import (
    UpdateUserOwnOrganizationRequestBody as UpdateUserOwnOrganizationRequestBody,
)
from gen_epix.omopdb.api.model import ApiPermission as ApiPermission
from gen_epix.omopdb.api.model import (
    RetrievePersonsByIdsRequestBody as RetrievePersonsByIdsRequestBody,
)
from gen_epix.omopdb.api.model import (
    RetrieveSpecimenIdsByCohortIdsRequestBody as RetrieveSpecimenIdsByCohortIdsRequestBody,
)
