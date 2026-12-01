from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('journals', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='savedview',
            name='kind',
            field=models.CharField(choices=[('records', 'Записи'), ('pivot', 'Сводная таблица')], default='records', max_length=7, verbose_name='Раздел'),
        ),
        migrations.AddConstraint(
            model_name='savedview',
            constraint=models.UniqueConstraint(condition=models.Q(('kind', 'pivot')), fields=('journal', 'user', 'name'), name='unique_pivot_view_name'),
        ),
    ]
