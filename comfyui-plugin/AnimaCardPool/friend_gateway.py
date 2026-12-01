# -*- coding: utf-8 -*-
"""Anima 朋友独立隔离网关（独立监听端口，默认 :8199）。

安全与隔离边界：
1. 仅暴露严格白名单的手机端访客路由，ComfyUI 桌面后台（/、/prompt、/history、/api/* 等）完全不存在；
2. 强制锁定在 guest 空间（pool_id = 2），无法读取或操作主人的抽卡池（pool_id = 1）与配置；
3. 彻底不注册本地 ANIMA12 图库路由（/anima-mobile/api/gallery*、/anima-mobile/thumb*）；
4. /view 与 /anima-mobile/download 强制执行图片白名单校验，仅允许访问朋友卡池内卡片及 Friends 输出目录；
5. Wardrobe V6 / LoRA 配方仅开放只读查询，禁止修改主人收藏、预设皮肤与配方；
6. 支持在 user/default/anima_friend_config.json 中配置访问口令（可选，热生效，免重启）。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import urllib.parse
from typing import Any

import aiohttp
from aiohttp import web

from .nodes import get_user_default_dir, resolve_safe_image_path

logger = logging.getLogger(__name__)

_COOKIE_NAME = "anima_guest_auth"
_DEFAULT_FRIEND_CONFIG: dict[str, Any] = {
    "enabled": True,
    "host": "0.0.0.0",
    "port": 8199,
    "passcode": "",
    "max_draw_count": 8,
}

_LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover" />
<title>Anima 访客入口验证</title>
<style>
  :root { color-scheme: dark light; }
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    padding: 24px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #0f1218; color: #eef2f8;
  }
  @media (prefers-color-scheme: light) {
    body { background: #f4f6fb; color: #161b26; }
    .card { background: #ffffff !important; border-color: rgba(15,23,42,0.08) !important; box-shadow: 0 12px 36px rgba(15,23,42,0.08) !important; }
    input { background: #f1f4f9 !important; color: #161b26 !important; border-color: rgba(15,23,42,0.14) !important; }
    .sub { color: #5b6578 !important; }
  }
  .card {
    width: 100%; max-width: 360px; padding: 28px 22px 24px; border-radius: 22px;
    background: #171c26; border: 1px solid rgba(255,255,255,0.08);
    box-shadow: 0 16px 40px rgba(0,0,0,0.42);
  }
  .badge {
    display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: 0.4px;
    padding: 4px 10px; border-radius: 999px; background: rgba(124,108,255,0.16); color: #9c92ff;
    margin-bottom: 12px;
  }
  h1 { margin: 0 0 6px; font-size: 21px; font-weight: 700; }
  .sub { margin: 0 0 20px; font-size: 13px; color: #96a0b5; line-height: 1.5; }
  input {
    width: 100%; height: 46px; padding: 0 14px; border-radius: 14px; font-size: 16px;
    border: 1px solid rgba(255,255,255,0.14); background: #0f131c; color: #eef2f8;
    outline: none;
  }
  input:focus { border-color: #7c6cff; }
  button {
    margin-top: 14px; width: 100%; height: 46px; border: 0; border-radius: 14px;
    font-size: 15px; font-weight: 600; color: #fff; cursor: pointer;
    background: linear-gradient(135deg, #7c6cff, #5a8bff);
  }
  button:active { opacity: 0.88; transform: scale(0.99); }
  .err { margin-top: 12px; font-size: 13px; color: #ff6b7a; min-height: 18px; text-align: center; }
</style>
</head>
<body>
  <form class="card" id="f">
    <div class="badge">ANIMA · 访客独立空间</div>
    <h1>请输入访问口令</h1>
    <p class="sub">当前为独立隔离的访客抽卡通道，验证通过后本机将自动记住登录状态。</p>
    <input id="pw" type="password" autocomplete="current-password" placeholder="输入访问口令" required autofocus />
    <button type="submit" id="btn">进入工作台</button>
    <div class="err" id="err"></div>
  </form>
<script>
  const f = document.getElementById("f");
  const pw = document.getElementById("pw");
  const err = document.getElementById("err");
  const btn = document.getElementById("btn");
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    btn.disabled = true;
    btn.textContent = "验证中...";
    try {
      const r = await fetch("/anima-guest/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ passcode: pw.value }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.success) {
        location.replace("/anima-mobile");
        return;
      }
      err.textContent = d.error || "口令错误，请重试";
    } catch (_) {
      err.textContent = "连接失败，请检查网络";
    } finally {
      btn.disabled = false;
      btn.textContent = "进入工作台";
    }
  });
</script>
</body>
</html>
"""


