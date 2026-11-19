#!/usr/bin/env python3
"""夹具框架：给「需要先造数据」的验证规则准备临时对象，跑完一定清理。

## 为什么必须造夹具

`create_*` / `delete_*` 这类写操作的验证天然需要数据：

- 删一条不存在的记录永远返回 404，规则「删了之后查不到」就成了**永真断言**——
  表现和好断言一模一样，直到真出事故（反向自检防的就是这个）；
- 建完不看结果，等于没验证。

所以夹具只做一件事：**造一个带唯一后缀的临时对象，跑完删掉**。
临时对象一律带 `zbfx` 前缀 + 时间戳：肉眼可辨、可按前缀批量清理。

## 四条铁律

1. **清理放 finally**：中途抛异常也要删；删不掉打印告警并以非 0 退出，
   让「造了没删」变成可见的失败，而不是悄悄留在库里；
2. **只造自己的对象**：绝不改已有数据，删除只删自己造的那一个 id；
3. **路径取自 catalog**：不手写接口路径——写死的路径一旦和 catalog 漂移，
   夹具就静默失效（这个仓库已经因为「动作改名」踩过一次）；
4. **不造真实基础设施**：K8s 集群、Linux 节点、Git 仓库这些不造假对象
   （假集群连不上、假节点没有 SSH），这些规则的「不可验证」是诚实的。
"""
from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))

PREFIX = "zbfx"


_seq = [0]


def suffix() -> str:
    """唯一后缀：秒 + 进程内自增序号。

    只用纳秒取模会撞车——同一秒内连跑两条规则、模 1000 又相同，
    就会撞上「角色名已存在」「邮箱已注册」这种假失败，掩盖真实结论。
    """
    _seq[0] += 1
    return f"{PREFIX}{int(time.time())}{_seq[0]:04d}"


class Recipe:
    """一个可临时创建/删除的实体。路径按 catalog 的动作名解析，不写死。"""

    def __init__(self, tool, create_action, delete_action, body_fn, id_keys,
                 delete_param="id", needs=()):
        self.tool = tool
        self.create_action = create_action
        self.delete_action = delete_action
        self.body_fn = body_fn
        self.id_keys = id_keys
        self.delete_param = delete_param
        # needs: [(工具名, 请求体字段)] —— 建对象前先从那个工具的列表里取一个真实 id，
        # 例如「建应用」必须挂在一个真实仓库上（repo_id 是外键）
        self.needs = tuple(needs)

    def body(self, tag: str, ctx: dict | None = None) -> dict:
        return self.body_fn(tag, ctx or {})

    def create_path(self, registry) -> str:
        a = registry[self.tool][self.create_action]
        return a.get("gw_path") or a["path"]

    def delete_path(self, registry) -> str:
        a = registry[self.tool][self.delete_action]
        return a.get("gw_path") or a["path"]

    def extract_id(self, data) -> int | None:
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            return None
        # 网关路由表用大写 ID（GORM 模型直接序列化），RBAC 用小写实体名
        for k in ("ID",) + tuple(self.id_keys):
            v = data.get(k)
            if isinstance(v, int) and v > 0:
                return int(v)
            if isinstance(v, str) and v.isdigit():
                return int(v)
        return None


