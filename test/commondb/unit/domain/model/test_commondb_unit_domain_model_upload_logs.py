"""Check upload result log behavior and status transitions."""

import pytest

from gen_epix.commondb.domain.model.upload import UploadResult
from gen_epix.etl.enum import EtlStatus
from gen_epix.etl.model import LogItem
from gen_epix.fastapp.enum import LogLevel


class TestUploadResultLogs:
    """Group tests for upload result logs."""

    def setup_method(self) -> None:
        """Support setup method in the test suite."""
        self.result = UploadResult.model_construct(
            id=None,
            status=EtlStatus.PENDING,
            is_new=False,
            logs=[],
        )

    def test_upload_log_item_is_shared_etl_log_item(self) -> None:
        """Verify expected behavior for upload log item is shared etl log item."""
        from gen_epix.commondb.domain.model.upload import UploadLogItem

        assert UploadLogItem is LogItem

    def test_add_error_sets_failed_and_is_queryable(self) -> None:
        """Verify expected behavior for add error sets failed and is queryable."""
        self.result.add_error("E001", "upload broke")
        assert self.result.status is EtlStatus.FAILED
        assert self.result.has_errors()

    @pytest.mark.parametrize(
        ("method", "severity", "code"),
        [
            ("add_warning", LogLevel.WARN, "W001"),
            ("add_info", LogLevel.INFO, "I001"),
        ],
    )
    def test_non_error_log_does_not_change_status(
        self, method: str, severity: LogLevel, code: str
    ) -> None:
        """Verify expected behavior for non error log does not change status."""
        getattr(self.result, method)(code, "message")
        assert self.result.status is EtlStatus.PENDING
        assert self.result.logs[0].severity is severity

    def test_add_logs_list_with_error_sets_failed(self) -> None:
        """Verify expected behavior for add logs list with error sets failed."""
        self.result.add_logs(
            [
                LogItem(code="W001", message="warn", severity=LogLevel.WARN),
                LogItem(code="E001", message="err", severity=LogLevel.ERROR),
            ]
        )
        assert self.result.status is EtlStatus.FAILED
        assert len(self.result.logs) == 2

    def test_add_logs_list_without_error_keeps_status(self) -> None:
        """Verify expected behavior for add logs list without error keeps status."""
        self.result.add_logs(
            [
                LogItem(code="I001", message="info", severity=LogLevel.INFO),
                LogItem(code="W001", message="warn", severity=LogLevel.WARN),
            ]
        )
        assert self.result.status is EtlStatus.PENDING

    def test_add_logs_single_error_sets_failed(self) -> None:
        """Verify expected behavior for add logs single error sets failed."""
        item = LogItem(code="E001", message="err", severity=LogLevel.ERROR)
        self.result.add_logs(item)
        assert self.result.status is EtlStatus.FAILED

    def test_add_logs_single_non_error_keeps_status(self) -> None:
        """Verify expected behavior for add logs single non-error keeps status."""
        item = LogItem(code="W001", message="warn", severity=LogLevel.WARN)
        self.result.add_logs(item)
        assert self.result.status is EtlStatus.PENDING

    def test_log_code_query_works_on_upload_result(self) -> None:
        """Verify expected behavior for log code query works on upload result."""
        self.result.add_warning("SPECIFIC_CODE", "msg")
        assert self.result.has_log_code("SPECIFIC_CODE")
        assert not self.result.has_log_code("OTHER_CODE")

    def test_successful_result_rejects_error_logs(self) -> None:
        """Verify expected behavior for successful result rejects error logs."""
        error = LogItem(code="E001", message="error", severity=LogLevel.ERROR)

        with pytest.raises(ValueError, match="Successful results cannot"):
            UploadResult(status=EtlStatus.CREATED, logs=[error])

    def test_failed_result_requires_error_logs(self) -> None:
        """Verify expected behavior for failed result requires error logs."""
        with pytest.raises(ValueError, match="Failed results must"):
            UploadResult(status=EtlStatus.FAILED)
