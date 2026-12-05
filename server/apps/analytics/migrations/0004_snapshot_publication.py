"""Permit-bound minimal snapshot publication, immutable inputs and atomic receipt."""

import os
from typing import ClassVar

from django.db import migrations
from psycopg import sql

SQL = r"""
CREATE FUNCTION tradeos_kernel.lock_adjustment_snapshot_refs(company uuid,identifiers uuid[]) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,tradeos_kernel AS $$
BEGIN
 -- This finite lock entry has no business/approval write and returns no data.
 PERFORM id FROM public.analytics_reportsnapshot WHERE company_id=company AND id=ANY(identifiers)
  ORDER BY id FOR KEY SHARE;
END $$;

CREATE FUNCTION tradeos_kernel.lock_snapshot_period(secret text,digest text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,tradeos_kernel AS $$
DECLARE p public.platform_commandauthorization%ROWTYPE; target public.finance_fiscalperiod%ROWTYPE; parent record;
BEGIN
 p:=tradeos_kernel.configuration_permit(secret,digest,'publish_report_snapshot');
 SELECT * INTO target FROM public.finance_fiscalperiod
  WHERE id=(p.canonical_payload->'payload'->>'period_id')::uuid AND company_id=p.company_id;
 IF target.id IS NULL THEN
  RAISE EXCEPTION 'NOT_FOUND_OR_NOT_VISIBLE' USING ERRCODE='23514',CONSTRAINT='configuration_invisible'; END IF;
 FOR parent IN SELECT id FROM public.finance_fiscalperiod WHERE company_id=p.company_id
  AND start_date<=target.start_date ORDER BY start_date,id LOOP
  PERFORM id FROM public.finance_fiscalperiod WHERE id=parent.id FOR SHARE;
 END LOOP;
END $$;

CREATE FUNCTION tradeos_kernel.lock_snapshot_references(secret text,digest text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,tradeos_kernel AS $$
DECLARE p public.platform_commandauthorization%ROWTYPE; old_id uuid;
BEGIN
 p:=tradeos_kernel.configuration_permit(secret,digest,'publish_report_snapshot');
 PERFORM id FROM public.platform_approvalpolicy WHERE id=p.policy_version FOR KEY SHARE;
 old_id:=(p.canonical_payload->'payload'->>'supersedes_id')::uuid;
 IF old_id IS NOT NULL THEN
  PERFORM id FROM public.analytics_reportsnapshot WHERE id=old_id AND company_id=p.company_id FOR KEY SHARE;
  IF NOT FOUND THEN
   RAISE EXCEPTION 'NOT_FOUND_OR_NOT_VISIBLE' USING ERRCODE='23514',CONSTRAINT='configuration_invisible'; END IF;
 END IF;
END $$;

CREATE FUNCTION tradeos_kernel.publish_report_snapshot(secret text,digest text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,tradeos_kernel AS $$
DECLARE p public.platform_commandauthorization%ROWTYPE; b jsonb; target public.finance_fiscalperiod%ROWTYPE;
 identifier uuid:=gen_random_uuid(); cutoff date; watermarks jsonb; result jsonb; hash text; mismatch boolean;
BEGIN
 p:=tradeos_kernel.configuration_permit(secret,digest,'publish_report_snapshot'); b:=p.canonical_payload->'payload';
 PERFORM tradeos_kernel.lock_snapshot_period(secret,digest);
 PERFORM tradeos_kernel.lock_company_for_policy(secret);
 PERFORM tradeos_kernel.lock_snapshot_references(secret,digest);
 SELECT * INTO target FROM public.finance_fiscalperiod WHERE id=(b->>'period_id')::uuid AND company_id=p.company_id;
 IF p.expected_versions<>'{}'::jsonb OR target.ledger_revision<>(b->>'ledger_revision')::bigint THEN
  RAISE EXCEPTION 'VERSION_CONFLICT' USING ERRCODE='23514',CONSTRAINT='configuration_version'; END IF;
 cutoff:=((b->>'as_of')::timestamptz AT TIME ZONE 'Etc/GMT-3')::date;
 IF b->'filters'<>'{}'::jsonb OR cutoff<target.start_date OR cutoff>target.end_date
  OR (b ? 'supersedes_id' AND NOT EXISTS(SELECT 1 FROM public.analytics_reportsnapshot
   WHERE id=(b->>'supersedes_id')::uuid AND company_id=p.company_id AND period_id=target.id)) THEN
  RAISE EXCEPTION 'VALIDATION_FAILED' USING ERRCODE='23514',CONSTRAINT='configuration_validation'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.platform_rolegrant WHERE company_id=p.company_id AND user_id=p.actor_id
  AND capability='publish_report_snapshot' AND resource_type='ReportSnapshot' AND resource_id IS NULL
  AND field_group IS NULL AND (expires_at IS NULL OR expires_at>clock_timestamp())) THEN
  RAISE EXCEPTION 'FORBIDDEN' USING ERRCODE='23514',CONSTRAINT='authorization_current_capability'; END IF;

 -- One SQL statement fixes the visibility of both independent input sets.
 -- as_of is an accounting cutoff; it never filters by created_at/recorded_at.
 WITH events AS MATERIALIZED (
  SELECT * FROM public.finance_economicevent WHERE company_id=p.company_id AND posting_date<=cutoff AND state='applied'
 ), journals AS MATERIALIZED (
  SELECT * FROM public.finance_journal WHERE company_id=p.company_id AND posting_date<=cutoff AND status='posted'
 ), lines AS MATERIALIZED (
  SELECT l.*,j.economic_event_id,j.posting_date FROM public.finance_journalline l
   JOIN journals j ON j.id=l.journal_id WHERE l.company_id=p.company_id
 ), movements AS MATERIALIZED (
  SELECT * FROM public.finance_openitemmovement WHERE company_id=p.company_id AND posting_date<=cutoff
 ), source_lines AS MATERIALIZED (
  SELECT l.*,a.posting_date FROM public.finance_accountingadjustmentline l
   JOIN public.finance_accountingadjustment a ON a.id=l.adjustment_id
   WHERE l.company_id=p.company_id AND a.state='applied' AND a.posting_date<=cutoff
 ), gl AS (
  SELECT economic_event_id AS event_id,posting_date,open_item_id,
   sum(debit-credit) AS functional_amount,
   sum(CASE WHEN debit>0 THEN transaction_amount ELSE -transaction_amount END) AS original_amount
   FROM lines WHERE open_item_id IS NOT NULL GROUP BY 1,2,3
 ), source_totals AS (
  SELECT event_id,posting_date,open_item_id,sum(functional_signed) AS functional_amount,
   sum(amount_signed) AS original_amount FROM movements GROUP BY 1,2,3
 ), balances AS (
  SELECT account_id,sum(debit-credit)::text AS balance FROM lines GROUP BY account_id
 )
 SELECT jsonb_build_object(
   'visibility_snapshot',pg_current_snapshot()::text,'cutoff',cutoff,
   'period_revisions',(SELECT coalesce(jsonb_object_agg(id::text,ledger_revision),'{}'::jsonb)
    FROM public.finance_fiscalperiod WHERE company_id=p.company_id AND start_date<=target.start_date),
   'event_ids',(SELECT coalesce(jsonb_agg(id::text ORDER BY id),'[]'::jsonb) FROM events),
   'event_versions',(SELECT coalesce(jsonb_object_agg(id::text,record_version),'{}'::jsonb) FROM events),
   'journal_ids',(SELECT coalesce(jsonb_agg(id::text ORDER BY id),'[]'::jsonb) FROM journals),
   'journal_versions',(SELECT coalesce(jsonb_object_agg(id::text,record_version),'{}'::jsonb) FROM journals),
   'journal_line_ids',(SELECT coalesce(jsonb_agg(id::text ORDER BY id),'[]'::jsonb) FROM lines),
   'journal_line_versions',(SELECT coalesce(jsonb_object_agg(id::text,record_version),'{}'::jsonb) FROM lines),
   'source_ids',(SELECT coalesce(jsonb_agg(s.id::text ORDER BY s.id),'[]'::jsonb) FROM public.finance_economicsource s
    WHERE s.company_id=p.company_id AND EXISTS(SELECT 1 FROM events e WHERE e.economic_source_id=s.id)),
   'source_versions',(SELECT coalesce(jsonb_object_agg(s.id::text,s.record_version),'{}'::jsonb) FROM public.finance_economicsource s
    WHERE s.company_id=p.company_id AND EXISTS(SELECT 1 FROM events e WHERE e.economic_source_id=s.id)),
   'source_line_ids',(SELECT coalesce(jsonb_agg(id::text ORDER BY id),'[]'::jsonb) FROM source_lines),
   'source_line_versions',(SELECT coalesce(jsonb_object_agg(id::text,record_version),'{}'::jsonb) FROM source_lines),
   'movement_ids',(SELECT coalesce(jsonb_agg(id::text ORDER BY id),'[]'::jsonb) FROM movements),
   'movement_versions',(SELECT coalesce(jsonb_object_agg(id::text,record_version),'{}'::jsonb) FROM movements),
   'posting_rule_ids',(SELECT coalesce(jsonb_agg(DISTINCT posting_rule_id::text),'[]'::jsonb) FROM events),
   'currency_policy_ids',(SELECT coalesce(jsonb_agg(DISTINCT binding.currency_policy_id::text),'[]'::jsonb)
    FROM public.finance_eventpolicybinding binding JOIN events e ON e.id=binding.event_id)
  ),jsonb_build_object(
   'account_balances',(SELECT coalesce(jsonb_agg(to_jsonb(balances) ORDER BY account_id),'[]'::jsonb) FROM balances),
   'source_deltas',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',id,'currency',currency,
    'amount',delta_amount::text,'functional_amount',delta_functional::text) ORDER BY id),'[]'::jsonb) FROM source_lines),
   'movement_totals',(SELECT coalesce(jsonb_agg(jsonb_build_object('event_id',event_id,'posting_date',posting_date,
    'open_item_id',open_item_id,'amount',original_amount::text,'functional_amount',functional_amount::text)
    ORDER BY event_id,posting_date,open_item_id),'[]'::jsonb) FROM source_totals)
  ), EXISTS(SELECT 1 FROM gl FULL JOIN source_totals s USING(event_id,posting_date,open_item_id)
   WHERE gl.functional_amount IS DISTINCT FROM s.functional_amount OR gl.original_amount IS DISTINCT FROM s.original_amount)
   OR EXISTS(SELECT 1 FROM events e WHERE NOT EXISTS(SELECT 1 FROM journals j WHERE j.economic_event_id=e.id))
   OR EXISTS(SELECT 1 FROM journals j WHERE NOT EXISTS(SELECT 1 FROM events e WHERE e.id=j.economic_event_id))
 INTO watermarks,result,mismatch;
 IF mismatch THEN RAISE EXCEPTION 'CLOSE_CHECK_FAILED' USING ERRCODE='23514',CONSTRAINT='ledger_close_failed'; END IF;
 hash:=encode(sha256(convert_to(jsonb_build_object('payload',b,'inputs',watermarks,'results',result)::text,'UTF8')),'hex');
 p:=tradeos_kernel.configuration_permit(secret,digest,'publish_report_snapshot');
 INSERT INTO public.analytics_reportsnapshot(id,company_id,created_by,created_at,record_version,
  metric_versions,as_of,source_watermarks,filters,results,reconciliation_status,period_id,ledger_revision,supersedes_id)
 VALUES(identifier,p.company_id,p.actor_id,clock_timestamp(),1,'{"period_ledger":1}'::jsonb,
  (b->>'as_of')::timestamptz,watermarks||jsonb_build_object('content_hash',hash),b->'filters',result,
  'reconciled',target.id,target.ledger_revision,(b->>'supersedes_id')::uuid);
 RETURN identifier;
END $$;

CREATE FUNCTION tradeos_kernel.record_snapshot_receipt(body jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,tradeos_kernel AS $$
DECLARE r public.platform_commandreceipt%ROWTYPE; p public.platform_commandauthorization%ROWTYPE; target public.analytics_reportsnapshot%ROWTYPE;
BEGIN
 r:=jsonb_populate_record(NULL::public.platform_commandreceipt,body);
 PERFORM tradeos_kernel.validate_receipt_shape(body);
 SELECT * INTO p FROM public.platform_commandauthorization WHERE company_id=r.company_id AND actor_id=r.created_by
  AND command_id=r.command_id AND command_name='publish_report_snapshot' AND payload_hash=r.payload_hash
  AND state='available' AND expires_at>clock_timestamp();
 SELECT * INTO target FROM public.analytics_reportsnapshot WHERE id::text=r.business_anchor_key
  AND company_id=r.company_id AND created_by=r.created_by AND pg_xact_status(xmin::text::xid8)='in progress';
 IF p.id IS NULL OR target.id IS NULL OR r.command_name<>'publish_report_snapshot' OR r.business_anchor_type<>'ReportSnapshot'
  OR r.result->>'business_state'<>'published' OR r.result->'result_ids'<>jsonb_build_array(target.id::text)
  OR r.result->'versions'<>jsonb_build_array(jsonb_build_object('entity_id',target.id::text,'version',target.record_version))
  OR r.result->>'content_hash' IS DISTINCT FROM target.source_watermarks->>'content_hash'
  OR target.period_id::text IS DISTINCT FROM p.canonical_payload->'payload'->>'period_id'
  OR target.ledger_revision IS DISTINCT FROM (p.canonical_payload->'payload'->>'ledger_revision')::bigint THEN
  RAISE EXCEPTION 'AUTHORIZATION_BINDING_MISMATCH' USING ERRCODE='23514',CONSTRAINT='authorization_receipt'; END IF;
 INSERT INTO public.platform_commandreceipt SELECT r.*;
END $$;

CREATE FUNCTION public.analytics_snapshot_atomic_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF session_user=(SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid=TG_RELID) THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.platform_commandreceipt r
  JOIN public.platform_commandauthorization p ON p.consumed_receipt_id=r.id
  JOIN public.platform_auditevent a ON a.company_id=r.company_id AND a.actor_id=r.created_by
   AND a.action='publish_report_snapshot' AND a.target_id=NEW.id AND a.target_type='ReportSnapshot'
  WHERE r.company_id=NEW.company_id AND r.created_by=NEW.created_by AND r.command_name='publish_report_snapshot'
   AND r.business_anchor_type='ReportSnapshot' AND r.business_anchor_key=NEW.id::text
   AND r.effect_state='applied' AND p.state='consumed' AND p.command_id=r.command_id
   AND p.command_name=r.command_name AND p.payload_hash=r.payload_hash
   AND pg_xact_status(r.xmin::text::xid8)='in progress' AND pg_xact_status(a.xmin::text::xid8)='in progress'
   AND pg_xact_status(p.xmin::text::xid8)='in progress') THEN
  RAISE EXCEPTION 'AUTHORIZATION_BINDING_MISMATCH' USING ERRCODE='23514',CONSTRAINT='authorization_receipt'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.analytics_snapshot_atomic_guard() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER snapshot_atomic_effect AFTER INSERT ON public.analytics_reportsnapshot
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.analytics_snapshot_atomic_guard();
"""

