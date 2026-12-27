"""CommonDB test support for integration build_db base."""

import datetime

from test.test_client.enum import EnumTestType

# Variables for debugging purposes

TEST_TYPE = EnumTestType.COMMONDB_INTEGRATION_BUILD_DB

SKIP_RAISE = False
SKIP_ENDPOINTS = True
SKIP_CREATE_DATA = False
VERBOSE = False

ALL_USERS = [
    "root1_1",
    "app_admin1_1",
    "refdata_admin1_1",
    "org_admin1_1",
    "org_user1_1",
    "guest1_1",
]

# Variables used in tests
BELOW_ROOT_USERS = [
    "app_admin1_1",
    "refdata_admin1_1",
    "org_admin1_1",
    "org_user1_1",
    "guest1_1",
]

APP_ADMIN_OR_ABOVE_USERS = [
    "root1_1",
    "app_admin1_1",
]

REFDATA_ADMIN_OR_ABOVE_USERS = [
    "root1_1",
    "app_admin1_1",
    "refdata_admin1_1",
]

BELOW_APP_ADMIN_USERS = [
    "refdata_admin1_1",
    "org_admin1_1",
    "org_user1_1",
    "guest1_1",
]

BELOW_APP_ADMIN_REFDATA_USERS = [
    "refdata_admin1_1",
]

BELOW_APP_ADMIN_DATA_USERS = [
    "org_admin1_1",
    "org_user1_1",
    "guest1_1",
]

BELOW_USER_ADMIN_USERS = [
    "refdata_admin1_1",
    "org_user1_1",
    "guest1_1",
]

NO_DATA_USERS = [
    "refdata_admin1_1",
    "guest1_1",
]

GUEST_USERS = [
    "guest1_1",
]

DATA_USERS = [
    "root1_1",
    "app_admin1_1",
    "org_admin1_1",
    "org_user1_1",
]

NON_GUEST_USERS = [
    "root1_1",
    "app_admin1_1",
    "refdata_admin1_1",
    "org_admin1_1",
    "org_user1_1",
]

ROOT = "root1_1"
APP_ADMIN = "app_admin1_1"
REFDATA_ADMIN = "refdata_admin1_1"
ORG_ADMIN = "org_admin1_1"
ORG_USER = "org_user1_1"
GUEST = "guest1_1"

USER_NAME_ROOTS = {
    "root",
    "app_admin",
    "refdata_admin",
    "org_admin",
    "org_user",
    "guest",
}
DEFAULT_CREATED_AT = datetime.datetime(2023, 1, 1, tzinfo=datetime.timezone.utc)
DEFAULT_MODIFIED_AT = datetime.datetime(2023, 6, 1, tzinfo=datetime.timezone.utc)
