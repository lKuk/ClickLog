from urllib.parse import parse_qsl, urlencode

from django.db import migrations


def update_saved_view_page_size(apps, schema_editor):
    SavedView = apps.get_model('journals', 'SavedView')
    views = SavedView.objects.using(schema_editor.connection.alias).filter(journal__page_size=50)
    for view in views.iterator():
        params = parse_qsl(view.query, keep_blank_values=True)
        if ('per', '25') in params:
            view.query = urlencode([(key, '50' if (key, value) == ('per', '25') else value)
                                    for key, value in params])
            view.save(update_fields=['query'])


class Migration(migrations.Migration):
    dependencies = [
        ('journals', '0004_default_page_size_50'),
    ]

    operations = [
        migrations.RunPython(update_saved_view_page_size, migrations.RunPython.noop),
    ]
