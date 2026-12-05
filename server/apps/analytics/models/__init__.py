"""Contract-owned ledger foundation models."""

from __future__ import annotations

from typing import Any, ClassVar

from django.db import models

from apps.platform.records import CompanyRecord


class ReportSnapshot(CompanyRecord):
    """ReportSnapshot persistent contract fields."""

    metric_versions = models.JSONField()
    as_of: models.DateTimeField[Any, Any] = models.DateTimeField()
    source_watermarks = models.JSONField()
    filters = models.JSONField()
    results = models.JSONField()
    reconciliation_status: models.TextField[Any, Any] = models.TextField(
        choices=[
            ('not_checked', 'not_checked'),
            ('reconciled', 'reconciled'),
            ('difference', 'difference'),
        ]
    )
    period: models.ForeignKey[Any, Any] = models.ForeignKey(
        'finance.FiscalPeriod',
        db_column='period_id',
        on_delete=models.PROTECT,
        related_name='+',
        null=True,
    )
    ledger_revision: models.BigIntegerField[Any, Any] = models.BigIntegerField(null=True)
    supersedes: models.ForeignKey[Any, Any] = models.ForeignKey(
        'analytics.ReportSnapshot',
        db_column='supersedes_id',
        on_delete=models.PROTECT,
        related_name='+',
        null=True,
    )

    class Meta:
        constraints: ClassVar[list] = [
            models.UniqueConstraint(fields=['id', 'company'], name='snapshot_company_identity')
        ]
