from django.contrib import admin
from django.urls import path

from mcp_access.views import mcp_readonly, my_token

urlpatterns = [
    path("admin/mcp-token/", admin.site.admin_view(my_token), name="my_mcp_token"),
    path("admin/", admin.site.urls),
    path("mcp/", mcp_readonly),
]