def get_friend_config_path() -> str:
    return os.path.join(get_user_default_dir(), "anima_friend_config.json")


def load_friend_config() -> dict[str, Any]:
    path = get_friend_config_path()
    cfg = dict(_DEFAULT_FRIEND_CONFIG)
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                cfg["enabled"] = bool(raw.get("enabled", True))
                cfg["host"] = str(raw.get("host") or "0.0.0.0").strip() or "0.0.0.0"
                try:
                    cfg["port"] = max(1024, min(65535, int(raw.get("port") or 8199)))
                except Exception:
                    cfg["port"] = 8199
                cfg["passcode"] = str(raw.get("passcode") or "").strip()
                try:
                    cfg["max_draw_count"] = max(1, min(16, int(raw.get("max_draw_count") or 8)))
                except Exception:
                    cfg["max_draw_count"] = 8
        except Exception:
            logger.warning("读取 anima_friend_config.json 失败，使用默认配置", exc_info=True)
    else:
        try:
            save_friend_config(cfg)
        except Exception:
            pass
    return cfg


def save_friend_config(cfg: dict[str, Any]) -> dict[str, Any]:
    clean = {
        "enabled": bool(cfg.get("enabled", True)),
        "host": str(cfg.get("host") or "0.0.0.0").strip() or "0.0.0.0",
        "port": max(1024, min(65535, int(cfg.get("port") or 8199))),
        "passcode": str(cfg.get("passcode") or "").strip(),
        "max_draw_count": max(1, min(16, int(cfg.get("max_draw_count") or 8))),
    }
    path = get_friend_config_path()
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return clean