FUNCTIONS = {
    'lock_adjustment_snapshot_refs': 'uuid,uuid[]',
    'lock_snapshot_period': 'text,text',
    'lock_snapshot_references': 'text,text',
    'publish_report_snapshot': 'text,text',
    'record_snapshot_receipt': 'jsonb',
}


def install_acl(apps, schema_editor) -> None:
    app, auth = os.environ['TRADEOS_APP_USER'], os.environ['TRADEOS_AUTH_USER']
    kernel = app.replace('tradeos_app_', 'tradeos_kernel_', 1)
    with schema_editor.connection.cursor() as cursor:
        k, a = sql.Identifier(kernel), sql.Identifier(app)
        cursor.execute(sql.SQL('GRANT CREATE ON SCHEMA tradeos_kernel TO {}').format(k))
        cursor.execute(
            sql.SQL('GRANT SELECT,INSERT,UPDATE(record_version) ON public.analytics_reportsnapshot TO {}').format(k)
        )
        cursor.execute(
            sql.SQL('GRANT SELECT ON public.analytics_reportsnapshot TO {},{}').format(a, sql.Identifier(auth))
        )
        for name, arguments in FUNCTIONS.items():
            signature = sql.SQL('tradeos_kernel.{}({})').format(sql.Identifier(name), sql.SQL(arguments))
            cursor.execute(sql.SQL('ALTER FUNCTION {} OWNER TO {}').format(signature, k))
            cursor.execute(sql.SQL('REVOKE ALL ON FUNCTION {} FROM PUBLIC').format(signature))
            cursor.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {} TO {}').format(signature, a))
        cursor.execute(sql.SQL('REVOKE CREATE ON SCHEMA tradeos_kernel FROM {}').format(k))


class Migration(migrations.Migration):
    dependencies: ClassVar[list] = [
        ('analytics', '0003_snapshot_company_relations'),
        ('finance', '0023_ordinary_posting_guards'),
    ]
    # 0024 already grants ReportSnapshot rights without declaring its owner.
    # This additive edge makes that dependency explicit for empty rebuilds.
    run_before: ClassVar[list] = [('finance', '0024_ordinary_ledger_entries')]
    operations: ClassVar[list] = [
        migrations.RunSQL(
            SQL,
            'DROP TRIGGER snapshot_atomic_effect ON public.analytics_reportsnapshot; '
            'DROP FUNCTION public.analytics_snapshot_atomic_guard(); '
            + ''.join(f'DROP FUNCTION tradeos_kernel.{name}({args});' for name, args in reversed(FUNCTIONS.items())),
        ),
        migrations.RunPython(install_acl, migrations.RunPython.noop),
    ]
