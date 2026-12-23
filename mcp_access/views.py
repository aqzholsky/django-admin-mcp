import json
from pathlib import Path

from asgiref.sync import sync_to_async
from django.contrib import admin
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from django_admin_mcp.handlers.base import attach_messages_storage
from django_admin_mcp.models import MCPToken
from django_admin_mcp.tools import call_tool, get_tools
from django_admin_mcp.views import authenticate_token

# Белый список: всё, чего здесь нет (create, update, delete, bulk, action...), недоступно.
READ_OPERATIONS = {"find", "list", "get", "describe", "related", "history", "autocomplete"}
TOKEN_NAME = "personal-mcp"


def is_read_tool(name):
    return isinstance(name, str) and name.split("_", 1)[0] in READ_OPERATIONS


def result(request_id, data):
    return JsonResponse({"jsonrpc": "2.0", "id": request_id, "result": data})


def error(request_id, code, message):
    return JsonResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    )


def list_read_tools(request):
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.inputSchema,
            "annotations": {"readOnlyHint": True},
        }
        for tool in get_tools(request)
        if is_read_tool(tool.name)
    ]


@csrf_exempt
@require_POST
@transaction.non_atomic_requests
async def mcp_readonly(request):
    token = await authenticate_token(request)
    if token is None or not token.user.is_active or not token.user.is_staff:
        response = JsonResponse({"error": "Invalid token"}, status=401)
        response["WWW-Authenticate"] = "Bearer"
        return response

    try:
        body = json.loads(request.body)
    except ValueError:
        return error(None, -32700, "Parse error")
    if not isinstance(body, dict) or not isinstance(body.get("method"), str):
        return error(None, -32600, "Invalid request")
    if "id" not in body:  # уведомления остаются без ответа
        return HttpResponse(status=202)

    request_id, method = body["id"], body["method"]
    params = body.get("params") or {}
    if not isinstance(params, dict):
        return error(request_id, -32602, "Invalid params")

    # Настоящий пользователь: работают его права, has_view_permission и get_queryset.
    admin_request = HttpRequest()
    admin_request.method = "GET"
    admin_request.user = token.user
    attach_messages_storage(admin_request)

    if method == "initialize":
        return result(request_id, {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "django-admin-readonly", "version": "1.0.0"},
        })
    if method == "ping":
        return result(request_id, {})
    if method == "tools/list":
        return result(request_id, {"tools": await sync_to_async(list_read_tools)(admin_request)})
    if method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments") or {}
        if not is_read_tool(name) or not isinstance(arguments, dict):
            return error(request_id, -32602, "Unknown or read-only restricted tool")
        content = await call_tool(name, arguments, admin_request)
        text = content[0].text
        return result(request_id, {
            "content": [{"type": "text", "text": text}],
            "isError": "error" in json.loads(text),
        })
    return error(request_id, -32601, "Method not found")


@never_cache
@require_http_methods(["GET", "POST"])
def my_token(request):
    """Личная страница: сотрудник выпускает или отзывает только свой токен."""
    plaintext = None
    tokens = MCPToken.objects.filter(user=request.user, name=TOKEN_NAME)
    if request.method == "POST":
        with transaction.atomic():
            tokens.delete()
            if request.POST.get("action") == "issue":
                token = MCPToken.objects.create(user=request.user, name=TOKEN_NAME)
                plaintext = token.get_plaintext_token()
    return render(request, "mcp_access/my_token.html", {
        **admin.site.each_context(request),
        "title": "Мой MCP-токен",
        "plaintext": plaintext,
        "token": tokens.first(),
        "mcp_url": request.build_absolute_uri("/mcp/"),
        "desktop_config": desktop_config(request, plaintext) if plaintext else None,
        "bridge_url": bridge_script_url(),
    })


def bridge_script_url():
    try:
        return reverse("mcp_bridge_script")
    except NoReverseMatch:
        return None


def desktop_config(request, plaintext):
    server = {
        "command": "python3",
        "args": ["/ABSOLUTE/PATH/TO/mcp_bridge.py"],
        "env": {"MCP_ACCESS_URL": request.build_absolute_uri("/mcp/"), "MCP_ACCESS_TOKEN": plaintext},
    }
    return json.dumps({"mcpServers": {"django-admin": server}}, indent=2, ensure_ascii=False)


def bridge_script(request):
    source = (Path(__file__).with_name("bridge.py")).read_text(encoding="utf-8")
    response = HttpResponse(source, content_type="text/x-python; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="mcp_bridge.py"'
    return response
