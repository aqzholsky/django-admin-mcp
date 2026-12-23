# MCP только для чтения поверх форка django-admin-mcp

@AGENTS.md

`AGENTS.md` принадлежит исходному репозиторию и описывает ядро. Этот файл описывает нашу надстройку.

## Цель

Сотрудник подключает MCP-клиент под своей учётной записью Django admin и видит только то, что может читать в админке.

Требования заказчика:

1. У каждого пользователя свой токен, либо вход под логином Django admin.
2. Доступны только таблицы, которые пользователь может читать.
3. MCP работает только на чтение.
4. Основа: форк `django-admin-mcp`, поверх него наш код.

## Исходный проект

- Репозиторий: https://github.com/7tg/django-admin-mcp, лицензия MIT. Файл `LICENSE` с копирайтом автора в форке сохраняем.
- Проверено на теге `v0.12.0`. Python 3.10+, Django 3.2+, Pydantic 2.7+.
- Наши тесты запускались на Python 3.13 и Django 6.1. Другие версии не проверялись.

## Раскладка

- `django_admin_mcp/`: ядро из форка. Меняем как можно меньше, чтобы легко забирать обновления.
- `mcp_access/`: наш код.
  - `views.py`: `mcp_readonly` (эндпоинт `/mcp/`) и `my_token` (страница `/admin/mcp-token/`).
  - `admin.py`: базовый класс `MCPReadableAdmin`, скрытие хеша пароля и таблицы токенов.
  - `registry.py` и `apps.py`: открытие моделей по настройке `MCP_ACCESS_MODELS`, без правки их admin-классов.
  - `tests.py`: тесты требований.
- `demo/`: маленький Django-проект для тестов и ручной проверки. В пакет не входит.

## Как это работает

1. `authenticate_token` из ядра проверяет `Authorization: Bearer mcp_<key>.<secret>`. Дополнительно требуем `is_active` и `is_staff`.
2. Создаётся `HttpRequest`, где `user` это настоящий пользователь токена. Поэтому действуют его `has_view_permission` и `get_queryset`, права проверяются на каждом запросе.
3. `tools/list` и `tools/call` пропускают только операции из `READ_OPERATIONS`: find, list, get, describe, related, history, autocomplete.

## Правила, которые нельзя нарушать

- Запрет записи держится на белом списке `READ_OPERATIONS`. Новую операцию добавлять, только убедившись, что её обработчик ничего не меняет.
- Не подключать `django_admin_mcp.urls`: там эндпоинт с записью.
- `actions` и `action` не добавлять: admin action выполняет произвольный код.
- Токен показывается один раз, в базе лежит только хеш. В логи и URL токен не писать.
- Не давать сотрудникам права на модель `MCPToken`: страница токена работает без них.

## Что выяснили о ядре v0.12.0

