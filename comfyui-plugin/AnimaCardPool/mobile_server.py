# -*- coding: utf-8 -*-
"""Anima 手机驾驶舱集成服务端（直接挂载在 ComfyUI 主端口 :8188/anima-mobile）。

核心能力：
1. 提供触屏 H5 驾驶舱页面（/anima-mobile）与局域网访问检测；
2. 与桌面端共用服务端卡池（anima_pool_state.json）及 LoRA 配方（anima_lora_recipes.json）；
3. 直接将手机配置组装为 Stage 1（批量抽卡）与 Stage 2（逐张 4K 放大）Prompt 写入 ComfyUI 队列；
4. 非侵入式镜像 PromptServer 的进度、节点状态、4K 成品回写与二进制采样预览帧到 /anima-mobile/ws；
5. 提供带 Content-Disposition: attachment 的原图/4K 成品直下载接口（/anima-mobile/download）。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import mimetypes
import os
import random
import socket
import struct
import time
import urllib.parse
import uuid
from datetime import datetime
from typing import Any

from aiohttp import web

from .gallery_api import register_gallery_routes
from .nodes import (
    append_shared_pool_cards,
    attach_shared_pool_saved_original,
    attach_shared_pool_upscaled_image,
    get_user_default_dir,
    load_shared_pool_cards,
    resolve_card_image,
    resolve_safe_image_path,
    save_original_to_output,
    save_shared_pool_cards,
)

logger = logging.getLogger(__name__)

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
_TEMPLATE_PATH = os.path.join(_PKG_DIR, "mobile_templates.json")
_MOBILE_HTML_PATH = os.path.join(_PKG_DIR, "mobile", "index.html")

FRAME_RATIOS: dict[str, dict[str, Any]] = {
    "9:20": {"full": "9:20 (Mobile Wallpaper)", "w": 720, "h": 1600, "desc": "手机竖屏壁纸 1080×2400"},
    "9:16": {"full": "9:16 (Portrait Widescreen)", "w": 720, "h": 1280, "desc": "竖屏 9:16"},
    "3:4": {"full": "3:4 (Portrait Standard)", "w": 864, "h": 1152, "desc": "标准竖屏 3:4"},
    "1:1": {"full": "1:1 (Square)", "w": 1024, "h": 1024, "desc": "方图 1:1"},
    "4:3": {"full": "4:3 (Standard)", "w": 1152, "h": 864, "desc": "标准横屏 4:3"},
    "16:9": {"full": "16:9 (Widescreen)", "w": 1280, "h": 720, "desc": "宽屏 16:9"},
    "20:9": {"full": "20:9 (Mobile Landscape)", "w": 1600, "h": 720, "desc": "手机横屏壁纸 2400×1080"},
}

_NODE_TITLE_MAP = {
    "1150": "抽取随机词",
    "1142": "挂载 LoRA",
    "1075": "处理触发词",
    "1035": "编码正向词",
    "1104": "一采生图",
    "1096": "VAE 解码",
    "1410": "卡片入池",
    "1420": "读取选中原图",
    "1422": "编码放大提示词",
    "1423": "还原随卡 LoRA",
    "1201": "4x 像素放大",
    "1202": "缩放定标 4K",
    "1203": "4K 分块重绘",
    "1204": "保存 4K 成品",
}


def get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
        finally:
            s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def get_listen_info() -> dict[str, Any]:
    listen = "127.0.0.1"
    port = 8188
    try:
        from comfy.cli_args import args as comfy_args  # type: ignore

        listen = str(getattr(comfy_args, "listen", "127.0.0.1") or "127.0.0.1")
        port = int(getattr(comfy_args, "port", 8188) or 8188)
    except Exception:
        pass
    ips = get_lan_ips()
    listen_enabled = listen not in ("127.0.0.1", "localhost", "::1")
    lan_urls = [f"http://{ip}:{port}/anima-mobile" for ip in ips]
    return {
        "listen": listen,
        "port": port,
        "listen_enabled": listen_enabled,
        "lan_urls": lan_urls,
        "local_url": f"http://127.0.0.1:{port}/anima-mobile",
    }


def load_mobile_templates() -> dict[str, Any]:
    with open(_TEMPLATE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def default_config_from_template(tpl: dict[str, Any]) -> dict[str, Any]:
    s1 = tpl["stage1"]
    n1116 = s1["1116"]["inputs"]
    n1150 = s1["1150"]["inputs"]
    n1142 = json.loads(s1["1142"]["inputs"]["categories_json"])
    n1310 = s1["1310"]["inputs"]
    return {
        "ratio_key": "9:16",
        "width": int(n1116.get("width", 720)),
        "height": int(n1116.get("height", 1280)),
        "draw_count": 2,
        "share_prompt": False,
        "use_card_lora": True,
        "auto_uncheck": True,
        "extra_prompt": str(n1310.get("text") or ""),
        "lora_categories": n1142,
        "wardrobe": {
            "preset_name": "",
            "nsfw_level": str(n1150.get("nsfw_level") or "suggestive"),
            "seed_mode": "randomize",
            "seed": int(n1150.get("seed") or 759374635),
            "tag_cap": str(n1150.get("tag_cap") or "自动"),
            "base_prob": float(n1150.get("base_prob") or 0.65),
            "outfit_style": str(n1150.get("outfit_style") or "随机"),
            "breast_size": str(n1150.get("breast_size") or "大胸"),
            "selected_roles": str(n1150.get("selected_roles") or ""),
            "role_works": str(n1150.get("role_works") or ""),
            "role_fav_only": bool(n1150.get("role_fav_only", True)),
            "role_pick": bool(n1150.get("role_pick", True)),
            "scene_pick": bool(n1150.get("scene_pick", False)),
            "disabled_sections": str(n1150.get("disabled_sections") or ""),
            "lock_fields": str(n1150.get("lock_fields") or ""),
            "weights_json": str(n1150.get("weights_json") or "{}"),
            "extra_body": str(n1150.get("extra_body") or ""),
            "dry_skin_filter": bool(n1150.get("dry_skin_filter", True)),
            "dry_skin_tags": str(n1150.get("dry_skin_tags") or ""),
            "pick_pool_mode": str(n1150.get("pick_pool_mode") or ""),
            "pick_pool_ids": str(n1150.get("pick_pool_ids") or ""),
        },
    }


def _get_xb_aspect_choices() -> list[str]:
    try:
        import nodes as comfy_nodes  # type: ignore

        cls = getattr(comfy_nodes, "NODE_CLASS_MAPPINGS", {}).get("XB_ImageParamsMaster")
        if cls is not None:
            info = cls.INPUT_TYPES()
            choices = info.get("required", {}).get("aspect_ratio", [[]])[0]
            if isinstance(choices, list):
                return list(choices)
    except Exception:
        pass
    return []


def enrich_cards_for_ui(cards: list[dict[str, Any]], include_missing: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in cards or []:
        c = dict(raw)
        full_path, disp_info, src_kind = resolve_card_image(c)
        alive = bool(full_path and os.path.isfile(full_path))
        if not alive and not include_missing:
            continue
        c["display_source"] = src_kind if alive else "missing"
        c["orig_alive"] = src_kind in ("temp", "saved_original")
        if alive and disp_info:
            c["display_image"] = disp_info
        out.append(c)
    return out


def _parse_binary_preview_payload(event: int, data: bytes | bytearray) -> bytes | None:
    raw = bytes(data or b"")
    if len(raw) < 4:
        return None
    if event == 1:  # PREVIEW_IMAGE: [4B type_num][image_bytes]
        return raw[4:]
    if event == 4:  # PREVIEW_IMAGE_WITH_METADATA: [4B meta_len][meta_json][image_bytes]
        meta_len = struct.unpack(">I", raw[:4])[0]
        offset = 4 + meta_len
        if offset < len(raw):
            return raw[offset:]
    return None


class AnimaMobileManager:
    def __init__(self) -> None:
        self.templates = load_mobile_templates()
        self.config_path = os.path.join(get_user_default_dir(), "anima_mobile_config.json")
        self.config = self._load_config()
        self.ws_clients: set[web.WebSocketResponse] = set()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.desktop_upscale_cards: dict[str, list[str]] = {}
        self.last_preview_bytes: bytes | None = None
        self.active_status: dict[str, Any] = {
            "running_prompt_id": None,
            "kind": None,
            "node_id": None,
            "node_title": "",
            "step": 0,
            "max_steps": 0,
            "queue_remaining": 0,
            "batch_index": 0,
            "batch_total": 0,
            "last_preview_ts": 0,
        }

    def _load_config(self) -> dict[str, Any]:
        base = default_config_from_template(self.templates)
        if os.path.isfile(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    merged = {**base, **loaded}
                    if isinstance(loaded.get("wardrobe"), dict):
                        merged["wardrobe"] = {**base["wardrobe"], **loaded["wardrobe"]}
                    return merged
            except Exception:
                pass
        return base

    def save_config(self) -> None:
        tmp = f"{self.config_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.config_path)

    def build_stage1_prompt(
        self,
        *,
        cfg: dict[str, Any],
        batch_size: int,
        sampler_seed: int,
        wardrobe_seed: int,
        override_prompt_text: str | None = None,
    ) -> dict[str, Any]:
        prompt = copy.deepcopy(self.templates["stage1"])

        rkey = str(cfg.get("ratio_key") or "9:16")
        rspec = FRAME_RATIOS.get(rkey, FRAME_RATIOS["9:16"])
        w = int(cfg.get("width") or rspec["w"])
        h = int(cfg.get("height") or rspec["h"])
        choices = _get_xb_aspect_choices()
        target_ratio = rspec["full"] if (not choices or rspec["full"] in choices) else "自定义"
        prompt["1116"]["inputs"]["aspect_ratio"] = target_ratio
        prompt["1116"]["inputs"]["width"] = w
        prompt["1116"]["inputs"]["height"] = h
        prompt["1116"]["inputs"]["batch_size"] = max(1, min(16, int(batch_size)))

        lora_cats = cfg.get("lora_categories") or default_config_from_template(self.templates)["lora_categories"]
        prompt["1142"]["inputs"]["categories_json"] = json.dumps(lora_cats, ensure_ascii=False)
        prompt["1075"]["inputs"]["orinalMessage"] = ""
        prompt["1075"]["inputs"]["trigger_groups"] = "[]"
        prompt["1075"]["inputs"]["toggle_trigger_words"] = {"__value__": []}

        prompt["1310"]["inputs"]["text"] = str(cfg.get("extra_prompt") or "")

        wcfg = cfg.get("wardrobe") or {}
        n1150_in = prompt["1150"]["inputs"]
        lv = str(wcfg.get("nsfw_level") or "suggestive")
        if lv == "nsfw":
            lv = "explicit"
        elif lv == "unrestricted":
            lv = "any"
        n1150_in["nsfw_level"] = lv
        n1150_in["seed"] = int(wardrobe_seed)
        n1150_in["tag_cap"] = str(wcfg.get("tag_cap") or "自动")
        n1150_in["base_prob"] = float(wcfg.get("base_prob", 0.65))
        n1150_in["outfit_style"] = str(wcfg.get("outfit_style") or "随机")
        n1150_in["breast_size"] = str(wcfg.get("breast_size") or "大胸")
        n1150_in["selected_roles"] = str(wcfg.get("selected_roles") or "")
        n1150_in["role_works"] = str(wcfg.get("role_works") or "")
        n1150_in["role_fav_only"] = bool(wcfg.get("role_fav_only", True))
        n1150_in["role_pick"] = bool(wcfg.get("role_pick", True))
        n1150_in["scene_pick"] = bool(wcfg.get("scene_pick", False))
        n1150_in["disabled_sections"] = str(wcfg.get("disabled_sections") or "")
        n1150_in["lock_fields"] = str(wcfg.get("lock_fields") or "")
        n1150_in["weights_json"] = str(wcfg.get("weights_json") or "{}")
        n1150_in["extra_body"] = str(wcfg.get("extra_body") or "")
        n1150_in["dry_skin_filter"] = bool(wcfg.get("dry_skin_filter", True))
        if wcfg.get("dry_skin_tags") is not None:
            n1150_in["dry_skin_tags"] = str(wcfg.get("dry_skin_tags") or "")
        n1150_in["pick_pool_mode"] = str(wcfg.get("pick_pool_mode") or "")
        n1150_in["pick_pool_ids"] = str(wcfg.get("pick_pool_ids") or "")

        if override_prompt_text is not None and str(override_prompt_text).strip():
            prompt["1004"]["inputs"]["text"] = str(override_prompt_text).strip()
            prompt.pop("1150", None)

        prompt["1104"]["inputs"]["seed"] = int(sampler_seed)
        return prompt

    def build_stage2_prompt(self, *, card: dict[str, Any], cfg: dict[str, Any], upscale_seed: int) -> dict[str, Any]:
        prompt = copy.deepcopy(self.templates["stage2"])

        card_payload = copy.deepcopy(card)
        card_payload["selected"] = True
        prompt["1420"]["inputs"]["pool_id"] = 1
        prompt["1420"]["inputs"]["auto_uncheck"] = bool(cfg.get("auto_uncheck", True))
        prompt["1420"]["inputs"]["use_card_lora"] = bool(cfg.get("use_card_lora", True))
        prompt["1420"]["inputs"]["cards_json"] = json.dumps({"cards": [card_payload]}, ensure_ascii=False)

        lora_cats = cfg.get("lora_categories") or default_config_from_template(self.templates)["lora_categories"]
        prompt["1142"]["inputs"]["categories_json"] = json.dumps(lora_cats, ensure_ascii=False)
        prompt["1075"]["inputs"]["orinalMessage"] = ""
        prompt["1075"]["inputs"]["trigger_groups"] = "[]"
        prompt["1075"]["inputs"]["toggle_trigger_words"] = {"__value__": []}

        prompt["1203"]["inputs"]["seed"] = int(upscale_seed)
        today = datetime.now().strftime("%Y-%m-%d")
        prompt["1204"]["inputs"]["filename_prefix"] = f"图片/Anima/ANIMA12/{today}/Anima_4K_%"
        return prompt

    async def broadcast_json(self, event: str, data: Any) -> None:
        if not self.ws_clients:
            return
        msg = json.dumps({"type": event, "data": data}, ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_str(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    async def broadcast_bytes(self, raw: bytes) -> None:
        if not raw:
            return
        self.last_preview_bytes = raw
        if not self.ws_clients:
            return
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_bytes(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    def _reset_active(self) -> None:
        self.active_status.update({
            "running_prompt_id": None,
            "node_id": None,
            "node_title": "",
            "step": 0,
            "max_steps": 0,
        })

    async def on_comfy_json(self, server_inst: Any, event: str, data: Any) -> None:
        if not isinstance(data, dict):
            return

        if event == "status":
            exec_info = (data.get("status") or {}).get("exec_info") or data.get("exec_info") or {}
            if "queue_remaining" in exec_info:
                self.active_status["queue_remaining"] = int(exec_info.get("queue_remaining") or 0)
                await self.broadcast_json("status", {
                    "queue_remaining": self.active_status["queue_remaining"],
                    "active": self.active_status,
                })

        elif event == "execution_start":
            pid = data.get("prompt_id")
            job = self.jobs.get(pid) or {"kind": "desktop", "index": 1, "total": 1}
            self.active_status.update({
                "running_prompt_id": pid,
                "kind": job.get("kind"),
                "batch_index": job.get("index", 1),
                "batch_total": job.get("total", 1),
                "step": 0,
                "max_steps": 0,
                "node_id": None,
                "node_title": "准备任务",
            })
            await self.broadcast_json("execution_start", {
                "prompt_id": pid,
                "job": job,
                "active": self.active_status,
            })

        elif event == "executing":
            pid = data.get("prompt_id")
            node_id = data.get("node")
            if node_id is None:
                if self.active_status.get("running_prompt_id"):
                    job = self.jobs.get(pid)
                    self._reset_active()
                    await self.broadcast_json("execution_done", {
                        "prompt_id": pid,
                        "job": job,
                        "active": self.active_status,
                    })
            else:
                if not self.active_status.get("running_prompt_id") and pid:
                    self.active_status["running_prompt_id"] = pid
                nid = str(node_id)
                self.active_status["node_id"] = nid
                self.active_status["node_title"] = _NODE_TITLE_MAP.get(nid, f"节点 #{nid}")
                await self.broadcast_json("executing", {
                    "prompt_id": pid,
                    "active": self.active_status,
                })

        elif event == "execution_success":
            pid = data.get("prompt_id")
            if self.active_status.get("running_prompt_id"):
                job = self.jobs.get(pid)
                self._reset_active()
                await self.broadcast_json("execution_done", {
                    "prompt_id": pid,
                    "job": job,
                    "active": self.active_status,
                })

        elif event == "progress":
            val = int(data.get("value") or 0)
            mx = int(data.get("max") or 0)
            self.active_status["step"] = val
            self.active_status["max_steps"] = mx
            await self.broadcast_json("progress", {
                "value": val,
                "max": mx,
                "node": data.get("node"),
                "active": self.active_status,
            })

        elif event == "executed":
            pid = data.get("prompt_id")
            node_id = str(data.get("node") or "")
            out = data.get("output") or {}
            imgs = out.get("images") or []
            job = self.jobs.get(pid)
            if job and job.get("kind") == "upscale" and node_id == "1204" and imgs:
                cid = str(job.get("card_id") or "")
                info = imgs[0]
                cards = attach_shared_pool_upscaled_image(
                    1, cid, info, auto_uncheck=bool(self.config.get("auto_uncheck", True))
                )
                server_inst.send_sync(
                    "anima-card-pool-sync",
                    {"pool_id": 1, "cards": cards, "source": "mobile_upscale"},
                )
                await self.broadcast_json("upscaled_done", {
                    "card_id": cid,
                    "image": info,
                    "cards": enrich_cards_for_ui(cards),
                })
            elif node_id == "1204" and imgs and pid and pid in self.desktop_upscale_cards:
                cids = self.desktop_upscale_cards.pop(pid, [])
                cards = load_shared_pool_cards(1)
                for c_idx, cid in enumerate(cids):
                    if c_idx < len(imgs):
                        cards = attach_shared_pool_upscaled_image(1, cid, imgs[c_idx], auto_uncheck=False)
                server_inst.send_sync(
                    "anima-card-pool-sync",
                    {"pool_id": 1, "cards": cards, "source": "desktop_upscale"},
                )
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)})

        elif event in ("execution_error", "execution_interrupted"):
            pid = data.get("prompt_id")
            self._reset_active()
            await self.broadcast_json("execution_error", {
                "prompt_id": pid,
                "error": data.get("exception_message") or ("已中断" if event == "execution_interrupted" else "执行出错"),
                "node_type": data.get("node_type") or "",
                "active": self.active_status,
            })

        elif event == "anima-card-pool-append":
            pool_id = int(data.get("pool_id") or 1)
            if pool_id == 1:
                cards = load_shared_pool_cards(1)
                await self.broadcast_json("pool_update", {
                    "cards": enrich_cards_for_ui(cards),
                    "added": data.get("items") or [],
                })

        elif event == "anima-card-pool-mark-upscaled":
            pool_id = int(data.get("pool_id") or 1)
            if pool_id == 1:
                running_pid = self.active_status.get("running_prompt_id")
                if running_pid and running_pid not in self.jobs:
                    self.desktop_upscale_cards[running_pid] = list(data.get("card_ids") or [])
                cards = load_shared_pool_cards(1)
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)})

        elif event == "anima-card-pool-sync":
            pool_id = int(data.get("pool_id") or 1)
            if pool_id == 1:
                cards = load_shared_pool_cards(1)
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)})

    async def on_comfy_bytes(self, event: int, data: bytes | bytearray) -> None:
        img_bytes = _parse_binary_preview_payload(event, data)
        if img_bytes:
            self.active_status["last_preview_ts"] = int(time.time() * 1000)
            await self.broadcast_bytes(img_bytes)


async def enqueue_comfy_prompt(server_inst: Any, prompt_graph: dict[str, Any], client_id: str) -> tuple[str, dict | None]:
    import execution  # type: ignore

    json_data = server_inst.trigger_on_prompt({"prompt": prompt_graph, "client_id": client_id})
    prompt = json_data["prompt"]
    prompt_id = str(uuid.uuid4())
    server_inst.node_replace_manager.apply_replacements(prompt)
    valid = await execution.validate_prompt(prompt_id, prompt, None)
    if not valid[0]:
        return "", {"error": valid[1], "node_errors": valid[3]}

    number = server_inst.number
    server_inst.number += 1
    extra_data = {"client_id": client_id, "create_time": int(time.time() * 1000)}
    server_inst.prompt_queue.put((number, prompt_id, prompt, extra_data, valid[2], {}))
    return prompt_id, None


def _install_ws_mirror(server_inst: Any, mgr: AnimaMobileManager) -> None:
    if getattr(server_inst, "_anima_mobile_mirror_installed", False):
        return
    server_inst._anima_mobile_mirror_installed = True

    orig_send_json = server_inst.send_json
    orig_send_bytes = server_inst.send_bytes

    async def wrapped_send_json(event, data, sid=None):
        await orig_send_json(event, data, sid=sid)
        try:
            await mgr.on_comfy_json(server_inst, event, data)
        except Exception:
            logger.debug("AnimaMobile mirror json failed", exc_info=True)

    async def wrapped_send_bytes(event, data, sid=None):
        await orig_send_bytes(event, data, sid=sid)
        try:
            await mgr.on_comfy_bytes(event, data)
        except Exception:
            logger.debug("AnimaMobile mirror bytes failed", exc_info=True)

    server_inst.send_json = wrapped_send_json
    server_inst.send_bytes = wrapped_send_bytes


def register_mobile_routes(server_inst: Any, routes: Any) -> AnimaMobileManager:
    mgr = AnimaMobileManager()
    _install_ws_mirror(server_inst, mgr)
    server_inst._anima_mobile_manager = mgr
    register_gallery_routes(routes)

    @routes.get("/anima-mobile")
    @routes.get("/anima-mobile/")
    @routes.get("/anima-mobile/gallery")
    @routes.get("/anima-mobile/gallery/")
    async def mobile_index(_request: web.Request) -> web.Response:
        if not os.path.isfile(_MOBILE_HTML_PATH):
            return web.Response(text="mobile/index.html not found", status=404)
        return web.FileResponse(_MOBILE_HTML_PATH, headers={"Cache-Control": "no-store"})

    @routes.get("/anima-mobile/AnimaCockpit.apk")
    async def mobile_apk(_request: web.Request) -> web.Response:
        apk_path = os.path.join(_PKG_DIR, "mobile", "AnimaCockpit.apk")
        if not os.path.isfile(apk_path):
            return web.Response(text="AnimaCockpit.apk not found", status=404)
        return web.FileResponse(
            apk_path,
            headers={
                "Content-Type": "application/vnd.android.package-archive",
                "Content-Disposition": 'attachment; filename="AnimaCockpit.apk"',
                "Cache-Control": "no-store",
            },
        )

    @routes.get("/anima-mobile/ws")
    async def mobile_ws(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        mgr.ws_clients.add(ws)
        try:
            mgr.active_status["queue_remaining"] = int(server_inst.prompt_queue.get_tasks_remaining())
            await ws.send_str(
                json.dumps(
                    {
                        "type": "init",
                        "data": {
                            "cards": enrich_cards_for_ui(load_shared_pool_cards(1)),
                            "active": mgr.active_status,
                        },
                    },
                    ensure_ascii=False,
                )
            )
            if mgr.last_preview_bytes and mgr.active_status.get("running_prompt_id"):
                await ws.send_bytes(mgr.last_preview_bytes)
            async for _ in ws:
                pass
        finally:
            mgr.ws_clients.discard(ws)
        return ws

    @routes.get("/anima-mobile/api/state")
    async def mobile_state(_request: web.Request) -> web.Response:
        listen_info = get_listen_info()
        mgr.active_status["queue_remaining"] = int(server_inst.prompt_queue.get_tasks_remaining())
        return web.json_response({
            "success": True,
            "config": mgr.config,
            "cards": enrich_cards_for_ui(load_shared_pool_cards(1)),
            "active": mgr.active_status,
            "ratios": FRAME_RATIOS,
            **listen_info,
        })

    @routes.post("/anima-mobile/api/config")
    async def mobile_save_config(request: web.Request) -> web.Response:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            mgr.config = body["config"]
            mgr.save_config()
        return web.json_response({"success": True, "config": mgr.config})

    @routes.post("/anima-mobile/api/draw")
    async def mobile_draw(request: web.Request) -> web.Response:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            mgr.config = body["config"]
            mgr.save_config()

        cfg = mgr.config
        draw_count = max(1, min(16, int(cfg.get("draw_count") or 1)))
        share_prompt = bool(cfg.get("share_prompt", False))
        override_prompt = body.get("override_prompt_text") if isinstance(body, dict) else None
        wcfg = cfg.get("wardrobe") or {}
        seed_mode = wcfg.get("seed_mode", "randomize")
        fixed_wardrobe_seed = int(wcfg.get("seed") or 759374635)

        rounds = 1 if share_prompt else draw_count
        per_batch = draw_count if share_prompt else 1
        queued: list[str] = []
        client_id = f"anima_mobile_{uuid.uuid4().hex[:8]}"

        for idx in range(rounds):
            sampler_seed = random.randint(1, 2**50 - 1)
            w_seed = (
                random.randint(1, 2**31 - 1)
                if (seed_mode == "randomize" and override_prompt is None)
                else fixed_wardrobe_seed
            )
            prompt_graph = mgr.build_stage1_prompt(
                cfg=cfg,
                batch_size=per_batch,
                sampler_seed=sampler_seed,
                wardrobe_seed=w_seed,
                override_prompt_text=override_prompt,
            )
            pid, err = await enqueue_comfy_prompt(server_inst, prompt_graph, client_id)
            if err is not None:
                return web.json_response({"success": False, **err}, status=400)
            queued.append(pid)
            mgr.jobs[pid] = {
                "kind": "draw",
                "index": idx + 1,
                "total": rounds,
                "batch_size": per_batch,
                "sampler_seed": sampler_seed,
                "wardrobe_seed": w_seed,
            }

        return web.json_response({
            "success": True,
            "prompt_ids": queued,
            "rounds": rounds,
            "per_batch": per_batch,
        })

    @routes.post("/anima-mobile/api/upscale")
    async def mobile_upscale(request: web.Request) -> web.Response:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            mgr.config = body["config"]
            mgr.save_config()

        cards = load_shared_pool_cards(1)
        req_ids = body.get("card_ids") if isinstance(body, dict) else None
        if isinstance(req_ids, list) and req_ids:
            id_set = set(req_ids)
            targets = [c for c in cards if c.get("id") in id_set]
        else:
            targets = [c for c in cards if c.get("selected")]

        if not targets:
            return web.json_response({"success": False, "error": "请先至少选择 1 张原图"}, status=400)

        missing = []
        for c in targets:
            p, _info, _src = resolve_card_image(c)
            if not p or not os.path.isfile(p):
                missing.append(c.get("filename", ""))
        if missing:
            return web.json_response(
                {"success": False, "error": f"以下原图与成品图均已失效：{', '.join(missing)}"},
                status=400,
            )

        queued: list[str] = []
        total = len(targets)
        client_id = f"anima_mobile_{uuid.uuid4().hex[:8]}"
        for idx, card in enumerate(targets):
            up_seed = random.randint(1, 2**50 - 1)
            prompt_graph = mgr.build_stage2_prompt(card=card, cfg=mgr.config, upscale_seed=up_seed)
            pid, err = await enqueue_comfy_prompt(server_inst, prompt_graph, client_id)
            if err is not None:
                return web.json_response({"success": False, **err}, status=400)
            queued.append(pid)
            mgr.jobs[pid] = {
                "kind": "upscale",
                "card_id": card["id"],
                "index": idx + 1,
                "total": total,
                "upscale_seed": up_seed,
            }

        return web.json_response({"success": True, "prompt_ids": queued, "total": total})

    @routes.post("/anima-mobile/api/interrupt")
    async def mobile_interrupt(_request: web.Request) -> web.Response:
        import nodes as comfy_nodes  # type: ignore

        try:
            for pid in list(mgr.jobs.keys()):
                server_inst.prompt_queue.delete_queue_item(lambda a, target=pid: a[1] == target)
        except Exception:
            pass
        comfy_nodes.interrupt_processing()
        return web.json_response({"success": True})

    @routes.get("/anima-mobile/download")
    async def mobile_download(request: web.Request) -> web.Response:
        filename = str(request.rel_url.query.get("filename") or "").strip()
        subfolder = str(request.rel_url.query.get("subfolder") or "").strip()
        file_type = str(request.rel_url.query.get("type") or "temp").strip()
        full_path = resolve_safe_image_path(filename, subfolder, file_type)
        if not full_path or not os.path.isfile(full_path):
            return web.Response(text="File not found", status=404)

        ctype, _ = mimetypes.guess_type(full_path)
        if not ctype:
            ctype = "image/png"
        raw_name = os.path.basename(full_path)
        stem, ext = os.path.splitext(raw_name)
        import re as _re
        clean_stem = _re.sub(r'[%#?&;\\/:*?"<>|\x00-\x1f\s]+', "_", stem)
        clean_stem = _re.sub(r"_+", "_", clean_stem).strip("_") or "Anima_image"
        clean_ext = _re.sub(r"[^a-zA-Z0-9.]", "", ext) or ".png"
        dl_name = f"{clean_stem}{clean_ext}"
        quoted = urllib.parse.quote(dl_name)
        return web.FileResponse(
            full_path,
            headers={
                "Content-Type": ctype,
                "Content-Disposition": f"attachment; filename=\"{dl_name}\"; filename*=UTF-8''{quoted}",
                "Cache-Control": "no-store",
            },
        )

    @routes.get("/anima-card-pool/pool_state")
    async def api_get_pool_state(request: web.Request) -> web.Response:
        try:
            pool_id = int(request.rel_url.query.get("pool_id") or 1)
        except Exception:
            pool_id = 1
        return web.json_response({"success": True, "pool_id": pool_id, "cards": load_shared_pool_cards(pool_id)})

    @routes.post("/anima-card-pool/pool_state")
    async def api_save_pool_state(request: web.Request) -> web.Response:
        body = await request.json()
        pool_id = int((body or {}).get("pool_id") or 1)
        source = str((body or {}).get("source") or "")
        cards = save_shared_pool_cards((body or {}).get("cards") or [], pool_id)
        server_inst.send_sync("anima-card-pool-sync", {"pool_id": pool_id, "cards": cards, "source": source})
        if pool_id == 1:
            await mgr.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)})
        return web.json_response({"success": True, "pool_id": pool_id, "cards": cards})

    @routes.post("/anima-card-pool/pool_op")
    async def api_pool_op(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        op = str(body.get("op") or "").strip()
        pool_id = int(body.get("pool_id") or 1)
        source = str(body.get("source") or "mobile")
        cards = load_shared_pool_cards(pool_id)

        if op == "toggle":
            cid = body.get("card_id")
            for c in cards:
                if c.get("id") == cid:
                    c["selected"] = not bool(c.get("selected"))
        elif op == "set_selected":
            cid = body.get("card_id")
            val = bool(body.get("selected"))
            for c in cards:
                if c.get("id") == cid:
                    c["selected"] = val
        elif op == "select_ids":
            id_set = set(body.get("card_ids") or [])
            val = bool(body.get("selected", True))
            for c in cards:
                if c.get("id") in id_set:
                    c["selected"] = val
        elif op == "clear_sel":
            for c in cards:
                c["selected"] = False
        elif op == "select_all":
            for c in cards:
                c["selected"] = True
        elif op == "trim_unselected":
            cards = [c for c in cards if c.get("selected")]
        elif op == "delete":
            cid = body.get("card_id")
            cards = [c for c in cards if c.get("id") != cid]
        elif op == "delete_many":
            raw_ids = body.get("card_ids") or []
            id_set = {str(x) for x in raw_ids if x}
            if id_set:
                cards = [c for c in cards if str(c.get("id") or "") not in id_set]
        elif op == "prune_missing":
            kept = []
            for c in cards:
                fp, _, _ = resolve_card_image(c)
                if fp and os.path.isfile(fp):
                    kept.append(c)
            cards = kept
        elif op == "clear":
            cards = []
        elif op == "save_original":
            cid = body.get("card_id")
            target = next((c for c in cards if c.get("id") == cid), None)
            if not target:
                return web.json_response({"success": False, "error": "卡片不存在"}, status=404)
            try:
                saved = save_original_to_output(
                    target.get("filename", ""),
                    target.get("subfolder", ""),
                    target.get("type", "temp"),
                )
                cards = attach_shared_pool_saved_original(pool_id, str(cid or ""), saved)
            except FileNotFoundError as exc:
                saved_ref = target.get("saved_original_image")
                sp = (
                    resolve_safe_image_path(
                        saved_ref.get("filename", ""),
                        saved_ref.get("subfolder", ""),
                        saved_ref.get("type", "output"),
                    )
                    if isinstance(saved_ref, dict)
                    else None
                )
                if sp and os.path.isfile(sp):
                    saved = dict(saved_ref)
                else:
                    return web.json_response({"success": False, "error": str(exc)}, status=404)
            server_inst.send_sync("anima-card-pool-sync", {"pool_id": pool_id, "cards": cards, "source": source})
            ui_cards = enrich_cards_for_ui(cards) if pool_id == 1 else cards
            if pool_id == 1:
                await mgr.broadcast_json("pool_update", {"cards": ui_cards})
            return web.json_response({"success": True, "saved": saved, "cards": ui_cards})
        else:
            return web.json_response({"success": False, "error": f"未知操作: {op}"}, status=400)

        cards = save_shared_pool_cards(cards, pool_id)
        server_inst.send_sync("anima-card-pool-sync", {"pool_id": pool_id, "cards": cards, "source": source})
        ui_cards = enrich_cards_for_ui(cards) if pool_id == 1 else cards
        if pool_id == 1:
            await mgr.broadcast_json("pool_update", {"cards": ui_cards})
        return web.json_response({"success": True, "cards": ui_cards})

    return mgr
