from typing import ClassVar

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies: ClassVar[list] = [
        ('analytics', '0002_snapshot_immutable'),
        ('finance', '0008_period_company_identity'),
    ]
    operations: ClassVar[list] = [
        migrations.AddConstraint(
            model_name='reportsnapshot',
            constraint=models.UniqueConstraint(fields=['id', 'company'], name='snapshot_company_identity'),
        ),
        migrations.RunSQL(
            'ALTER TABLE public.analytics_reportsnapshot ADD CONSTRAINT snapshot_period_company_fk '
            'FOREIGN KEY (period_id,company_id) REFERENCES public.finance_fiscalperiod(id,company_id) '
            'DEFERRABLE INITIALLY DEFERRED; '
            'ALTER TABLE public.analytics_reportsnapshot ADD CONSTRAINT snapshot_supersedes_company_fk '
            'FOREIGN KEY (supersedes_id,company_id) REFERENCES public.analytics_reportsnapshot(id,company_id) '
            'DEFERRABLE INITIALLY DEFERRED',
            'ALTER TABLE public.analytics_reportsnapshot DROP CONSTRAINT snapshot_period_company_fk; '
            'ALTER TABLE public.analytics_reportsnapshot DROP CONSTRAINT snapshot_supersedes_company_fk',
        ),
    ]
