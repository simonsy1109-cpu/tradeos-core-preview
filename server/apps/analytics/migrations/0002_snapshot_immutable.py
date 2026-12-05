from typing import ClassVar

from django.db import migrations

SQL = r"""
CREATE FUNCTION public.analytics_snapshot_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'POSTED_RECORD_IMMUTABLE' USING ERRCODE='23514', CONSTRAINT='report_snapshot_immutable';
END $$;
REVOKE ALL ON FUNCTION public.analytics_snapshot_immutable() FROM PUBLIC;
CREATE TRIGGER report_snapshot_immutable BEFORE UPDATE OR DELETE ON public.analytics_reportsnapshot
 FOR EACH ROW EXECUTE FUNCTION public.analytics_snapshot_immutable();
"""


class Migration(migrations.Migration):
    dependencies: ClassVar[list] = [('analytics', '0001_initial')]
    operations: ClassVar[list] = [
        migrations.RunSQL(
            SQL,
            'DROP TRIGGER report_snapshot_immutable ON public.analytics_reportsnapshot; DROP FUNCTION public.analytics_snapshot_immutable();',
        )
    ]
