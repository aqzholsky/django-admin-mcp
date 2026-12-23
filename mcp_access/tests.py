"""Запуск: python demo/manage.py test mcp_access (нужны модели из demo/shop)."""

import io
import json
import os
from pathlib import Path
from unittest import mock

from crm.models import Contact as CrmContact
from django.contrib import admin
from django.contrib.admin import AdminSite
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ImproperlyConfigured
from django.test import LiveServerTestCase, TestCase, override_settings
from shop.models import Contact, Order, Payment, Vault

from django_admin_mcp.models import MCPToken
from mcp_access import bridge
from mcp_access.registry import expose_configured_models


class ReadOnlyMCPTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ann", password="x", is_staff=True)
        self.boss = User.objects.create_superuser("boss", password="x")
        self.grant("view_order")
        self.mine = Order.objects.create(title="mine", owner=self.user)
        self.alien = Order.objects.create(title="alien", owner=self.boss)
        Payment.objects.create(amount=5)
        self.token = self.issue(self.user)
        self.boss_token = self.issue(self.boss)

    def grant(self, codename):
        self.user.user_permissions.add(Permission.objects.get(codename=codename))

    def issue(self, user):
        return MCPToken.objects.create(user=user, name="t").get_plaintext_token()

    def rpc(self, method, params=None, token=None):
        return self.client.post(
            "/mcp/",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token or self.token}",
        )

    def names(self, token=None):
        return {tool["name"] for tool in self.rpc("tools/list", token=token).json()["result"]["tools"]}

    def call(self, name, arguments=None, token=None):
        return self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, token).json()

    def assertToolError(self, response):
        self.assertTrue(response["result"]["isError"], response)

    def test_only_viewable_models_are_visible(self):
        names = self.names()
        self.assertIn("list_order", names)
        self.assertFalse([n for n in names if "payment" in n])
        self.assertToolError(self.call("list_payment"))

    def test_token_table_is_hidden_even_from_superuser(self):
        self.assertFalse([n for n in self.names(self.boss_token) if "mcptoken" in n])

    def test_permission_changes_apply_immediately(self):
        self.grant("view_payment")
        self.assertIn("list_payment", self.names())
        self.user.user_permissions.clear()
        self.assertEqual(self.names(), {"find_models"})
        self.assertToolError(self.call("list_order"))

    def test_change_permission_implies_read_but_not_write(self):
        self.user.user_permissions.clear()
        self.grant("change_order")
        self.assertIn("list_order", self.names())
        self.assertNotIn("update_order", self.names())

    def test_rows_and_fields_match_admin(self):
        text = json.dumps(self.call("list_order"))
        self.assertIn("mine", text)
        self.assertNotIn("alien", text)
        self.assertNotIn("TOPSECRET", text)
        self.assertToolError(self.call("get_order", {"id": self.alien.pk}))
        self.assertIn("alien", json.dumps(self.call("list_order", token=self.boss_token)))

    def test_superuser_cannot_write(self):
        attempts = {
            "create_order": {"data": {"title": "n", "owner": self.boss.pk}},
            "update_order": {"id": self.mine.pk, "data": {"title": "n"}},
            "delete_order": {"id": self.mine.pk},
            "bulk_order": {"operation": "delete", "items": [self.mine.pk]},
            "action_order": {"action": "wipe", "ids": [self.mine.pk]},
            "actions_order": {},
        }
        for name, arguments in attempts.items():
            with self.subTest(name):
                self.assertIn("error", self.call(name, arguments, self.boss_token))
                self.assertNotIn(name, self.names(self.boss_token))
        self.assertEqual(sorted(Order.objects.values_list("title", flat=True)), ["alien", "mine"])

    def test_password_hash_never_leaks(self):
        calls = [
            ("related_order", {"id": self.mine.pk, "relation": "owner"}),
            ("get_order", {"id": self.mine.pk, "include_related": True}),
            ("list_order", {}),
        ]
        for name, arguments in calls:
            with self.subTest(name):
                response = self.call(name, arguments, self.boss_token)
                self.assertFalse(response["result"]["isError"], response)
                self.assertNotIn("pbkdf2", json.dumps(response))

    def test_hidden_fields_cannot_be_probed(self):
        probes = [
            {"filters": {"owner__password__startswith": "pbkdf2"}},
            {"filters": {"secret__startswith": "TOP"}},
            {"order_by": ["secret"]},
        ]
        for arguments in probes:
            with self.subTest(arguments):
                self.assertToolError(self.call("list_order", arguments, self.boss_token))

    def test_authentication(self):
        self.assertEqual(self.rpc("ping", token="bad").status_code, 401)
        for field in ("is_staff", "is_active"):
            with self.subTest(field):
                User.objects.filter(pk=self.user.pk).update(**{field: False})
                self.assertEqual(self.rpc("ping").status_code, 401)
                User.objects.filter(pk=self.user.pk).update(**{field: True})

    def test_token_page(self):
        url = "/admin/mcp-token/"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        first = self.client.post(url, {"action": "issue"}).context["plaintext"]
        self.assertIn("list_order", self.names(first))
        self.assertNotContains(self.client.get(url), first)
        second = self.client.post(url, {"action": "issue"}).context["plaintext"]
        self.assertEqual(self.rpc("ping", token=first).status_code, 401)
        self.assertEqual(self.rpc("ping", token=second).status_code, 200)
        self.client.post(url, {"action": "revoke"})
        self.assertEqual(self.rpc("ping", token=second).status_code, 401)

    def test_token_page_gives_desktop_bridge_config(self):
        self.client.force_login(self.user)
        page = self.client.post("/admin/mcp-token/", {"action": "issue"})
        server = json.loads(page.context["desktop_config"])["mcpServers"]["django-admin"]
        self.assertEqual(server["env"]["MCP_ACCESS_TOKEN"], page.context["plaintext"])
        self.assertTrue(server["env"]["MCP_ACCESS_URL"].endswith("/mcp/"))
        self.assertContains(page, "/admin/mcp-token/mcp_bridge.py")

    def test_bridge_download_is_staff_only_and_matches_module(self):
        url = "/admin/mcp-token/mcp_bridge.py"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        response = self.client.get(url)
        self.assertEqual(response.content.decode(), Path(bridge.__file__).read_text(encoding="utf-8"))
        self.assertIn("attachment", response["Content-Disposition"])

    def test_bridge_refuses_plain_http_to_remote_host(self):
        env = {"MCP_ACCESS_URL": "http://admin.example.com/mcp/", "MCP_ACCESS_TOKEN": "mcp_x.y"}
        with mock.patch.dict(os.environ, env), self.assertRaises(SystemExit) as stop:
            bridge.main()
        self.assertIn("https", str(stop.exception))


class ConfiguredModelsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("cat", password="x", is_staff=True)
        self.boss = User.objects.create_superuser("chief", password="x")
        for codename in ("view_contact", "view_vault"):
            self.user.user_permissions.add(*Permission.objects.filter(codename=codename))
        self.vault = Vault.objects.create(pin="4321")
        self.contact = Contact.objects.create(name="Ann", vault=self.vault, owner=self.boss)
        self.inactive = CrmContact.objects.create(name="gone", active=False)
        CrmContact.objects.create(name="here")
        self.token = MCPToken.objects.create(user=self.user, name="t").get_plaintext_token()
        self.boss_token = MCPToken.objects.create(user=self.boss, name="t").get_plaintext_token()

    def call(self, name, arguments=None, token=None):
        return ReadOnlyMCPTests.call(self, name, arguments, token)

    def rpc(self, method, params=None, token=None):
        return ReadOnlyMCPTests.rpc(self, method, params, token)

    def names(self, token=None):
        return ReadOnlyMCPTests.names(self, token)

    def test_colliding_names_are_both_exposed_with_app_prefix(self):
        names = self.names()
        self.assertIn("list_shop_contact", names)
        self.assertIn("list_crm_contact", names)
        self.assertNotIn("list_contact", names)

    def test_model_without_view_permission_is_hidden(self):
        crm_view = Permission.objects.filter(codename="view_contact", content_type__app_label="crm")
        self.user.user_permissions.remove(*crm_view)
        self.assertNotIn("list_crm_contact", self.names())
        self.assertTrue(self.call("list_crm_contact")["result"]["isError"])

    def test_unconfigured_model_is_not_exposed(self):
        self.assertFalse([n for n in self.names(self.boss_token) if "vault" in n])

    def test_admin_queryset_limits_rows(self):
        text = json.dumps(self.call("list_crm_contact"))
        self.assertIn("here", text)
        self.assertNotIn("gone", text)
        self.assertTrue(self.call("get_crm_contact", {"id": self.inactive.pk})["result"]["isError"])

    def test_fields_follow_admin_form_and_exclusions(self):
        response = self.call("get_shop_contact", {"id": self.contact.pk, "include_related": True}, self.boss_token)
        self.assertFalse(response["result"]["isError"], response)
        text = json.dumps(response)
        self.assertIn("Ann", text)
        for leaked in ("HIDDEN-IN-ADMIN", "SECRET-KEY", "+100", "4321", "pbkdf2"):
            with self.subTest(leaked):
                self.assertNotIn(leaked, text)

    def test_unexposed_related_model_serves_only_its_id(self):
        response = self.call("related_shop_contact", {"id": self.contact.pk, "relation": "vault"}, self.boss_token)
        self.assertFalse(response["result"]["isError"], response)
        self.assertNotIn("4321", json.dumps(response))

    def test_hidden_fields_cannot_be_probed(self):
        probes = [
            {"filters": {"api_key__startswith": "SECRET"}},
            {"filters": {"note__startswith": "HIDDEN"}},
            {"filters": {"vault__pin": "4321"}},
            {"order_by": ["phone"]},
        ]
        for arguments in probes:
            with self.subTest(arguments):
                self.assertTrue(self.call("list_shop_contact", arguments, self.boss_token)["result"]["isError"])

    def test_superuser_cannot_write(self):
        attempts = {
            "create_shop_contact": {"data": {"name": "new"}},
            "update_shop_contact": {"id": self.contact.pk, "data": {"name": "changed"}},
            "delete_shop_contact": {"id": self.contact.pk},
            "bulk_crm_contact": {"operation": "delete", "items": [self.inactive.pk]},
        }
        for name, arguments in attempts.items():
            with self.subTest(name):
                self.assertIn("error", self.call(name, arguments, self.boss_token))
        self.assertEqual(list(Contact.objects.values_list("name", flat=True)), ["Ann"])
        self.assertEqual(CrmContact.objects.count(), 2)


