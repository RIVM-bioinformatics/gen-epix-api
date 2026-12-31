"""Compatibility re-exports for FastApp test utilities."""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

from gen_epix.commondb.test.util import parse_stats as parse_stats
from gen_epix.commondb.test.util import set_log_level as set_log_level

from ..test_client.util import get_test_name as get_test_name
from ..test_client.util import get_test_output_dir as get_test_output_dir
from ..test_client.util import get_test_root_output_dir as get_test_root_output_dir

__all__ = [
    "get_test_name",
    "get_test_output_dir",
    "get_test_root_output_dir",
    "parse_stats",
    "set_log_level",
]