RECIPES: dict[str, Recipe] = {
    "rbac_roles": Recipe("rbac_roles", "create_roles", "delete_one",
                         lambda t, ctx=None: {"role_name": t, "role_desc": "验证夹具，可删",
                                    "status": "0", "group_id": 1},
                         ("role_id", "id"), "role_id"),
    "rbac_functions": Recipe("rbac_functions", "create", "delete",
                             lambda t, ctx=None: {"func_name": t, "uri": f"/{t}", "method_type": "GET",
                                        "status": "0", "group_id": 1},
                             ("func_id", "id"), "func_id"),
    "rbac_components": Recipe("rbac_components", "create", "delete",
                              lambda t, ctx=None: {"component_name": t, "comp_desc": "验证夹具，可删",
                                         "group_id": 1},
                              ("component_id", "id"), "component_id"),
    "rbac_menus": Recipe("rbac_menus", "create", "delete",
                         lambda t, ctx=None: {"menu_name": t, "menu_key": t, "path": f"/{t}",
                                    "order_num": 0, "status": "0"},
                         ("menu_id", "id"), "menu_id"),
    "rbac_groups": Recipe("rbac_groups", "create", "delete",
                          lambda t, ctx=None: {"group_name": t, "status": "0", "description": "验证夹具，可删"},
                          ("group_id", "id"), "group_id"),
    "rbac_organizations": Recipe("rbac_organizations", "create", "delete",
                                 lambda t, ctx=None: {"org_name": t, "org_code": t,
                                            "org_type": 1, "order_num": 0},
                                 ("org_id", "id"), "org_id"),
    "rbac_positions": Recipe("rbac_positions", "create", "delete",
                             lambda t, ctx=None: {"position_name": t, "description": "验证夹具，可删"},
                             ("position_id", "id"), "position_id"),
    "rbac_jobs": Recipe("rbac_jobs", "create_jobs", "delete_one_2",
                        lambda t, ctx=None: {"job_name": t, "description": "验证夹具，可删"},
                        ("job_id", "id"), "job_id"),
    "rbac_users": Recipe("rbac_users", "create_users", "delete_one",
                         lambda t, ctx=None: {"username": t, "nickname": t, "email": f"{t}@example.com",
                                    "password": "Zb_fixture_123", "role_ids": []},
                         ("user_id", "id"), "user_id"),
    "cicd_languages": Recipe("cicd_languages", "create", "delete",
                             lambda t, ctx=None: {"name": t, "display_name": t, "status": "active"},
                             ("id", "language_id")),
    "cicd_environments": Recipe("cicd_environments", "create", "delete",
                                lambda t, ctx=None: {"name": t, "description": "验证夹具，可删",
                                           "type": "test", "status": "active"},
                                ("id", "environment_id")),
    "cicd_image_registries": Recipe("cicd_image_registries", "create", "delete",
                                    lambda t, ctx=None: {"name": t, "url": f"http://127.0.0.1:5000/{t}",
                                               "description": "验证夹具，可删"},
                                    ("id",)),
    "cicd_param_templates": Recipe("cicd_param_templates", "create", "delete",
                                   lambda t, ctx=None: {"name": t, "kind": "build",
                                              "description": "验证夹具，可删", "items": []},
                                   ("id",)),
    "cicd_templates_build": Recipe("cicd_templates", "create_build", "delete_one",
                                   lambda t, ctx=None: {"name": t, "language": "go",
                                              "dockerfile": "FROM alpine:3.19",
                                              "pipeline": "stage('build') { sh 'echo hi' }"},
                                   ("id",)),
    "cicd_templates_deployment": Recipe(
        "cicd_templates", "create_deployment", "delete_one_3",
        lambda t, ctx=None: {"name": t, "template_type": "k8s",
                   "content": ("apiVersion: apps/v1\nkind: Deployment\nmetadata:\n"
                               f"  name: {t}\nspec:\n  replicas: 1\n"
                               "  selector:\n    matchLabels:\n      app: " + t + "\n"
                               "  template:\n    metadata:\n      labels:\n        app: " + t + "\n"
                               "    spec:\n      containers:\n      - name: c\n"
                               "        image: nginx:alpine\n")},
        ("id",)),
    "cicd_repos": Recipe("cicd_repos", "create", "delete",
                         lambda t, ctx=None: {"c_name": t, "e_name": t,
                                              "repo_url": f"http://127.0.0.1:4198/zbfx/{t}.git",
                                              "repo_ssh_url": f"git@127.0.0.1:zbfx/{t}.git",
                                              "repo_language": "go",
                                              "repo_desc": "验证夹具，可删"},
                         ("id",)),
    "cicd_vendors": Recipe("cicd_vendors", "create", "delete",
                           lambda t, ctx=None: {"name": t, "display_name": t,
                                                "provider": "zbfx-" + t[:12],
                                                "region": "cn-test",
                                                "description": "验证夹具，可删"},
                           ("id",)),
    "cicd_git_servers": Recipe("cicd_git_servers", "create_git-servers", "delete",
                               lambda t, ctx=None: {"name": t, "deploy_type": "cloud",
                                                    "platform": "gitlab",
                                                    "api_url": "http://127.0.0.1:4198/api/v4",
                                                    "web_url": "http://127.0.0.1:4198",
                                                    "username": "zbfx", "token": "zbfx-dummy"},
                               ("id",)),
    "cicd_linux_machines": Recipe("cicd_linux_machines", "create_linux-machines", "delete",
                                  lambda t, ctx=None: {"name": t, "host": "127.0.0.1",
                                                       "port": 22, "username": "zbfx",
                                                       "auth_type": "password",
                                                       "password": "zbfx-dummy",
                                                       "description": "验证夹具，可删",
                                                       "is_active": False},
                                  ("id",)),
    # 建应用必须挂真实仓库（repo_id 外键）：needs 会先从 cicd_repos 列表取一个
    "cicd_applications": Recipe("cicd_applications", "create_applications", "delete_one_2",
                                lambda t, ctx=None: {"repo_id": ctx.get("repo_id"),
                                                     "c_name": t, "e_name": t,
                                                     "listen_port": 18080,
                                                     "description": "验证夹具，可删"},
                                ("id",), needs=(("cicd_repos", "repo_id"),)),
    "rbac_user_organizations": Recipe("rbac_user_organizations", "create", "delete",
                                      lambda t, ctx=None: {"user_id": ctx.get("user_id"),
                                                           "org_id": ctx.get("org_id"),
                                                           "position_id": ctx.get("position_id")},
                                      ("user_org_id", "id"), "user_org_id",
                                      needs=(("rbac_users", "user_id"),
                                             ("rbac_organizations", "org_id"),
                                             ("rbac_positions", "position_id"))),
    "gateway_routes": Recipe("gateway_admin", "create_routes", "delete_one",
                             lambda t, ctx=None: {"prefix": f"/{t}", "target": "http://127.0.0.1:4123",
                                        "rewrite": "/api", "description": "验证夹具，可删",
                                        "enabled": True},
                             ("id",)),
    "gateway_whitelists": Recipe("gateway_admin", "create_whitelists", "delete_one_2",
                                 lambda t, ctx=None: {"path": f"/{t}", "method": "GET",
                                            "description": "验证夹具，可删"},
                                 ("id",)),
}