class FriendGatewayServer:
    """运行在 ComfyUI 事件循环内的独立隔离端口网关（仅暴露 guest 空间）。"""

    def __init__(self, server_inst: Any, mgr: Any, comfy_port: int = 8188) -> None:
        self.server_inst = server_inst
        self.mgr = mgr
        self.comfy_port = int(comfy_port or 8188)
        self.cfg = load_friend_config()
        self.running = False
        self.last_error = ""
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._secret_salt = self._load_or_create_salt()

    def _load_or_create_salt(self) -> str:
        salt_path = os.path.join(get_user_default_dir(), ".anima_friend_salt")
        if os.path.isfile(salt_path):
            try:
                val = open(salt_path, "r", encoding="utf-8").read().strip()
                if len(val) >= 16:
                    return val
            except Exception:
                pass
        val = secrets.token_hex(24)
        try:
            with open(salt_path, "w", encoding="utf-8") as f:
                f.write(val)
        except Exception:
            pass
        return val

    def _compute_token(self, passcode: str) -> str:
        return hmac.new(
            self._secret_salt.encode("utf-8"),
            f"anima_guest:{passcode}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _is_authenticated(self, request: web.Request) -> bool:
        passcode = str(self.cfg.get("passcode") or "").strip()
        if not passcode:
            return True
        cookie_val = str(request.cookies.get(_COOKIE_NAME) or "")
        if not cookie_val:
            return False
        expected = self._compute_token(passcode)
        return hmac.compare_digest(cookie_val, expected)

    def reload_config(self) -> dict[str, Any]:
        self.cfg = load_friend_config()
        return self.cfg

    def update_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.cfg)
        if "passcode" in updates:
            merged["passcode"] = str(updates.get("passcode") or "").strip()
        if "max_draw_count" in updates:
            merged["max_draw_count"] = max(1, min(16, int(updates.get("max_draw_count") or 8)))
        if "enabled" in updates:
            merged["enabled"] = bool(updates.get("enabled"))
        if "port" in updates:
            merged["port"] = max(1024, min(65535, int(updates.get("port") or 8199)))
        self.cfg = save_friend_config(merged)
        return self.cfg

    def get_status(self, lan_ips: list[str], guest_card_count: int) -> dict[str, Any]:
        port = int(self.cfg.get("port") or 8199)
        urls = [f"http://{ip}:{port}/anima-mobile" for ip in (lan_ips or [])]
        return {
            "enabled": bool(self.cfg.get("enabled", True)),
            "running": bool(self.running),
            "port": port,
            "has_passcode": bool(str(self.cfg.get("passcode") or "").strip()),
            "max_draw_count": int(self.cfg.get("max_draw_count") or 8),
            "guest_card_count": int(guest_card_count),
            "guest_urls": urls,
            "last_error": self.last_error,
        }

    async def _proxy_local_readonly(
        self,
        request: web.Request,
        method: str = "GET",
        override_json: dict[str, Any] | None = None,
    ) -> web.StreamResponse:
        target = f"http://127.0.0.1:{self.comfy_port}{request.rel_url.path_qs}"
        timeout = aiohttp.ClientTimeout(total=20)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                kwargs: dict[str, Any] = {}
                if method == "POST":
                    if override_json is not None:
                        kwargs["json"] = override_json
                    else:
                        kwargs["data"] = await request.read()
                        if request.content_type:
                            kwargs["headers"] = {"Content-Type": request.content_type}
                async with session.request(method, target, **kwargs) as resp:
                    body = await resp.read()
                    headers: dict[str, str] = {}
                    ctype = resp.headers.get("Content-Type")
                    if ctype:
                        headers["Content-Type"] = ctype
                    cc = resp.headers.get("Cache-Control")
                    if cc:
                        headers["Cache-Control"] = cc
                    return web.Response(body=body, status=resp.status, headers=headers)
        except Exception as exc:
            logger.debug("FriendGateway proxy failed for %s: %s", target, exc)
            return web.json_response({"success": False, "error": "上游只读服务暂不可用"}, status=502)

    def build_app(self) -> web.Application:
        @web.middleware
        async def auth_middleware(request: web.Request, handler):
            path = request.path
            # 登录 / 退出接口放行
            if path in ("/anima-guest/login", "/anima-guest/logout"):
                return await handler(request)
            if not self._is_authenticated(request):
                if path in ("/", "/anima-mobile", "/anima-mobile/"):
                    return web.Response(
                        text=_LOGIN_HTML,
                        content_type="text/html",
                        headers={"Cache-Control": "no-store"},
                    )
                return web.json_response({"success": False, "error": "请先输入访问口令"}, status=401)
            return await handler(request)

        app = web.Application(middlewares=[auth_middleware])

        async def handle_login(request: web.Request) -> web.Response:
            body = await request.json() if request.can_read_body else {}
            pw = str((body or {}).get("passcode") or "").strip()
            expected_pw = str(self.cfg.get("passcode") or "").strip()
            if expected_pw and not hmac.compare_digest(pw, expected_pw):
                return web.json_response({"success": False, "error": "口令不正确"}, status=403)
            resp = web.json_response({"success": True})
            if expected_pw:
                resp.set_cookie(
                    _COOKIE_NAME,
                    self._compute_token(expected_pw),
                    max_age=30 * 24 * 3600,
                    httponly=True,
                    samesite="Lax",
                    path="/",
                )
            return resp

        async def handle_logout(_request: web.Request) -> web.Response:
            resp = web.json_response({"success": True})
            resp.del_cookie(_COOKIE_NAME, path="/")
            return resp

        async def handle_root(_request: web.Request) -> web.Response:
            raise web.HTTPFound("/anima-mobile")

        async def handle_index(_request: web.Request) -> web.Response:
            return await self.mgr.handle_mobile_index()

        async def handle_apk(_request: web.Request) -> web.Response:
            return await self.mgr.handle_mobile_apk()

        async def handle_ws(request: web.Request) -> web.WebSocketResponse:
            return await self.mgr.handle_ws(request, self.server_inst, space="guest")

        async def handle_state(request: web.Request) -> web.Response:
            return await self.mgr.handle_state(request, self.server_inst, space="guest")

        async def handle_config(request: web.Request) -> web.Response:
            return await self.mgr.handle_save_config(request, space="guest")

        async def handle_draw(request: web.Request) -> web.Response:
            max_cnt = int(self.cfg.get("max_draw_count") or 8)
            return await self.mgr.handle_draw(request, self.server_inst, space="guest", max_draw_count=max_cnt)

        async def handle_upscale(request: web.Request) -> web.Response:
            return await self.mgr.handle_upscale(request, self.server_inst, space="guest")

        async def handle_interrupt(request: web.Request) -> web.Response:
            return await self.mgr.handle_interrupt(request, self.server_inst, space="guest")

        async def handle_pool_op(request: web.Request) -> web.Response:
            return await self.mgr.handle_pool_op(request, self.server_inst, space="guest")

        async def handle_guest_view(request: web.Request) -> web.Response:
            filename = str(request.rel_url.query.get("filename") or "").strip()
            subfolder = str(request.rel_url.query.get("subfolder") or "").strip()
            file_type = str(request.rel_url.query.get("type") or "output").strip()
            if not self.mgr.is_image_allowed_for_guest(filename, subfolder, file_type):
                return web.Response(text="Forbidden", status=403)
            full_path = resolve_safe_image_path(filename, subfolder, file_type)
            if not full_path or not os.path.isfile(full_path):
                return web.Response(text="Not Found", status=404)
            ctype, _ = mimetypes.guess_type(full_path)
            return web.FileResponse(
                full_path,
                headers={
                    "Content-Type": ctype or "image/png",
                    "Cache-Control": "private, max-age=300",
                },
            )

        async def handle_guest_download(request: web.Request) -> web.Response:
            filename = str(request.rel_url.query.get("filename") or "").strip()
            subfolder = str(request.rel_url.query.get("subfolder") or "").strip()
            file_type = str(request.rel_url.query.get("type") or "temp").strip()
            if not self.mgr.is_image_allowed_for_guest(filename, subfolder, file_type):
                return web.Response(text="Forbidden", status=403)
            return await self.mgr.handle_download(request)

        async def handle_forbidden(_request: web.Request) -> web.Response:
            return web.json_response({"success": False, "error": "访客空间无权限访问该资源"}, status=403)

        async def handle_empty_favorites(_request: web.Request) -> web.Response:
            return web.json_response({"success": True, "favorites": []})

        async def handle_readonly_get(request: web.Request) -> web.StreamResponse:
            return await self._proxy_local_readonly(request, method="GET")

        async def handle_readonly_outfits(request: web.Request) -> web.StreamResponse:
            # 读取官方皮肤清单，同时剔除主人个人的启用状态，避免暴露主人偏好
            target = f"http://127.0.0.1:{self.comfy_port}{request.rel_url.path_qs}"
            timeout = aiohttp.ClientTimeout(total=15)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(target) as resp:
                        data = await resp.json()
                        if isinstance(data, dict):
                            data["enabled"] = {}
                        return web.json_response(data)
            except Exception:
                return web.json_response({"outfits": {}, "enabled": {}})

        async def handle_readonly_roll(request: web.Request) -> web.StreamResponse:
            body = await request.json() if request.can_read_body else {}
            if isinstance(body, dict):
                # 防止随机预览借用主人的角色收藏列表
                body = dict(body)
                body["role_fav_only"] = False
            else:
                body = {"role_fav_only": False}
            return await self._proxy_local_readonly(request, method="POST", override_json=body)

        # ── 认证与入口 ──
        app.router.add_post("/anima-guest/login", handle_login)
        app.router.add_post("/anima-guest/logout", handle_logout)
        app.router.add_get("/", handle_root)
        app.router.add_get("/anima-mobile", handle_index)
        app.router.add_get("/anima-mobile/", handle_index)
        app.router.add_get("/anima-mobile/AnimaCockpit.apk", handle_apk)

        # ── 访客空间核心 API（强制锁定 pool_id=2）──
        app.router.add_get("/anima-mobile/ws", handle_ws)
        app.router.add_get("/anima-mobile/api/state", handle_state)
        app.router.add_post("/anima-mobile/api/config", handle_config)
        app.router.add_post("/anima-mobile/api/draw", handle_draw)
        app.router.add_post("/anima-mobile/api/upscale", handle_upscale)
        app.router.add_post("/anima-mobile/api/interrupt", handle_interrupt)
        app.router.add_post("/anima-card-pool/pool_op", handle_pool_op)

        # ── 白名单图片读取与下载 ──
        app.router.add_get("/view", handle_guest_view)
        app.router.add_get("/anima-mobile/download", handle_guest_download)

        # ── 只读配方与角色词库（禁止任何写入/修改主人数据）──
        app.router.add_get("/anima-card-pool/lora_recipes", handle_readonly_get)
        app.router.add_post("/anima-card-pool/lora_recipes", handle_forbidden)
        app.router.add_get("/anima-wardrobe-v6/presets", handle_readonly_get)
        app.router.add_post("/anima-wardrobe-v6/presets/save", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/presets/delete", handle_forbidden)
        app.router.add_get("/anima-wardrobe-v6/pools", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/outfit-library", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/outfit-thumb/{tail:.*}", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/characters", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/roll-options", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/scenes", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/outfits", handle_readonly_outfits)
        app.router.add_get("/anima-wardrobe-v6/favorites", handle_empty_favorites)
        app.router.add_get("/anima-wardrobe-v6/works/favorites", handle_empty_favorites)
        app.router.add_get("/anima-wardrobe-v6/scenes/favorites", handle_empty_favorites)
        app.router.add_get("/anima-wardrobe-v6/thumb/{tail:.*}", handle_readonly_get)
        app.router.add_get("/anima-wardrobe-v6/scene-thumb/{tail:.*}", handle_readonly_get)
        app.router.add_post("/anima-wardrobe-v6/roll", handle_readonly_roll)

        # ── 显式拦截敏感与写入端点 ──
        app.router.add_route("*", "/anima-mobile/api/gallery", handle_forbidden)
        app.router.add_route("*", "/anima-mobile/api/gallery/{tail:.*}", handle_forbidden)
        app.router.add_route("*", "/anima-mobile/gallery", handle_forbidden)
        app.router.add_route("*", "/anima-mobile/gallery/", handle_forbidden)
        app.router.add_route("*", "/anima-mobile/thumb", handle_forbidden)
        app.router.add_route("*", "/anima-card-pool/pool_state", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/favorites/toggle", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/works/favorites/toggle", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/scenes/favorites/toggle", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfits/enable", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/enable", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/pool", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/override", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/scene-override", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/save", handle_forbidden)
        app.router.add_post("/anima-wardrobe-v6/outfit-library/delete", handle_forbidden)

        return app

    async def start(self) -> None:
        if not self.cfg.get("enabled", True):
            logger.info("[AnimaCardPool] 朋友隔离入口已在配置中关闭 (anima_friend_config.json)")
            return
        host = str(self.cfg.get("host") or "0.0.0.0")
        port = int(self.cfg.get("port") or 8199)
        if port == self.comfy_port:
            self.last_error = f"朋友端口 {port} 不能与 ComfyUI 主端口相同"
            logger.error("[AnimaCardPool] %s", self.last_error)
            return
        try:
            app = self.build_app()
            self._runner = web.AppRunner(app, access_log=None)
            await self._runner.setup()
            self._site = web.TCPSite(self._runner, host, port)
            await self._site.start()
            self.running = True
            self.last_error = ""
            pw_hint = "（已开启口令保护）" if self.cfg.get("passcode") else "（免口令，建议配合 EasyTier 私密网络）"
            print(f"[AnimaCardPool] 朋友独立隔离入口已启动: http://{host}:{port}/anima-mobile {pw_hint}")
        except Exception as exc:
            self.running = False
            self.last_error = str(exc)
            logger.error("[AnimaCardPool] 启动朋友隔离入口失败 (%s:%s): %s", host, port, exc)

    def schedule_start(self) -> None:
        loop = getattr(self.server_inst, "loop", None)
        if loop is None:
            return

        def _kick() -> None:
            try:
                asyncio.ensure_future(self.start(), loop=loop)
            except Exception:
                logger.debug("schedule_start failed", exc_info=True)

        try:
            loop.call_soon_threadsafe(_kick)
        except Exception:
            try:
                loop.call_soon(_kick)
            except Exception:
                logger.debug("call_soon failed", exc_info=True)
