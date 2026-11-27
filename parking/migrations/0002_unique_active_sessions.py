from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('parking', '0001_initial')]

    operations = [
        migrations.AddConstraint(
            model_name='transaction',
            constraint=models.UniqueConstraint(
                fields=['vehicle'], condition=models.Q(status__in=['open', 'awaiting_payment']),
                name='parking_one_active_session_per_vehicle',
            ),
        ),
        migrations.AddConstraint(
            model_name='transaction',
            constraint=models.UniqueConstraint(
                fields=['slot'], condition=models.Q(status__in=['open', 'awaiting_payment']),
                name='parking_one_active_session_per_slot',
            ),
        ),
    ]
