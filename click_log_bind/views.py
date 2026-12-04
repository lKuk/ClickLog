from django.contrib import messages
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from click_log_view.models import Journal
from click_log_view.permissions import admin_required

from .catalog import Package, discover, settings_values
from .forms import InstanceForm, JournalForm, MappingForm
from .models import IntegrationInstance
from .runner import worker_online


Status = IntegrationInstance.Status


def get_package(instance):
    return discover().get(instance.package_id) or Package(instance.package_id, instance.package_id,
                                                          error=gettext('Каталог пакета не найден.'))


def source_fields(instance, package):
    declared = {key: {**spec, 'label': gettext(spec['label'])}
                for key, spec in (package.fields or {}).items()}
    if not package.error and not package.dynamic:
        return declared, set()
    fields = instance.discovered_fields | declared
    confirmed = set(instance.confirmed_fields) if instance.field_scope == package.fingerprint else set()
    return fields, fields.keys() - confirmed - declared.keys()


def output_fields(instance, package, sources, pending):
    preview = instance.preview_values if instance.field_scope == package.fingerprint else {}
    return [{'key': key, 'label': spec['label'], 'pending': key in pending, 'value': preview.get(key)}
            for key, spec in sources.items()]


@admin_required
@require_GET
def integration_list(request):
    return render(request, 'integrations/list.html', {
        'packages': discover().values(), 'instances': IntegrationInstance.objects.select_related('journal'),
        'worker_online': worker_online(),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def integration_create(request, package_id):
    package = discover().get(package_id)
    if not package:
        raise Http404
    form = InstanceForm(request.POST if request.method == 'POST' else None, package=package)
    if not package.error and form.is_valid():
        instance = IntegrationInstance.objects.create(package_id=package.id, name=form.cleaned_data['name'],
                                                      settings=form.cleaned_data['settings'])
        messages.success(request, gettext('Экземпляр создан.'))
        return redirect('integration_detail', pk=instance.pk)
    return render(request, 'integrations/create.html', {'form': form, 'package': package})


@admin_required
@require_http_methods(['GET', 'POST'])
def integration_detail(request, pk):
    instance = get_object_or_404(IntegrationInstance.objects.select_related('journal'), pk=pk)
    package = get_package(instance)
    action = request.POST.get('action')

    if action == 'start':
        if package.error:
            messages.error(request, package.error)
        else:
            try:
                settings_values(package.settings, instance.settings)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                IntegrationInstance.objects.filter(pk=pk, wanted=False, generation=instance.generation).update(
                    wanted=True, generation=F('generation') + 1, status=Status.STARTING, diagnostic='')
        return redirect('integration_detail', pk=pk)

    if action == 'stop':
        IntegrationInstance.objects.filter(pk=pk, wanted=True).update(wanted=False, status=Status.STOPPING,
                                                                      diagnostic='')
        return redirect('integration_detail', pk=pk)

    form = InstanceForm(request.POST if action == 'settings' else None, package=package, instance=instance)
    if action == 'settings' and not package.error and form.is_valid():
        values = form.cleaned_data['settings']
        changes = {'name': form.cleaned_data['name']}
        if values != instance.settings:
            changes.update(settings=values, generation=F('generation') + 1, confirmed_fields=[],
                           preview_values={}, diagnostic='')
            if instance.wanted:
                changes['status'] = Status.STARTING
        updated = IntegrationInstance.objects.filter(pk=pk, generation=instance.generation,
                                                     wanted=instance.wanted).update(**changes)
        if updated:
            messages.success(request, gettext('Настройки сохранены.'))
        else:
            messages.error(request, gettext('Состояние экземпляра изменилось. Повторите сохранение.'))
        return redirect('integration_detail', pk=pk)

    journal_data = request.POST if action == 'mapping' else (request.GET if 'journal' in request.GET else None)
    journal_form = JournalForm(journal_data, initial={'journal': instance.journal_id})
    journal = journal_form.cleaned_data['journal'] if journal_form.is_valid() else instance.journal
    sources, pending = source_fields(instance, package)
    mapping = MappingForm(request.POST if action == 'mapping' else None, journal=journal, instance=instance,
                          sources=sources, pending=pending)
    if action == 'mapping' and journal_form.is_valid() and mapping.is_valid():
        IntegrationInstance.objects.filter(pk=pk).update(journal=journal, mapping=mapping.cleaned_data['mapping'])
        messages.success(request, gettext('Привязка сохранена.') if journal else gettext('Привязка снята.'))
        return redirect('integration_detail', pk=pk)

    return render(request, 'integrations/detail.html', {
        'instance': instance, 'package': package, 'form': form, 'journal_form': journal_form,
        'selected_journal': journal, 'selected_journal_id': journal.pk if journal else '',
        'mapping': mapping, 'output_fields': output_fields(instance, package, sources, pending),
        'worker_online': worker_online(),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def integration_delete(request, pk):
    instance = get_object_or_404(IntegrationInstance, pk=pk)
    if request.method == 'POST':
        instance.delete()
        messages.success(request, gettext('Экземпляр «%(name)s» удалён.') % {'name': instance.name})
        return redirect('integration_list')
    return render(request, 'confirm_delete.html', {
        'title': gettext('Удаление экземпляра «%(name)s»') % {'name': instance.name},
        'text': gettext(
            'Будут удалены настройки экземпляра и его привязка к журналу. '
            'Если экземпляр работает, диспетчер его остановит.'
        ),
        'cancel_url': 'integration_detail', 'cancel_pk': instance.pk,
    })


@admin_required
@require_GET
@never_cache
def integration_status(request, pk):
    instance = get_object_or_404(IntegrationInstance, pk=pk)
    package = get_package(instance)
    sources, pending = source_fields(instance, package)
    journal_form = JournalForm(request.GET)
    choices = {}
    if journal_form.is_valid() and journal_form.cleaned_data['journal']:
        mapping = MappingForm(journal=journal_form.cleaned_data['journal'], instance=instance, sources=sources,
                              pending=pending)
        choices = {name: list(field.choices) for name, field in mapping.fields.items()}
    return JsonResponse({'status': instance.get_status_display(), 'status_code': instance.status,
                         'diagnostic': gettext(instance.diagnostic) if instance.diagnostic else '',
                         'worker_online': worker_online(),
                         'wanted': instance.wanted, 'available': not package.error,
                         'fields': output_fields(instance, package, sources, pending), 'choices': choices})


@admin_required
@require_GET
def journal_integrations(request, pk):
    journal = get_object_or_404(Journal, pk=pk)
    return render(request, 'integrations/journal.html', {
        'journal': journal, 'instances': journal.integration_instances.all(),
        'unbound': IntegrationInstance.objects.filter(journal__isnull=True), 'worker_online': worker_online(),
    })
