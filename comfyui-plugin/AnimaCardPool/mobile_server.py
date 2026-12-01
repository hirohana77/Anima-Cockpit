# -*- coding: utf-8 -*-
"""Anima 手机驾驶舱集成服务端（主端口 :8188/anima-mobile + 朋友独立隔离端口 :8199）。

核心能力：
1. 主空间（admin，pool_id=1，:8188）：主人享有完全权限，与桌面端共享卡池（anima_pool_state.json）、
   完整 ANIMA12 图库、LoRA 配方与 Wardrobe 偏好读写，以及朋友入口管理；
2. 访客空间（guest，pool_id=2，:8199）：独立隔离卡池（anima_pool_state_2.json）、独立配置
   （anima_mobile_config_guest.json）、独立输出目录（图片/Anima/Friends/）、严禁访问主人图库与卡池、
   严禁读取主人实时采样预览、严禁中断主人任务；
3. 直接将手机配置组装为 Stage 1（批量抽卡）与 Stage 2（逐张 4K 放大）Prompt 写入 ComfyUI 队列；
4. 非侵入式镜像 PromptServer 的进度、节点状态、4K 成品回写与二进制采样预览帧到分空间 WebSocket；
5. 提供带 Content-Disposition: attachment 的原图/4K 成品直下载接口（/anima-mobile/download）。
"""

from __future__ import annotations

import copy
import json
import logging
import mimetypes
import os
import random
import re
import socket
import struct
import time
import urllib.parse
import uuid
from datetime import datetime
from typing import Any

from aiohttp import web

