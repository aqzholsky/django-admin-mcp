from django.contrib import admin

from mcp_access.admin import MCPReadableAdmin

from .models import Contact, Order, Payment, Vault


@admin.action(description="Wipe titles")
def wipe(modeladmin, request, queryset):
    queryset.update(title="WIPED")


@admin.register(Order)
class OrderAdmin(MCPReadableAdmin):
    mcp_exclude_fields = ["secret"]
    actions = [wipe]

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(owner=request.user)


@admin.register(Payment)
class PaymentAdmin(MCPReadableAdmin):
    pass


@admin.register(Vault)
class VaultAdmin(admin.ModelAdmin):
    pass


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    fieldsets = [(None, {"fields": ["name", "phone", "api_key", "vault", "owner"]})]
    list_display = ["id", "name"]
