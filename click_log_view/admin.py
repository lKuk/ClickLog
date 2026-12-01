from django.contrib import admin

from .models import Field, Journal, JournalAccess, SavedView


class FieldInline(admin.TabularInline):
    model = Field
    extra = 0
    fields = ['position', 'label', 'name', 'type', 'nullable', 'required', 'show_in_list', 'searchable']
    readonly_fields = ['name', 'type', 'nullable']  # меняются только через интерфейс (нужен ALTER TABLE)


@admin.register(Journal)
class JournalAdmin(admin.ModelAdmin):
    list_display = ['name', 'table_name', 'is_public', 'created_at']
    readonly_fields = ['table_name']
    inlines = [FieldInline]


@admin.register(JournalAccess)
class JournalAccessAdmin(admin.ModelAdmin):
    list_display = ['journal', 'user', 'level']
    list_filter = ['journal', 'level']


@admin.register(SavedView)
class SavedViewAdmin(admin.ModelAdmin):
    list_display = ['name', 'journal', 'kind', 'user', 'shared', 'created_at']