TOOL_RECIPE = {k: k for k in RECIPES if k in (
    "rbac_roles", "rbac_functions", "rbac_components", "rbac_menus", "rbac_groups",
    "rbac_organizations", "rbac_positions", "rbac_jobs", "rbac_users",
    "cicd_languages", "cicd_environments", "cicd_image_registries", "cicd_param_templates",
    "cicd_repos", "cicd_vendors", "cicd_git_servers", "cicd_linux_machines", "cicd_applications")}

# 绑定类动作：(父实体, 子实体, 请求体数组字段, 子实体 id 字段)
BINDINGS = {
    ("rbac_roles", "create_components"): ("rbac_roles", "rbac_components", "component_ids", "component_id"),
    ("rbac_roles", "create_functions"): ("rbac_roles", "rbac_functions", "function_ids", "func_id"),
    ("rbac_roles", "create_menus"): ("rbac_roles", "rbac_menus", "menu_ids", "menu_id"),
    ("rbac_roles", "create_users"): ("rbac_roles", "rbac_users", "user_ids", "user_id"),
    ("rbac_roles", "delete_components"): ("rbac_roles", "rbac_components", "component_ids", "component_id"),
    ("rbac_roles", "delete_functions"): ("rbac_roles", "rbac_functions", "function_ids", "func_id"),
    ("rbac_roles", "delete_menus"): ("rbac_roles", "rbac_menus", "menu_ids", "menu_id"),
    ("rbac_roles", "delete_users"): ("rbac_roles", "rbac_users", "user_ids", "user_id"),
    ("cicd_templates", "create_one"): ("cicd_templates_build", "cicd_repos", "repo_ids", "repo_id"),
    ("cicd_templates", "delete_one_2"): ("cicd_templates_build", "cicd_repos", "repo_ids", "repo_id"),
    ("cicd_templates", "create_one_2"): ("cicd_templates_deployment", "cicd_repos", "repo_ids", "repo_id"),
    ("cicd_templates", "delete_one_4"): ("cicd_templates_deployment", "cicd_repos", "repo_ids", "repo_id"),
    ("rbac_jobs", "create_one"): ("rbac_jobs", "rbac_users", "user_ids", "user_id"),
    ("rbac_jobs", "delete_one"): ("rbac_jobs", "rbac_users", "user_ids", "user_id"),
    ("rbac_users", "create_roles"): ("rbac_users", "rbac_roles", "role_ids", "role_id"),
    ("rbac_users", "delete_roles"): ("rbac_users", "rbac_roles", "role_ids", "role_id"),
}


def recipe_for(tool: str, action: str) -> Recipe | None:
    if tool == "cicd_templates":
        if action in ("create_build", "delete_one", "create_one", "delete_one_2"):
            return RECIPES["cicd_templates_build"]
        if action in ("create_deployment", "delete_one_3", "create_one_2", "delete_one_4"):
            return RECIPES["cicd_templates_deployment"]
        return None
    if tool == "gateway_admin":
        if action in ("create_routes", "delete_one"):
            return RECIPES["gateway_routes"]
        if action in ("create_whitelists", "delete_one_2"):
            return RECIPES["gateway_whitelists"]
        return None
    if tool == "rbac_user_organizations":
        return RECIPES["rbac_user_organizations"]
    if tool == "cicd_applications":
        # 只有「建应用」和「删应用」落在应用实体上；模板/复制/部署配置另算
        return RECIPES["cicd_applications"] if action in ("create_applications", "delete_one_2") else None
    name = TOOL_RECIPE.get(tool)
    return RECIPES[name] if name else None


def create(client, registry, recipe: Recipe, tag: str, ctx: dict | None = None):
    path = recipe.create_path(registry)
    r = client.call("POST", path, params={}, query={}, body=recipe.body(tag, ctx))
    return r, recipe.extract_id((r.get("body") or {}).get("data"))


def cleanup(client, registry, recipe: Recipe, oid: int | None, verbose=True) -> bool:
    if oid is None:
        return True
    try:
        path = recipe.delete_path(registry).replace("{" + recipe.delete_param + "}", str(oid))
        r = client.call("DELETE", path, params={}, query={}, body=None)
        code = r.get("http_status")
        body = r.get("body") or {}
        # CICD 服务删不存在的东西会返回 HTTP 200 + body.code=404；
        # 对清理来说「对象已经不在了」就是成功，不能算残留
        gone = code == 404 or body.get("code") == 404
        ok = gone or (code in (200, 204) and body.get("code", 200) in (200, 204))
        if not ok and verbose:
            print(f"   ⚠️ 清理失败 {path} → HTTP {code} "
                  f"{json.dumps(body, ensure_ascii=False)[:120]}")
        return ok
    except Exception as e:                                        # noqa: BLE001
        if verbose:
            print(f"   ⚠️ 清理异常 id={oid}: {e}")
        return False
