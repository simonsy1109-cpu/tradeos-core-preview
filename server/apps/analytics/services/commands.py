"""Publish the S1-2 immutable period snapshot in the existing command transaction."""

import hashlib
from datetime import datetime
from typing import Any
from uuid import UUID

from apps.platform.authorization import authorization_anchor, require_capability
from apps.platform.errors import DomainError
from apps.platform.kernel_authorization import (
    consume_execution_permit,
    lock_execution_permit,
)
from apps.platform.selectors import lock_company_policy
from apps.platform.services import canonical_hash, record_result, run_command, signal
from django.db import connection
from django.views.decorators.debug import sensitive_variables

from ..models import ReportSnapshot


def validate_snapshot_payload(payload: dict) -> None:
    """Validate the frozen minimal schema, including its explicit empty filter set."""
    required = {'period_id', 'ledger_revision', 'as_of', 'filters'}
    if type(payload) is not dict or not required <= payload.keys() or payload.keys() - required - {'supersedes_id'}:
        raise DomainError('VALIDATION_FAILED')
    for field in ('period_id', 'supersedes_id'):
        if field not in payload:
            continue
        try:
            if not isinstance(payload[field], str) or str(UUID(payload[field])) != payload[field]:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise DomainError('VALIDATION_FAILED', field=field) from None
    if type(payload['ledger_revision']) is not int or payload['ledger_revision'] < 1:
        raise DomainError('VALIDATION_FAILED', field='ledger_revision')
    if type(payload['filters']) is not dict or payload['filters']:
        raise DomainError('VALIDATION_FAILED', field='filters')
    try:
        value = payload['as_of']
        if not isinstance(value, str) or 'T' not in value:
            raise ValueError()
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError()
    except (ValueError, TypeError):
        raise DomainError('VALIDATION_FAILED', field='as_of') from None


@sensitive_variables()
def publish_report_snapshot(
    *,
    context: Any,
    command_id: UUID,
    payload: dict,
    expected_versions: dict,
    token: str,
    probe: Any = None,
) -> dict:
    """Freeze one cutoff's actual visible input set; never use creation time as visibility."""
    validate_snapshot_payload(payload)
    if expected_versions:
        raise DomainError('VERSION_CONFLICT')
    canonical = {
        'canonical_version': 1,
        'command_name': 'publish_report_snapshot',
        'expected_versions': expected_versions,
        'payload': payload,
    }
    envelope = {**canonical, 'command_id': str(command_id)}

    def authorize() -> None:
        require_capability(context, 'publish_report_snapshot')

    def apply() -> dict:
        if not token:
            raise DomainError('FORBIDDEN')
        lock_execution_permit(context=context, envelope=envelope, token=token)
        digest = hashlib.sha256(token.encode()).hexdigest()
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT tradeos_kernel.lock_snapshot_period(%s,%s)',
                [context.session_key, digest],
            )
        signal(probe, 'after_snapshot_period_lock')
        authorization_anchor([context.company_id], namespace=8102)
        lock_company_policy(context=context)
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT tradeos_kernel.lock_snapshot_references(%s,%s)',
                [context.session_key, digest],
            )
        signal(probe, 'after_snapshot_reference_lock')
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT tradeos_kernel.publish_report_snapshot(%s,%s)',
                [context.session_key, digest],
            )
            identifier = cursor.fetchone()[0]
        row = ReportSnapshot.objects.get(pk=identifier, company_id=context.company_id)
        result = record_result(
            context=context,
            command_id=command_id,
            command_name='publish_report_snapshot',
            payload_hash=canonical_hash(canonical),
            anchor_type='ReportSnapshot',
            anchor_key=str(identifier),
            result_ids=[str(identifier)],
            versions=[{'entity_id': str(identifier), 'version': row.record_version}],
            business_state='published',
            extra={'content_hash': row.source_watermarks['content_hash']},
        )
        consume_execution_permit(
            context=context,
            envelope=envelope,
            token=token,
            receipt_id=UUID(result['receipt_id']),
        )
        return result

    return run_command(
        context=context,
        command_id=command_id,
        command_name='publish_report_snapshot',
        payload_hash=canonical_hash(canonical),
        authorize=authorize,
        apply=apply,
        probe=probe,
    )
