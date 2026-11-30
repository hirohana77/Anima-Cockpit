# -*- coding: utf-8 -*-
"""AnimaCardPool 插件入口与 HTTP 接口注册。"""

from __future__ import annotations

import json
import logging
import os

from .nodes import (
    NODE_CLASS_MAPPINGS,
    NODE_DISPLAY_NAME_MAPPINGS,
    attach_shared_pool_saved_original,
    load_shared_pool_cards,
    resolve_card_image,
    resolve_safe_image_path,
    save_original_to_output,
)

logger = logging.getLogger(__name__)

WEB_DIRECTORY = "./js"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]


def _get_recipes_file_path() -> str:
    user_dir = ""
    try:
        import folder_paths  # type: ignore

        if hasattr(folder_paths, "get_user_directory"):
            user_dir = str(folder_paths.get_user_directory() or "")
    except Exception:
        user_dir = ""

    if user_dir:
        default_dir = os.path.join(user_dir, "default")
    else:
        comfy_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        default_dir = os.path.join(comfy_root, "user", "default")
    os.makedirs(default_dir, exist_ok=True)
    return os.path.join(default_dir, "anima_lora_recipes.json")


def _sanitize_recipes_list(raw_list) -> list[dict]:
    if not isinstance(raw_list, list):
        return []
    cleaned: list[dict] = []
    seen_ids: set[str] = set()
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        rid = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or "").strip()
        if not rid or not name or rid in seen_ids:
            continue
        seen_ids.add(rid)
        items_out: list[dict] = []
        for it in raw.get("items") or []:
            if not isinstance(it, dict):
                continue
            iname = str(it.get("name") or "").strip()
            if not iname:
                continue
            try:
                strength = round(float(it.get("strength", 1.0)), 4)
            except Exception:
                strength = 1.0
            try:
                clip_strength = round(float(it.get("clipStrength", strength)), 4)
            except Exception:
                clip_strength = strength
            items_out.append({
                "name": iname,
                "strength": strength,
                "clipStrength": clip_strength,
            })
        try:
            updated_at = int(raw.get("updatedAt") or 0)
        except Exception:
            updated_at = 0
        cleaned.append({
            "id": rid,
            "name": name[:64],
            "items": items_out,
            "updatedAt": updated_at,
        })
    return cleaned


def _register_routes():
    try:
        from aiohttp import web  # type: ignore
        from server import PromptServer  # type: ignore
    except ImportError:  # pragma: no cover
        return

    server_inst = getattr(PromptServer, "instance", None)
    if server_inst is None or getattr(server_inst, "routes", None) is None:
        return

    routes = server_inst.routes
    if getattr(server_inst, "_anima_card_pool_routes_registered", False):
        return
    server_inst._anima_card_pool_routes_registered = True

    @routes.post("/anima-card-pool/save_original")
    async def api_save_original(request):
        try:
            data = await request.json()
            filename = str(data.get("filename") or "").strip()
            subfolder = str(data.get("subfolder") or "").strip()
            file_type = str(data.get("type") or "temp").strip()
            card_id = str(data.get("card_id") or "").strip()
            pool_id = int(data.get("pool_id") or 1)
            if not filename:
                return web.json_response({"success": False, "error": "缺少文件名"}, status=400)
            try:
                res = save_original_to_output(filename, subfolder, file_type)
                if card_id:
                    attach_shared_pool_saved_original(pool_id, card_id, res)
                return web.json_response({"success": True, **res})
            except FileNotFoundError as exc:
                saved_ref = data.get("saved_original_image")
                if not saved_ref and card_id:
                    shared = load_shared_pool_cards(pool_id)
                    hit = next((c for c in shared if c.get("id") == card_id), None)
                    if hit:
                        saved_ref = hit.get("saved_original_image")
                if isinstance(saved_ref, dict) and saved_ref.get("filename"):
                    sp = resolve_safe_image_path(
                        saved_ref.get("filename", ""),
                        saved_ref.get("subfolder", ""),
                        saved_ref.get("type", "output"),
                    )
                    if sp and os.path.isfile(sp):
                        return web.json_response({
                            "success": True,
                            "already_saved": True,
                            "filename": saved_ref.get("filename", ""),
                            "subfolder": saved_ref.get("subfolder", ""),
                            "type": saved_ref.get("type", "output"),
                            "width": int(saved_ref.get("width") or 0),
                            "height": int(saved_ref.get("height") or 0),
                        })
                return web.json_response({"success": False, "error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("Failed to save original card image")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.post("/anima-card-pool/check_files")
    async def api_check_files(request):
        try:
            data = await request.json()
            items = data.get("items") or []
            pool_id = int(data.get("pool_id") or 1)
            if not isinstance(items, list):
                items = []
            shared_by_id = {c.get("id"): c for c in load_shared_pool_cards(pool_id) if c.get("id")}
            exists_map = {}
            orig_exists_map = {}
            resolved_map = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                cid = str(item.get("id") or "")
                merged = dict(item)
                shared = shared_by_id.get(cid)
                if shared:
                    if not merged.get("saved_original_image") and shared.get("saved_original_image"):
                        merged["saved_original_image"] = shared["saved_original_image"]
                    if not merged.get("upscaled_image") and shared.get("upscaled_image"):
                        merged["upscaled_image"] = shared["upscaled_image"]
                full_path, disp_info, src_kind = resolve_card_image(merged)
                alive = bool(full_path and os.path.isfile(full_path))
                exists_map[cid] = alive
                orig_exists_map[cid] = src_kind in ("temp", "saved_original")
                resolved_map[cid] = {
                    "source": src_kind if alive else "missing",
                    "display_info": disp_info if alive else None,
                    "saved_original_image": merged.get("saved_original_image"),
                    "upscaled_image": merged.get("upscaled_image"),
                }
            return web.json_response({
                "success": True,
                "exists": exists_map,
                "orig_exists": orig_exists_map,
                "resolved": resolved_map,
            })
        except Exception as exc:
            logger.exception("Failed to check pool files")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.get("/anima-card-pool/lora_recipes")
    async def api_get_lora_recipes(request):
        try:
            path = _get_recipes_file_path()
            if not os.path.isfile(path):
                return web.json_response({"success": True, "recipes": []})
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            recipes = _sanitize_recipes_list(data.get("recipes") if isinstance(data, dict) else data)
            return web.json_response({"success": True, "recipes": recipes})
        except Exception as exc:
            logger.exception("Failed to read lora recipes")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.post("/anima-card-pool/lora_recipes")
    async def api_save_lora_recipes(request):
        try:
            data = await request.json()
            recipes = _sanitize_recipes_list(data.get("recipes") if isinstance(data, dict) else data)
            path = _get_recipes_file_path()
            tmp_path = f"{path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"recipes": recipes}, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
            return web.json_response({"success": True, "recipes": recipes})
        except Exception as exc:
            logger.exception("Failed to save lora recipes")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    try:
        from .mobile_server import register_mobile_routes

        register_mobile_routes(server_inst, routes)
    except Exception:
        logger.exception("Failed to register Anima Mobile routes")


_register_routes()
