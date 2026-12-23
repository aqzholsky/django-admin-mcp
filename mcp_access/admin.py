from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from django_admin_mcp import MCPAdminMixin
from django_admin_mcp.admin import MCPTokenAdmin


class MCPReadableAdmin(MCPAdminMixin, admin.ModelAdmin):
    """Базовый класс: модель видна в MCP тем, кто видит её в админке."""

    mcp_expose = True


# Хеш пароля не должен уходить в MCP даже через связи вида order -> owner.
# Если админка пользователей не наследует UserAdmin, задайте это поле в ней самой.
UserAdmin.mcp_exclude_fields = ["password"]

# Таблица токенов через MCP не нужна никому.
MCPTokenAdmin.mcp_expose = False