class ConfigurationErrorTests(TestCase):
    def expose(self, models, admin_class):
        site = AdminSite(name="probe")
        site.register(Contact, admin_class)
        with override_settings(MCP_ACCESS_MODELS=models):
            expose_configured_models(site)

    def test_unknown_field_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self.expose({"shop.Contact": {"exclude": ["no_such_field"]}}, admin.ModelAdmin)

    def test_dynamic_field_layout_needs_explicit_fields(self):
        class DynamicAdmin(admin.ModelAdmin):
            def get_fields(self, request, obj=None):
                return ["name"]

        with self.assertRaises(ImproperlyConfigured):
            self.expose({"shop.Contact": {}}, DynamicAdmin)

    def test_admin_of_class_without_primary_key_is_skipped(self):
        stand_in = type("Config", (), {"_meta": type("Meta", (), {})()})
        site = AdminSite(name="constance")
        site._registry[stand_in] = admin_instance = type("StandInAdmin", (), {})()
        with override_settings(MCP_ACCESS_MODELS={}):
            expose_configured_models(site)
        self.assertFalse(hasattr(admin_instance, "mcp_fields"))

    def test_model_without_admin_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured), override_settings(MCP_ACCESS_MODELS={"shop.Vault": {}}):
            expose_configured_models(AdminSite(name="empty"))


class BridgeTests(LiveServerTestCase):
    def setUp(self):
        user = User.objects.create_user("dan", password="x", is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename="view_order"))
        self.token = MCPToken.objects.create(user=user, name="t").get_plaintext_token()
        self.url = f"{self.live_server_url}/mcp/"

    def run_bridge(self, *messages, url=None, token=None):
        stdin = io.StringIO("".join(json.dumps(message) + "\n" for message in messages))
        stdout = io.StringIO()
        bridge.serve(stdin, stdout, url or self.url, token or self.token)
        return [json.loads(line) for line in stdout.getvalue().splitlines()]

    def test_forwards_requests_with_token_and_skips_notifications(self):
        replies = self.run_bridge(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        self.assertEqual([reply["id"] for reply in replies], [1, 2])
        self.assertIn("list_order", {tool["name"] for tool in replies[1]["result"]["tools"]})

    def test_rejected_token_becomes_json_rpc_error(self):
        (reply,) = self.run_bridge({"jsonrpc": "2.0", "id": 7, "method": "ping"}, token="mcp_bad.bad")
        self.assertEqual(reply["id"], 7)
        self.assertIn("token rejected", reply["error"]["message"])

    def test_unreachable_server_becomes_json_rpc_error_without_token(self):
        (reply,) = self.run_bridge({"jsonrpc": "2.0", "id": 3, "method": "ping"}, url="http://127.0.0.1:9/mcp/")
        self.assertIn("unreachable", reply["error"]["message"])
        self.assertNotIn(self.token, json.dumps(reply))
