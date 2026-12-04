from django.db import models
from django.utils.translation import gettext_lazy


class IntegrationInstance(models.Model):
    class Status(models.TextChoices):
        STOPPED = 'stopped', gettext_lazy('Остановлена')
        STARTING = 'starting', gettext_lazy('Запускается')
        RUNNING = 'running', gettext_lazy('Работает')
        STOPPING = 'stopping', gettext_lazy('Останавливается')
        ERROR = 'error', gettext_lazy('Ошибка')

    name = models.CharField(max_length=200)
    package_id = models.CharField(max_length=200)
    settings = models.JSONField(default=dict)
    journal = models.ForeignKey('journals.Journal', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='integration_instances')
    mapping = models.JSONField(default=dict)
    discovered_fields = models.JSONField(default=dict)
    confirmed_fields = models.JSONField(default=list)
    preview_values = models.JSONField(default=dict)
    field_scope = models.CharField(max_length=64, blank=True)
    wanted = models.BooleanField(default=False)
    generation = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.STOPPED)
    diagnostic = models.CharField(max_length=600, blank=True)

    class Meta:
        ordering = ['name', 'pk']