- `TokenUser` в `models.py` берёт права токена и пересекает их с правами пользователя. Токен без назначенных прав не видит ничего. Поэтому `TokenUser` мы не используем.
- `TokenUser.is_superuser` всегда `False`, из-за чего `get_queryset` с проверкой на суперпользователя вёл бы себя не как в админке.
- `related_*` отдавал хеш пароля через связь на `User`, если у вызывающего есть право просмотра пользователей. Закрыто через `UserAdmin.mcp_exclude_fields = ["password"]`. Атрибут задан на классе: вариант через `admin.site._registry` зависел от порядка `INSTALLED_APPS` и не срабатывал. Если админка пользователей не наследует `UserAdmin`, поле нужно скрыть в ней самой.
- Скрытые поля нельзя подобрать через `filters` и `order_by`: ядро их отклоняет, на это есть тест.
- Имена инструментов строятся из имени модели без приложения. Из двух моделей `Order` в MCP попадёт одна. Исправлено правкой ядра, см. ниже.
- Ядро скрывает поля только по `mcp_fields`/`fields` и `mcp_exclude_fields`/`exclude`. `fieldsets`, `get_fields()` и `get_exclude()` не учитываются, а нередактируемые поля отдаются (upstream issue #117). Поле, спрятанное в админке через `fieldsets`, без нашего `registry.py` ушло бы в MCP.
- Поля, которые расшифровываются в `from_db_value`, ядро отдаёт открытым текстом. Их классы перечисляем в `MCP_ACCESS_HIDDEN_FIELD_CLASSES`.
- Поиск идёт по `search_fields` админки. Если поле из `search_fields` скрыто, поиском можно проверить, есть ли значение. В админке эта возможность та же.
- Модель видна напрямую, только если её админка использует миксин и `mcp_expose = True`. Но через связи отдаются и модели с обычной админкой.
- Срок токена по умолчанию 90 дней.
- Токен в URL ядро поддерживает через `MCP_ALLOW_URL_TOKEN`. Не используем: такой токен попадает в логи.

`mcp_access` импортирует внутренние функции ядра, поэтому после обновления из upstream прогонять тесты:
`handlers.base.attach_messages_storage`, `tools.call_tool`, `tools.get_tools`, `views.authenticate_token`, `models.MCPToken`, `admin.MCPTokenAdmin`.

## Правка ядра: `MCP_PREFIX_COLLIDING_MODELS`

Согласовано 23.12.2026. При `MCP_PREFIX_COLLIDING_MODELS = True` все модели с совпадающим `model_name` получают ключ `<app_label>_<model_name>`, включая первую: `list_shop_contact`, `list_crm_contact`, а `list_contact` нет. Имя не зависит от порядка импорта admin-модулей. По умолчанию настройка выключена, поэтому upstream-тест `test_collision_with_different_model_warns_and_keeps_first` не менялся.

Изменены `mixin.py` (`register_model_tools`, `_ambiguous_model_names`), `handlers/base.py` (`prefixed_registry_key`, `get_tool_model_name`, поиск в `resolve_registered_admin`), `tools/registry.py` (имена инструментов). Тесты в `tests/mixin/test_mixin.py::TestPrefixCollidingModels`.

Не сделано: `describe_*` в `related_model` по-прежнему отдаёт имя без приложения.

## Открытие моделей через настройки

```python
INSTALLED_APPS = [..., "django.contrib.admin", ..., "django_admin_mcp", "mcp_access"]  # mcp_access после admin
MCP_ACCESS_MODELS = {"app_label.Model": {"exclude": ["field"]}, ...}  # или {"fields": [...]} для админки с get_fields()
MCP_ACCESS_HIDDEN_FIELD_CLASSES = ["path.to.EncryptedField"]
```

`mcp_access.apps.MCPAccessConfig.ready()` для каждой модели из списка:
- берёт её админку из `admin.site._registry` и регистрирует в ядре;
- ставит `mcp_fields` как в админке: `fieldsets` или `fields`, иначе редактируемые поля и `readonly_fields`, плюс `list_display` и первичный ключ;
- вычитает `exclude`, `mcp_exclude_fields` класса и поля классов из `MCP_ACCESS_HIDDEN_FIELD_CLASSES`;
- падает с `ImproperlyConfigured`, если поле не существует, у модели нет админки или админка переопределяет `get_fields`/`get_fieldsets`/`get_exclude` без явного `fields`.

Всем остальным админкам ставит `mcp_fields = [pk]`: через `related_*` и `include_related` от них уходит только id. Админки на `MCPReadableAdmin` это не задевает.

## Команды

```bash
pip install -e ".[dev]"
python demo/manage.py test mcp_access   # наши тесты
pytest                                  # тесты ядра
```

Если в окружении задан `DJANGO_SETTINGS_MODULE` (например, от другого проекта), обе команды падают с `No module named ...`: `manage.py` берёт его через `setdefault`, а pytest-django ставит переменную окружения выше `pyproject.toml`. Запускать так: `env -u DJANGO_SETTINGS_MODULE -u PYTHONPATH pytest`.

```bash

python demo/manage.py migrate
python demo/manage.py createsuperuser
python demo/manage.py runserver         # затем /admin/mcp-token/
```

## Задачи

1. Внести `mcp_access` в сборку пакета, правки `pyproject.toml`:
   - в `[tool.setuptools]` добавить в `exclude` значения `"demo"` и `"demo.*"`;
   - в `[tool.setuptools.package-data]` добавить `mcp_access = ["templates/mcp_access/*.html"]`.
2. Подключить пакет к рабочему проекту: `INSTALLED_APPS`, адреса как в `demo/config/urls.py`, `MCPReadableAdmin` у нужных моделей.
3. Просмотреть модели рабочего проекта, включая связанные, и скрыть секреты и персональные данные через `mcp_exclude_fields`.
4. Решить, нужен ли журнал запросов: кто, какой инструмент, когда.
5. Если нужен вход по логину из веб-версии Claude, добавить OAuth, например через `django-oauth-toolkit`. Меняется только способ определить пользователя, проверка прав остаётся. Не начато, требования клиента к OAuth не проверены.

## Сборка

- `pip wheel --no-deps -w dist .` даёт wheel с `django_admin_mcp` и `mcp_access` (с шаблоном), без `demo/`. Проверено 23.12.2026.
- В wheel попадают и `docs/media/*.py`: upstream-конфиг `find` подхватывает `docs` как namespace-пакет. Так было и в v0.12.0, не исправлено.
- `mcp_access/tests.py` тоже попадает в wheel. Импортирует `shop.models` из demo, поэтому в рабочем проекте `manage.py test mcp_access` не запустится.

## Открытые вопросы к заказчику

- Сотрудники подключаются и из Claude Code, и из веб-версии (ответ 23.12.2026), поэтому задача 5 нужна.
- Подключение к рабочему проекту и его настройки описаны в самом проекте, не здесь: форк публичный.

## Claude Desktop behind a VPN: stdio bridge

- Claude Desktop custom connectors call the MCP server from Anthropic's cloud, not from the
  employee's machine (support.claude.com, "Get started with custom connectors using remote MCP").
  A VPN-only server is unreachable that way. Claude Code calls from the employee's machine.
- `mcp_access/bridge.py` is a stdlib-only stdio MCP server run by Claude Desktop from
  `claude_desktop_config.json`. It POSTs each JSON-RPC line to `MCP_ACCESS_URL` with
  `MCP_ACCESS_TOKEN` and writes the reply to stdout. Notifications (no `id`) get no reply.
- The host project serves the file with
  `path("admin/mcp-token/mcp_bridge.py", admin.site.admin_view(bridge_script), name="mcp_bridge_script")`;
  the token page then links it and prints a ready `mcpServers` block.
- The bridge refuses plain `http://` except for loopback hosts (local dev).
- Not covered: storing the token in Keychain / Credential Manager instead of the config file.
