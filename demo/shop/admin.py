from django.contrib import admin

from mcp_access.admin import MCPReadableAdmin

from .models import Order, Payment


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
