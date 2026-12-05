"""Published report references used by approved period transitions."""

from typing import Any

from apps.platform.authorization import require_actor, require_capability
from apps.platform.errors import DomainError
from apps.platform.services import canonical_hash

from .models import ReportSnapshot


def reconciliation_snapshots(*, context: Any, identifiers: list[str], period_id: str, revision: int) -> dict:
    """Return frozen versions only, scoped to the same period and ledger revision."""
    require_actor(context)
    rows = list(ReportSnapshot.objects.filter(company_id=context.company_id, pk__in=identifiers))
    if len(rows) != len(identifiers):
        raise DomainError('NOT_FOUND_OR_NOT_VISIBLE')
    if any(
        str(row.__dict__['period_id']) != period_id
        or row.ledger_revision != revision
        or row.reconciliation_status != 'reconciled'
        for row in rows
    ):
        raise DomainError('CLOSE_CHECK_FAILED')
    return {str(row.id): row.record_version for row in rows}


def adjustment_snapshot_refs(*, context: Any, identifiers: list[str], periods: dict[str, int]) -> dict:
    """Freeze visible report references for the already-authorized TX13 request."""
    import json

    from django.core.serializers.json import DjangoJSONEncoder

    require_actor(context)
    if not identifiers:
        return {}
    if len(set(identifiers)) != len(identifiers):
        raise DomainError('VALIDATION_FAILED', field='superseded_report_ids')
    rows = list(ReportSnapshot.objects.filter(company_id=context.company_id, pk__in=identifiers).order_by('id'))
    if len(rows) != len(identifiers):
        raise DomainError('NOT_FOUND_OR_NOT_VISIBLE')
    seen = set()
    references = {}
    for row in rows:
        period_id = str(row.__dict__['period_id'])
        if (
            period_id not in periods
            or row.ledger_revision is None
            or row.ledger_revision > periods[period_id]
            or row.reconciliation_status != 'reconciled'
        ):
            raise DomainError('REPUBLISHED_REPORT_REQUIRED')
        # R6-C208 binds the original publication independently of the current
        # period revision, while its replacement may be published concurrently.
        seen.add(period_id)
        frozen = {field.name: getattr(row, field.attname) for field in row._meta.fields}
        references[str(row.id)] = {
            'record_version': row.record_version,
            'period_id': period_id,
            'ledger_revision': row.ledger_revision,
            'sha256': canonical_hash(json.loads(json.dumps(frozen, cls=DjangoJSONEncoder))),
        }
    if seen != set(periods):
        raise DomainError('REPUBLISHED_REPORT_REQUIRED')
    return references


def lock_adjustment_snapshot_refs(*, context: Any, identifiers: list[str]) -> None:
    """Hold immutable report keys at the end of the request's L2M references."""
    from django.db import connection

    require_actor(context)
    require_capability(context, 'request_controlled_adjustment')
    if not connection.in_atomic_block:
        raise DomainError('LOCK_PROTOCOL_VIOLATION')
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT tradeos_kernel.lock_adjustment_snapshot_refs(%s,%s::uuid[])',
            [context.company_id, identifiers],
        )


def current_report_reference(*, context: Any, snapshot_id: str) -> dict:
    """Return only an authorized current reference; stale reports remain historical."""
    from uuid import UUID

    from django.db import connection

    require_actor(context)
    require_capability(context, 'publish_report_snapshot')
    try:
        identifier = UUID(str(snapshot_id))
    except (ValueError, TypeError, AttributeError):
        raise DomainError('VALIDATION_FAILED') from None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT s.id,s.ledger_revision,s.source_watermarks->>'content_hash',p.ledger_revision "
            'FROM public.analytics_reportsnapshot s JOIN public.finance_fiscalperiod p '
            'ON p.id=s.period_id AND p.company_id=s.company_id WHERE s.id=%s AND s.company_id=%s',
            [identifier, context.company_id],
        )
        row = cursor.fetchone()
    if row is None:
        raise DomainError('NOT_FOUND_OR_NOT_VISIBLE')
    if row[1] != row[3] or not row[2]:
        raise DomainError('REPUBLISHED_REPORT_REQUIRED')
    return {'id': str(row[0]), 'revision': row[1], 'hash': row[2]}