from .friend_gateway import FriendGatewayServer
from .gallery_api import register_gallery_routes
from .nodes import (
    _get_base_dir,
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

SPACES: dict[str, dict[str, Any]] = {
    "admin": {
        "pool_id": 1,
        "config_file": "anima_mobile_config.json",
        "temp_prefix": "AnimaPool",
        "save_orig_prefix": "图片/Anima/ANIMA12/原图留档",
        "upscale_prefix_fmt": "图片/Anima/ANIMA12/{today}/Anima_4K_%",
        "permissions": {
            "gallery": True,
            "edit_recipes": True,
            "edit_wardrobe_prefs": True,
            "admin_panel": True,
            "show_lan_urls": True,
        },
    },
    "guest": {
        "pool_id": 2,
        "config_file": "anima_mobile_config_guest.json",
        "temp_prefix": "FriendPool",
        "save_orig_prefix": "图片/Anima/Friends/原图留档",
        "upscale_prefix_fmt": "图片/Anima/Friends/{today}/Friend_4K_%",
        "permissions": {
            "gallery": False,
            "edit_recipes": False,
            "edit_wardrobe_prefs": False,
            "admin_panel": False,
            "show_lan_urls": False,
        },
    },
}

_POOL_TO_SPACE = {spec["pool_id"]: name for name, spec in SPACES.items()}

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


def _sort_ips_for_friend(ips: list[str]) -> list[str]:
    """将 EasyTier / Tailscale 等虚拟组网 IP（10.* / 100.*）排在前面，方便主人直接复制发给朋友。"""
    def _rank(ip: str) -> tuple[int, str]:
        if ip.startswith("10.126."):
            return (0, ip)
        if ip.startswith("10.") or ip.startswith("100."):
            return (1, ip)
        if ip.startswith("192.168.") or ip.startswith("172."):
            return (2, ip)
        return (3, ip)

    return sorted(ips, key=_rank)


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


def default_lora_items_from_template(tpl: dict[str, Any]) -> list[dict[str, Any]]:
    """从工作流模板节点 #1142 提取默认启用的 LoRA 配方列表。"""
    try:
        cats = json.loads(tpl["stage1"]["1142"]["inputs"]["categories_json"])
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for cat in cats.get("categories") or []:
        for it in cat.get("items") or []:
            if it.get("active"):
                st = float(it.get("strength", 1.0))
                out.append({
                    "name": str(it.get("name") or ""),
                    "strength": st,
                    "clipStrength": float(it.get("clipStrength", st)),
                })
    return out


def default_config_from_template(tpl: dict[str, Any], space: str = "admin") -> dict[str, Any]:
    s1 = tpl["stage1"]
    n1116 = s1["1116"]["inputs"]
    n1150 = s1["1150"]["inputs"]
    n1142 = json.loads(s1["1142"]["inputs"]["categories_json"])
    n1310 = s1["1310"]["inputs"]
    is_guest = space == "guest"
    return {
        "ratio_key": "9:16",
        "width": int(n1116.get("width", 720)),
        "height": int(n1116.get("height", 1280)),
        "draw_count": 2,
        "share_prompt": False,
        "use_card_lora": True,
        "auto_uncheck": True,
        "extra_prompt": "" if is_guest else str(n1310.get("text") or ""),
        "lora_categories": copy.deepcopy(n1142),
        "wardrobe": {
            "preset_name": "",
            "nsfw_level": str(n1150.get("nsfw_level") or "suggestive"),
            "seed_mode": "randomize",
            "seed": int(n1150.get("seed") or 759374635),
            "tag_cap": str(n1150.get("tag_cap") or "自动"),
            "base_prob": float(n1150.get("base_prob") or 0.65),
            "outfit_style": str(n1150.get("outfit_style") or "随机"),
            "breast_size": str(n1150.get("breast_size") or "大胸"),
            "selected_roles": "" if is_guest else str(n1150.get("selected_roles") or ""),
            "role_works": "" if is_guest else str(n1150.get("role_works") or ""),
            "role_fav_only": False if is_guest else bool(n1150.get("role_fav_only", True)),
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
        self.config_paths: dict[str, str] = {
            name: os.path.join(get_user_default_dir(), spec["config_file"])
            for name, spec in SPACES.items()
        }
        self.configs: dict[str, dict[str, Any]] = {
            name: self._load_config(name) for name in SPACES
        }
        self.ws_clients: dict[str, set[web.WebSocketResponse]] = {
            name: set() for name in SPACES
        }
        self.jobs: dict[str, dict[str, Any]] = {}
        self.desktop_upscale_cards: dict[str, list[str]] = {}
        self.last_preview_bytes_by_space: dict[str, bytes | None] = {
            name: None for name in SPACES
        }
        self.friend_gateway: FriendGatewayServer | None = None
        self.active_status: dict[str, Any] = {
            "running_prompt_id": None,
            "space": None,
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

    @property
    def config(self) -> dict[str, Any]:
        return self.configs["admin"]

    @config.setter
    def config(self, value: dict[str, Any]) -> None:
        self.configs["admin"] = value

    def _space_spec(self, space: str) -> dict[str, Any]:
        return SPACES.get(space, SPACES["admin"])

    def _load_config(self, space: str = "admin") -> dict[str, Any]:
        base = default_config_from_template(self.templates, space=space)
        cpath = self.config_paths[space]
        if os.path.isfile(cpath):
            try:
                with open(cpath, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    merged = {**base, **loaded}
                    if isinstance(loaded.get("wardrobe"), dict):
                        merged["wardrobe"] = {**base["wardrobe"], **loaded["wardrobe"]}
                    if space == "guest":
                        merged["wardrobe"]["role_fav_only"] = False
                    return merged
            except Exception:
                pass
        return base

    def get_config(self, space: str = "admin") -> dict[str, Any]:
        return self.configs.get(space, self.configs["admin"])

    def set_config(self, space: str, cfg: dict[str, Any]) -> None:
        if space == "guest" and isinstance(cfg, dict):
            cfg = copy.deepcopy(cfg)
            if isinstance(cfg.get("wardrobe"), dict):
                cfg["wardrobe"]["role_fav_only"] = False
        self.configs[space] = cfg
        self.save_config(space)

    def save_config(self, space: str = "admin") -> None:
        cpath = self.config_paths[space]
        tmp = f"{cpath}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.configs[space], f, ensure_ascii=False, indent=2)
        os.replace(tmp, cpath)

    def get_active_for_space(self, space: str = "admin") -> dict[str, Any]:
        a = dict(self.active_status)
        running_pid = a.get("running_prompt_id")
        running_space = a.get("space") or ("admin" if running_pid else None)
        if space == "guest":
            if running_pid and running_space != "guest":
                return {
                    "running_prompt_id": None,
                    "space": None,
                    "kind": None,
                    "node_id": None,
                    "node_title": "",
                    "step": 0,
                    "max_steps": 0,
                    "queue_remaining": int(a.get("queue_remaining") or 0),
                    "batch_index": 0,
                    "batch_total": 0,
                    "last_preview_ts": 0,
                    "busy_other": True,
                    "busy_guest": False,
                }
            a["busy_other"] = False
            a["busy_guest"] = False
            return a

        # admin 空间享有完全可见性，若当前正在跑朋友任务则额外标注 busy_guest
        a["busy_other"] = False
        a["busy_guest"] = bool(running_pid and running_space == "guest")
        return a

    def is_image_allowed_for_guest(self, filename: str, subfolder: str = "", file_type: str = "temp") -> bool:
        """严格校验访客是否有权查看/下载该文件（仅允许朋友卡池内卡片及 Friends 输出目录）。"""
        full_path = resolve_safe_image_path(filename, subfolder, file_type)
        if not full_path or not os.path.isfile(full_path):
            return False
        norm_target = os.path.normcase(os.path.abspath(full_path))

        # 规则 1：位于 output/图片/Anima/Friends/ 目录下
        if (file_type or "").strip().lower() == "output":
            friends_root = os.path.normcase(
                os.path.abspath(os.path.join(_get_base_dir("output"), "图片", "Anima", "Friends"))
            )
            try:
                if os.path.commonpath([friends_root, norm_target]) == friends_root:
                    return True
            except Exception:
                pass

        # 规则 2：精确匹配 pool_id=2 卡片引用的原图 / 留档原图 / 4K 成品
        guest_cards = load_shared_pool_cards(SPACES["guest"]["pool_id"])
        for c in guest_cards:
            refs = [
                (c.get("filename", ""), c.get("subfolder", ""), c.get("type", "temp")),
            ]
            for key in ("saved_original_image", "upscaled_image"):
                ref = c.get(key)
                if isinstance(ref, dict) and ref.get("filename"):
                    refs.append((ref.get("filename", ""), ref.get("subfolder", ""), ref.get("type", "output")))
            for fn, sf, ft in refs:
                cand = resolve_safe_image_path(fn, sf, ft)
                if cand and os.path.normcase(os.path.abspath(cand)) == norm_target:
                    return True
        return False

    def build_stage1_prompt(
        self,
        *,
        cfg: dict[str, Any],
        batch_size: int,
        sampler_seed: int,
        wardrobe_seed: int,
        override_prompt_text: str | None = None,
        space: str = "admin",
    ) -> dict[str, Any]:
        spec = self._space_spec(space)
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

        lora_cats = cfg.get("lora_categories") or default_config_from_template(self.templates, space)["lora_categories"]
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
        # 访客空间强制不使用主人的私人收藏过滤
        n1150_in["role_fav_only"] = False if space == "guest" else bool(wcfg.get("role_fav_only", True))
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
        prompt["1410"]["inputs"]["pool_id"] = int(spec["pool_id"])
        prompt["1410"]["inputs"]["filename_prefix"] = str(spec["temp_prefix"])
        return prompt

    def build_stage2_prompt(
        self,
        *,
        card: dict[str, Any],
        cfg: dict[str, Any],
        upscale_seed: int,
        space: str = "admin",
    ) -> dict[str, Any]:
        spec = self._space_spec(space)
        prompt = copy.deepcopy(self.templates["stage2"])

        card_payload = copy.deepcopy(card)
        card_payload["selected"] = True
        prompt["1420"]["inputs"]["pool_id"] = int(spec["pool_id"])
        prompt["1420"]["inputs"]["auto_uncheck"] = bool(cfg.get("auto_uncheck", True))
        prompt["1420"]["inputs"]["use_card_lora"] = bool(cfg.get("use_card_lora", True))
        prompt["1420"]["inputs"]["cards_json"] = json.dumps({"cards": [card_payload]}, ensure_ascii=False)

        lora_cats = cfg.get("lora_categories") or default_config_from_template(self.templates, space)["lora_categories"]
        prompt["1142"]["inputs"]["categories_json"] = json.dumps(lora_cats, ensure_ascii=False)
        prompt["1075"]["inputs"]["orinalMessage"] = ""
        prompt["1075"]["inputs"]["trigger_groups"] = "[]"
        prompt["1075"]["inputs"]["toggle_trigger_words"] = {"__value__": []}

        prompt["1203"]["inputs"]["seed"] = int(upscale_seed)
        today = datetime.now().strftime("%Y-%m-%d")
        prompt["1204"]["inputs"]["filename_prefix"] = spec["upscale_prefix_fmt"].format(today=today)
        return prompt

    async def broadcast_json(self, event: str, data: Any, space: str = "admin") -> None:
        clients = self.ws_clients.get(space)
        if not clients:
            return
        msg = json.dumps({"type": event, "data": data}, ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(clients):
            try:
                await ws.send_str(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    async def broadcast_bytes(self, raw: bytes, space: str = "admin") -> None:
        if not raw:
            return
        self.last_preview_bytes_by_space[space] = raw
        clients = self.ws_clients.get(space)
        if not clients:
            return
        dead: list[web.WebSocketResponse] = []
        for ws in list(clients):
            try:
                await ws.send_bytes(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    def _reset_active(self) -> None:
        self.active_status.update({
            "running_prompt_id": None,
            "space": None,
            "node_id": None,
            "node_title": "",
            "step": 0,
            "max_steps": 0,
        })

    async def _broadcast_status_to_all(self) -> None:
        qrem = int(self.active_status.get("queue_remaining") or 0)
        for sp in SPACES:
            await self.broadcast_json(
                "status",
                {"queue_remaining": qrem, "active": self.get_active_for_space(sp)},
                space=sp,
            )

    async def on_comfy_json(self, server_inst: Any, event: str, data: Any) -> None:
        if not isinstance(data, dict):
            return

        if event == "status":
            exec_info = (data.get("status") or {}).get("exec_info") or data.get("exec_info") or {}
            if "queue_remaining" in exec_info:
                self.active_status["queue_remaining"] = int(exec_info.get("queue_remaining") or 0)
                await self._broadcast_status_to_all()

        elif event == "execution_start":
            pid = data.get("prompt_id")
            job = self.jobs.get(pid) or {"kind": "desktop", "space": "admin", "pool_id": 1, "index": 1, "total": 1}
            owner_space = str(job.get("space") or "admin")
            self.active_status.update({
                "running_prompt_id": pid,
                "space": owner_space,
                "kind": job.get("kind"),
                "batch_index": job.get("index", 1),
                "batch_total": job.get("total", 1),
                "step": 0,
                "max_steps": 0,
                "node_id": None,
                "node_title": "准备任务",
            })
            await self.broadcast_json(
                "execution_start",
                {"prompt_id": pid, "job": job, "active": self.get_active_for_space(owner_space)},
                space=owner_space,
            )
            for other in SPACES:
                if other != owner_space:
                    await self.broadcast_json(
                        "status",
                        {
                            "queue_remaining": self.active_status["queue_remaining"],
                            "active": self.get_active_for_space(other),
                        },
                        space=other,
                    )

        elif event == "executing":
            pid = data.get("prompt_id")
            node_id = data.get("node")
            job = self.jobs.get(pid) or {}
            owner_space = str(job.get("space") or self.active_status.get("space") or "admin")
            if node_id is None:
                if self.active_status.get("running_prompt_id"):
                    self._reset_active()
                    await self.broadcast_json(
                        "execution_done",
                        {"prompt_id": pid, "job": job or None, "active": self.get_active_for_space(owner_space)},
                        space=owner_space,
                    )
                    for other in SPACES:
                        if other != owner_space:
                            await self.broadcast_json(
                                "status",
                                {
                                    "queue_remaining": self.active_status["queue_remaining"],
                                    "active": self.get_active_for_space(other),
                                },
                                space=other,
                            )
            else:
                if not self.active_status.get("running_prompt_id") and pid:
                    self.active_status["running_prompt_id"] = pid
                    self.active_status["space"] = owner_space
                nid = str(node_id)
                self.active_status["node_id"] = nid
                self.active_status["node_title"] = _NODE_TITLE_MAP.get(nid, f"节点 #{nid}")
                await self.broadcast_json(
                    "executing",
                    {"prompt_id": pid, "active": self.get_active_for_space(owner_space)},
                    space=owner_space,
                )

        elif event == "execution_success":
            pid = data.get("prompt_id")
            if self.active_status.get("running_prompt_id"):
                job = self.jobs.get(pid) or {}
                owner_space = str(job.get("space") or self.active_status.get("space") or "admin")
                self._reset_active()
                await self.broadcast_json(
                    "execution_done",
                    {"prompt_id": pid, "job": job or None, "active": self.get_active_for_space(owner_space)},
                    space=owner_space,
                )
                for other in SPACES:
                    if other != owner_space:
                        await self.broadcast_json(
                            "status",
                            {
                                "queue_remaining": self.active_status["queue_remaining"],
                                "active": self.get_active_for_space(other),
                            },
                            space=other,
                        )

        elif event == "progress":
            val = int(data.get("value") or 0)
            mx = int(data.get("max") or 0)
            self.active_status["step"] = val
            self.active_status["max_steps"] = mx
            owner_space = str(self.active_status.get("space") or "admin")
            await self.broadcast_json(
                "progress",
                {
                    "value": val,
                    "max": mx,
                    "node": data.get("node"),
                    "active": self.get_active_for_space(owner_space),
                },
                space=owner_space,
            )

        elif event == "executed":
            pid = data.get("prompt_id")
            node_id = str(data.get("node") or "")
            out = data.get("output") or {}
            imgs = out.get("images") or []
            job = self.jobs.get(pid)
            if job and job.get("kind") == "upscale" and node_id == "1204" and imgs:
                cid = str(job.get("card_id") or "")
                space = str(job.get("space") or "admin")
                pool_id = int(job.get("pool_id") or self._space_spec(space)["pool_id"])
                info = imgs[0]
                cfg = self.get_config(space)
                cards = attach_shared_pool_upscaled_image(
                    pool_id, cid, info, auto_uncheck=bool(cfg.get("auto_uncheck", True))
                )
                server_inst.send_sync(
                    "anima-card-pool-sync",
                    {"pool_id": pool_id, "cards": cards, "source": f"{space}_upscale"},
                )
                await self.broadcast_json(
                    "upscaled_done",
                    {"card_id": cid, "image": info, "cards": enrich_cards_for_ui(cards)},
                    space=space,
                )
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
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)}, space="admin")

        elif event in ("execution_error", "execution_interrupted"):
            pid = data.get("prompt_id")
            job = self.jobs.get(pid) or {}
            owner_space = str(job.get("space") or self.active_status.get("space") or "admin")
            self._reset_active()
            await self.broadcast_json(
                "execution_error",
                {
                    "prompt_id": pid,
                    "error": data.get("exception_message") or ("已中断" if event == "execution_interrupted" else "执行出错"),
                    "node_type": data.get("node_type") or "",
                    "active": self.get_active_for_space(owner_space),
                },
                space=owner_space,
            )
            for other in SPACES:
                if other != owner_space:
                    await self.broadcast_json(
                        "status",
                        {
                            "queue_remaining": self.active_status["queue_remaining"],
                            "active": self.get_active_for_space(other),
                        },
                        space=other,
                    )

        elif event == "anima-card-pool-append":
            pool_id = int(data.get("pool_id") or 1)
            target_space = _POOL_TO_SPACE.get(pool_id)
            if target_space:
                cards = load_shared_pool_cards(pool_id)
                await self.broadcast_json(
                    "pool_update",
                    {"cards": enrich_cards_for_ui(cards), "added": data.get("items") or []},
                    space=target_space,
                )

        elif event == "anima-card-pool-mark-upscaled":
            pool_id = int(data.get("pool_id") or 1)
            target_space = _POOL_TO_SPACE.get(pool_id)
            if target_space:
                if pool_id == 1:
                    running_pid = self.active_status.get("running_prompt_id")
                    if running_pid and running_pid not in self.jobs:
                        self.desktop_upscale_cards[running_pid] = list(data.get("card_ids") or [])
                cards = load_shared_pool_cards(pool_id)
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)}, space=target_space)

        elif event == "anima-card-pool-sync":
            pool_id = int(data.get("pool_id") or 1)
            target_space = _POOL_TO_SPACE.get(pool_id)
            if target_space:
                cards = load_shared_pool_cards(pool_id)
                await self.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)}, space=target_space)

    async def on_comfy_bytes(self, event: int, data: bytes | bytearray) -> None:
        img_bytes = _parse_binary_preview_payload(event, data)
        if img_bytes:
            self.active_status["last_preview_ts"] = int(time.time() * 1000)
            # 严格按当前执行任务所属空间定向广播，绝不把主人的采样图推送到访客端
            owner_space = str(self.active_status.get("space") or "admin")
            await self.broadcast_bytes(img_bytes, space=owner_space)

    # ── 可复用的 HTTP / WS 处理器（供主端口 :8188 与朋友端口 :8199 共用）──

    async def handle_mobile_index(self) -> web.Response:
        if not os.path.isfile(_MOBILE_HTML_PATH):
            return web.Response(text="mobile/index.html not found", status=404)
        return web.FileResponse(_MOBILE_HTML_PATH, headers={"Cache-Control": "no-store"})

    async def handle_mobile_apk(self) -> web.Response:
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

    async def handle_ws(self, request: web.Request, server_inst: Any, space: str = "admin") -> web.WebSocketResponse:
        spec = self._space_spec(space)
        pool_id = int(spec["pool_id"])
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        self.ws_clients[space].add(ws)
        try:
            self.active_status["queue_remaining"] = int(server_inst.prompt_queue.get_tasks_remaining())
            await ws.send_str(
                json.dumps(
                    {
                        "type": "init",
                        "data": {
                            "role": space,
                            "pool_id": pool_id,
                            "cards": enrich_cards_for_ui(load_shared_pool_cards(pool_id)),
                            "active": self.get_active_for_space(space),
                        },
                    },
                    ensure_ascii=False,
                )
            )
            last_bytes = self.last_preview_bytes_by_space.get(space)
            if (
                last_bytes
                and self.active_status.get("running_prompt_id")
                and (self.active_status.get("space") or "admin") == space
            ):
                await ws.send_bytes(last_bytes)
            async for _ in ws:
                pass
        finally:
            self.ws_clients[space].discard(ws)
        return ws

    async def handle_state(self, _request: web.Request, server_inst: Any, space: str = "admin") -> web.Response:
        spec = self._space_spec(space)
        pool_id = int(spec["pool_id"])
        self.active_status["queue_remaining"] = int(server_inst.prompt_queue.get_tasks_remaining())
        payload: dict[str, Any] = {
            "success": True,
            "role": space,
            "pool_id": pool_id,
            "permissions": dict(spec["permissions"]),
            "config": self.get_config(space),
            "cards": enrich_cards_for_ui(load_shared_pool_cards(pool_id)),
            "active": self.get_active_for_space(space),
            "ratios": FRAME_RATIOS,
            "default_lora_items": default_lora_items_from_template(self.templates),
        }
        if space == "admin":
            listen_info = get_listen_info()
            payload.update(listen_info)
            if self.friend_gateway is not None:
                friend_ips = _sort_ips_for_friend(get_lan_ips())
                guest_cnt = len(enrich_cards_for_ui(load_shared_pool_cards(SPACES["guest"]["pool_id"])))
                payload["friend_gateway"] = self.friend_gateway.get_status(friend_ips, guest_cnt)
        else:
            payload.update({
                "listen_enabled": True,
                "lan_urls": [],
                "local_url": "",
                "max_draw_count": int(self.friend_gateway.cfg.get("max_draw_count", 8)) if self.friend_gateway else 8,
            })
        return web.json_response(payload)

    async def handle_save_config(self, request: web.Request, space: str = "admin") -> web.Response:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            self.set_config(space, body["config"])
        return web.json_response({"success": True, "config": self.get_config(space)})

    async def handle_draw(
        self,
        request: web.Request,
        server_inst: Any,
        space: str = "admin",
        max_draw_count: int = 16,
    ) -> web.Response:
        spec = self._space_spec(space)
        pool_id = int(spec["pool_id"])
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            self.set_config(space, body["config"])

        cfg = self.get_config(space)
        cap = max(1, min(16, int(max_draw_count or 16)))
        draw_count = max(1, min(cap, int(cfg.get("draw_count") or 1)))
        share_prompt = bool(cfg.get("share_prompt", False))
        override_prompt = body.get("override_prompt_text") if isinstance(body, dict) else None
        wcfg = cfg.get("wardrobe") or {}
        seed_mode = wcfg.get("seed_mode", "randomize")
        fixed_wardrobe_seed = int(wcfg.get("seed") or 759374635)

        rounds = 1 if share_prompt else draw_count
        per_batch = draw_count if share_prompt else 1
        queued: list[str] = []
        client_id = f"anima_{space}_{uuid.uuid4().hex[:8]}"

        for idx in range(rounds):
            sampler_seed = random.randint(1, 2**50 - 1)
            w_seed = (
                random.randint(1, 2**31 - 1)
                if (seed_mode == "randomize" and override_prompt is None)
                else fixed_wardrobe_seed
            )
            prompt_graph = self.build_stage1_prompt(
                cfg=cfg,
                batch_size=per_batch,
                sampler_seed=sampler_seed,
                wardrobe_seed=w_seed,
                override_prompt_text=override_prompt,
                space=space,
            )
            pid, err = await enqueue_comfy_prompt(server_inst, prompt_graph, client_id)
            if err is not None:
                return web.json_response({"success": False, **err}, status=400)
            queued.append(pid)
            self.jobs[pid] = {
                "kind": "draw",
                "space": space,
                "pool_id": pool_id,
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

    async def handle_upscale(self, request: web.Request, server_inst: Any, space: str = "admin") -> web.Response:
        spec = self._space_spec(space)
        pool_id = int(spec["pool_id"])
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("config"), dict):
            self.set_config(space, body["config"])

        cards = load_shared_pool_cards(pool_id)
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

        cfg = self.get_config(space)
        queued: list[str] = []
        total = len(targets)
        client_id = f"anima_{space}_{uuid.uuid4().hex[:8]}"
        for idx, card in enumerate(targets):
            up_seed = random.randint(1, 2**50 - 1)
            prompt_graph = self.build_stage2_prompt(card=card, cfg=cfg, upscale_seed=up_seed, space=space)
            pid, err = await enqueue_comfy_prompt(server_inst, prompt_graph, client_id)
            if err is not None:
                return web.json_response({"success": False, **err}, status=400)
            queued.append(pid)
            self.jobs[pid] = {
                "kind": "upscale",
                "space": space,
                "pool_id": pool_id,
                "card_id": card["id"],
                "index": idx + 1,
                "total": total,
                "upscale_seed": up_seed,
            }

        return web.json_response({"success": True, "prompt_ids": queued, "total": total})

    async def handle_interrupt(self, _request: web.Request, server_inst: Any, space: str = "admin") -> web.Response:
        import nodes as comfy_nodes  # type: ignore

        if space == "guest":
            # 访客仅能取消自己的排队任务，且仅当正在运行的也是访客任务时才允许中断显卡
            try:
                for pid, info in list(self.jobs.items()):
                    if info.get("space") == "guest":
                        server_inst.prompt_queue.delete_queue_item(lambda a, target=pid: a[1] == target)
            except Exception:
                pass
            if self.active_status.get("running_prompt_id") and self.active_status.get("space") == "guest":
                comfy_nodes.interrupt_processing()
                return web.json_response({"success": True, "interrupted_running": True})
            return web.json_response({"success": True, "interrupted_running": False, "message": "已取消你的排队任务"})

        # 主人享有完全权限：可清空移动队列并立即中断当前任务
        try:
            for pid in list(self.jobs.keys()):
                server_inst.prompt_queue.delete_queue_item(lambda a, target=pid: a[1] == target)
        except Exception:
            pass
        comfy_nodes.interrupt_processing()
        return web.json_response({"success": True, "interrupted_running": True})

    async def handle_download(self, request: web.Request) -> web.Response:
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
        clean_stem = re.sub(r'[%#?&;\\/:*?"<>|\x00-\x1f\s]+', "_", stem)
        clean_stem = re.sub(r"_+", "_", clean_stem).strip("_") or "Anima_image"
        clean_ext = re.sub(r"[^a-zA-Z0-9.]", "", ext) or ".png"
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

    async def handle_pool_op(
        self,
        request: web.Request,
        server_inst: Any,
        space: str | None = None,
    ) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        op = str(body.get("op") or "").strip()
        if space == "guest":
            # 访客空间强制锁定 pool_id=2，无视前端传入的 pool_id
            pool_id = int(SPACES["guest"]["pool_id"])
            source = "guest"
            save_prefix = SPACES["guest"]["save_orig_prefix"]
        else:
            pool_id = int(body.get("pool_id") or 1)
            source = str(body.get("source") or "mobile")
            eff_space = _POOL_TO_SPACE.get(pool_id, "admin")
            save_prefix = SPACES[eff_space]["save_orig_prefix"]

        target_space = _POOL_TO_SPACE.get(pool_id)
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
                    prefix=save_prefix,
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
            ui_cards = enrich_cards_for_ui(cards) if target_space else cards
            if target_space:
                await self.broadcast_json("pool_update", {"cards": ui_cards}, space=target_space)
            return web.json_response({"success": True, "saved": saved, "cards": ui_cards})
        else:
            return web.json_response({"success": False, "error": f"未知操作: {op}"}, status=400)

        cards = save_shared_pool_cards(cards, pool_id)
        server_inst.send_sync("anima-card-pool-sync", {"pool_id": pool_id, "cards": cards, "source": source})
        ui_cards = enrich_cards_for_ui(cards) if target_space else cards
        if target_space:
            await self.broadcast_json("pool_update", {"cards": ui_cards}, space=target_space)
        return web.json_response({"success": True, "cards": ui_cards})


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

    # 启动独立隔离的朋友入口网关（默认 :8199）
    listen_info = get_listen_info()
    gateway = FriendGatewayServer(server_inst, mgr, comfy_port=int(listen_info.get("port") or 8188))
    mgr.friend_gateway = gateway
    gateway.schedule_start()

    @routes.get("/anima-mobile")
    @routes.get("/anima-mobile/")
    @routes.get("/anima-mobile/gallery")
    @routes.get("/anima-mobile/gallery/")
    async def mobile_index(_request: web.Request) -> web.Response:
        return await mgr.handle_mobile_index()

    @routes.get("/anima-mobile/AnimaCockpit.apk")
    async def mobile_apk(_request: web.Request) -> web.Response:
        return await mgr.handle_mobile_apk()

    @routes.get("/anima-mobile/ws")
    async def mobile_ws(request: web.Request) -> web.WebSocketResponse:
        return await mgr.handle_ws(request, server_inst, space="admin")

    @routes.get("/anima-mobile/api/state")
    async def mobile_state(request: web.Request) -> web.Response:
        return await mgr.handle_state(request, server_inst, space="admin")

    @routes.post("/anima-mobile/api/config")
    async def mobile_save_config(request: web.Request) -> web.Response:
        return await mgr.handle_save_config(request, space="admin")

    @routes.post("/anima-mobile/api/draw")
    async def mobile_draw(request: web.Request) -> web.Response:
        return await mgr.handle_draw(request, server_inst, space="admin", max_draw_count=16)

    @routes.post("/anima-mobile/api/upscale")
    async def mobile_upscale(request: web.Request) -> web.Response:
        return await mgr.handle_upscale(request, server_inst, space="admin")

    @routes.post("/anima-mobile/api/interrupt")
    async def mobile_interrupt(request: web.Request) -> web.Response:
        return await mgr.handle_interrupt(request, server_inst, space="admin")

    @routes.get("/anima-mobile/download")
    async def mobile_download(request: web.Request) -> web.Response:
        return await mgr.handle_download(request)

    # ── 仅在主端口 :8188 开放的朋友入口管理接口 ──
    @routes.post("/anima-mobile/api/friend/config")
    async def admin_update_friend_config(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        if not isinstance(body, dict):
            return web.json_response({"success": False, "error": "无效参数"}, status=400)
        gateway.update_config(body)
        friend_ips = _sort_ips_for_friend(get_lan_ips())
        guest_cnt = len(enrich_cards_for_ui(load_shared_pool_cards(SPACES["guest"]["pool_id"])))
        return web.json_response({
            "success": True,
            "friend_gateway": gateway.get_status(friend_ips, guest_cnt),
        })

    @routes.post("/anima-mobile/api/friend/clear_pool")
    async def admin_clear_friend_pool(_request: web.Request) -> web.Response:
        guest_pid = int(SPACES["guest"]["pool_id"])
        cards = save_shared_pool_cards([], guest_pid)
        await mgr.broadcast_json("pool_update", {"cards": []}, space="guest")
        friend_ips = _sort_ips_for_friend(get_lan_ips())
        return web.json_response({
            "success": True,
            "cards": cards,
            "friend_gateway": gateway.get_status(friend_ips, 0),
        })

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
        target_space = _POOL_TO_SPACE.get(pool_id)
        if target_space:
            await mgr.broadcast_json("pool_update", {"cards": enrich_cards_for_ui(cards)}, space=target_space)
        return web.json_response({"success": True, "pool_id": pool_id, "cards": cards})

    @routes.post("/anima-card-pool/pool_op")
    async def api_pool_op(request: web.Request) -> web.Response:
        return await mgr.handle_pool_op(request, server_inst, space=None)

    return mgr
