# -*- coding: utf-8 -*-
"""Anima 多卡抽卡选图池节点（Sender + Picker）。

Stage 1 抽卡结果由 AnimaCardPoolSender 批量保存至 temp/anima_pool/，
连同正向提示词推送到前端 AnimaCardPoolPicker 缩略图选图池；
Stage 2 执行时，AnimaCardPoolPicker 按用户勾选输出 IMAGE 列表与对应正向词列表，
供 ComfyUI 自动逐张串行送入 4K 放大重绘链。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any

import numpy as np
from PIL import Image, ImageOps

try:
    import torch  # type: ignore
except ImportError:  # pragma: no cover
    torch = None  # type: ignore

try:
    import folder_paths  # type: ignore
    import nodes as comfy_nodes  # type: ignore
    import comfy.sd  # type: ignore
    import comfy.utils  # type: ignore
except ImportError:  # pragma: no cover
    folder_paths = None
    comfy_nodes = None
    comfy = None

try:
    from server import PromptServer  # type: ignore
except ImportError:  # pragma: no cover
    PromptServer = None

logger = logging.getLogger(__name__)

_DEFAULT_POOL_JSON = '{"cards":[]}'
_POOL_SUBDIR = "anima_pool"
_SAVE_ORIGINAL_PREFIX = "图片/Anima/ANIMA12/原图留档"
_LORA_EXTS = (".safetensors", ".ckpt", ".pt", ".bin")
_POOL_LOCK = threading.RLock()


def get_user_default_dir() -> str:
    user_dir = ""
    try:
        if folder_paths is not None and hasattr(folder_paths, "get_user_directory"):
            user_dir = str(folder_paths.get_user_directory() or "")
    except Exception:
        user_dir = ""
    if user_dir:
        default_dir = os.path.join(user_dir, "default")
    else:
        comfy_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        default_dir = os.path.join(comfy_root, "user", "default")
    os.makedirs(default_dir, exist_ok=True)
    return default_dir


def get_shared_pool_file_path(pool_id: int = 1) -> str:
    pid = max(1, int(pool_id or 1))
    fname = "anima_pool_state.json" if pid == 1 else f"anima_pool_state_{pid}.json"
    return os.path.join(get_user_default_dir(), fname)


def _sanitize_image_ref(raw_info: Any, default_type: str = "output") -> dict[str, Any] | None:
    if not isinstance(raw_info, dict):
        return None
    fname = str(raw_info.get("filename") or "").strip()
    if not fname:
        return None
    sub = str(raw_info.get("subfolder") or "").strip()
    ftype = str(raw_info.get("type") or default_type).strip()
    try:
        w = int(raw_info.get("width") or 0)
    except Exception:
        w = 0
    try:
        h = int(raw_info.get("height") or 0)
    except Exception:
        h = 0
    if (w <= 0 or h <= 0):
        fpath = resolve_safe_image_path(fname, sub, ftype)
        if fpath and os.path.isfile(fpath):
            try:
                with Image.open(fpath) as im:
                    w, h = im.size
            except Exception:
                pass
    return {
        "filename": fname,
        "subfolder": sub,
        "type": ftype,
        "width": int(w),
        "height": int(h),
    }


def _sanitize_upscaled_image(raw_info: Any) -> dict[str, Any] | None:
    return _sanitize_image_ref(raw_info, default_type="output")


def _strip_lora_ext(name: str) -> str:
    low = name.lower()
    for ext in _LORA_EXTS:
        if low.endswith(ext):
            return name[: -len(ext)]
    return name


def serialize_lora_stack(lora_stack) -> str:
    """将 LORA_STACK 序列化为 JSON 字符串；未传入时返回空串表示无快照。"""
    if lora_stack is None:
        return ""
    items: list[dict[str, Any]] = []
    for entry in lora_stack:
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        raw_path = str(entry[0] or "").strip()
        if not raw_path:
            continue
        m_str = round(float(entry[1]), 4)
        c_str = round(float(entry[2]), 4)
        fname = os.path.basename(raw_path.replace("\\", "/"))
        items.append({
            "name": _strip_lora_ext(fname),
            "path": raw_path,
            "model_strength": m_str,
            "clip_strength": c_str,
        })
    return json.dumps(items, ensure_ascii=False)


def parse_lora_snapshot(snapshot_raw: str | list[Any] | None) -> tuple[bool, list[dict[str, Any]]]:
    """解析单卡 LoRA 快照。返回 (has_snapshot, items)。空串表示旧卡/未记录快照，需回退。"""
    if isinstance(snapshot_raw, list):
        raw_items = snapshot_raw
    else:
        text = str(snapshot_raw or "").strip()
        if not text:
            return False, []
        try:
            parsed = json.loads(text)
        except Exception:
            return False, []
        if not isinstance(parsed, list):
            return False, []
        raw_items = parsed

    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        path = str(raw.get("path") or "").strip()
        if not name and path:
            name = _strip_lora_ext(os.path.basename(path.replace("\\", "/")))
        if not name and not path:
            continue
        m_str = float(raw.get("model_strength", 1.0))
        c_str = float(raw.get("clip_strength", m_str))
        items.append({
            "name": name,
            "path": path,
            "model_strength": m_str,
            "clip_strength": c_str,
        })
    return True, items


def _get_lm_loader_module():
    """若 ComfyUI-Lora-Manager 已加载，获取其 lora_loader 模块以便复用 Anima 兼容重映射。"""
    try:
        if comfy_nodes is not None:
            cls = getattr(comfy_nodes, "NODE_CLASS_MAPPINGS", {}).get("Lora Loader (LoraManager)")
            if cls is not None:
                return sys.modules.get(cls.__module__)
    except Exception:
        pass
    return None


def _resolve_snapshot_lora_path(name: str, recorded_path: str = "") -> str | None:
    """解析快照 LoRA 文件路径：先用原记录路径，失效时按名称扫描本地 loras 目录。"""
    if recorded_path and os.path.isfile(recorded_path):
        return recorded_path

    roots: list[str] = []
    if folder_paths is not None:
        try:
            roots = list(folder_paths.get_folder_paths("loras") or [])
        except Exception:
            roots = []
    if not roots:
        fallback = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "models", "loras"))
        if os.path.isdir(fallback):
            roots = [fallback]

    target_stem = _strip_lora_ext(os.path.basename(str(name or "").replace("\\", "/"))).lower()
    if not target_stem and recorded_path:
        target_stem = _strip_lora_ext(os.path.basename(recorded_path.replace("\\", "/"))).lower()
    if not target_stem:
        return None

    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _, filenames in os.walk(root):
            for fname in filenames:
                if not fname.lower().endswith(_LORA_EXTS):
                    continue
                if _strip_lora_ext(fname).lower() == target_stem:
                    return os.path.join(dirpath, fname)
    return None


def _get_base_dir(file_type: str) -> str:
    ft = (file_type or "temp").strip().lower()
    if folder_paths is not None:
        if ft == "output":
            return folder_paths.get_output_directory()
        if ft == "input":
            return folder_paths.get_input_directory()
        return folder_paths.get_temp_directory()
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if ft in ("output", "input", "temp"):
        return os.path.join(root, ft)
    return os.path.join(root, "temp")


def resolve_safe_image_path(filename: str, subfolder: str = "", file_type: str = "temp") -> str | None:
    """安全解析图片路径，防止路径穿越。"""
    raw_name = str(filename or "").strip()
    if not raw_name or "/" in raw_name or "\\" in raw_name or raw_name in (".", ".."):
        return None
    fname = os.path.basename(raw_name)
    base_dir = os.path.abspath(_get_base_dir(file_type))
    clean_sub = str(subfolder or "").replace("\\", "/").strip("/")
    if clean_sub:
        raw_parts = [p for p in clean_sub.split("/") if p]
        if any(p in (".", "..") for p in raw_parts):
            return None
        target_dir = os.path.abspath(os.path.join(base_dir, *raw_parts))
    else:
        target_dir = base_dir

    if os.path.commonpath([base_dir, target_dir]) != base_dir:
        return None
    full_path = os.path.abspath(os.path.join(target_dir, fname))
    if os.path.commonpath([base_dir, full_path]) != base_dir:
        return None
    return full_path


def resolve_card_image(card: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None, str]:
    """按优先级解析卡片当前可用图片路径：
    1) 原始主文件（通常是 temp 一采图，带原始分辨率与元数据）
    2) 已另存的正式原图留档（output 目录）
    3) 已放大生成的 4K 成品图（output 目录，原图缓存过期时的只读/兜底图）
    返回 (full_path, ref_info_dict, source_kind)
    """
    if not isinstance(card, dict):
        return None, None, "missing"

    fname = str(card.get("filename") or "").strip()
    sub = str(card.get("subfolder") or "").strip()
    ftype = str(card.get("type") or "temp").strip()
    if fname:
        p = resolve_safe_image_path(fname, sub, ftype)
        if p and os.path.isfile(p):
            return p, {
                "filename": fname,
                "subfolder": sub,
                "type": ftype,
                "width": int(card.get("width") or 0),
                "height": int(card.get("height") or 0),
            }, "temp" if ftype == "temp" else "saved_original"

    saved_ref = card.get("saved_original_image")
    if isinstance(saved_ref, dict) and saved_ref.get("filename"):
        p = resolve_safe_image_path(
            saved_ref.get("filename", ""),
            saved_ref.get("subfolder", ""),
            saved_ref.get("type", "output"),
        )
        if p and os.path.isfile(p):
            return p, {
                "filename": str(saved_ref.get("filename") or ""),
                "subfolder": str(saved_ref.get("subfolder") or ""),
                "type": str(saved_ref.get("type") or "output"),
                "width": int(saved_ref.get("width") or card.get("width") or 0),
                "height": int(saved_ref.get("height") or card.get("height") or 0),
            }, "saved_original"

    up_ref = card.get("upscaled_image")
    if isinstance(up_ref, dict) and up_ref.get("filename"):
        p = resolve_safe_image_path(
            up_ref.get("filename", ""),
            up_ref.get("subfolder", ""),
            up_ref.get("type", "output"),
        )
        if p and os.path.isfile(p):
            return p, {
                "filename": str(up_ref.get("filename") or ""),
                "subfolder": str(up_ref.get("subfolder") or ""),
                "type": str(up_ref.get("type") or "output"),
                "width": int(up_ref.get("width") or 0),
                "height": int(up_ref.get("height") or 0),
            }, "upscaled_fallback"

    return None, None, "missing"


def parse_cards_state(cards_json: str | dict[str, Any] | None) -> dict[str, Any]:
    """解析并规范化卡池 JSON 状态。"""
    if isinstance(cards_json, dict):
        data = cards_json
    else:
        raw = str(cards_json or "").strip()
        if not raw:
            return {"cards": []}
        try:
            data = json.loads(raw)
        except Exception:
            return {"cards": []}

    if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
        return {"cards": []}

    cards: list[dict[str, Any]] = []
    for raw_card in data["cards"]:
        if not isinstance(raw_card, dict):
            continue
        filename = str(raw_card.get("filename") or "").strip()
        if not filename:
            continue
        card_entry: dict[str, Any] = {
            "id": str(raw_card.get("id") or f"c_{uuid.uuid4().hex[:8]}"),
            "filename": filename,
            "subfolder": str(raw_card.get("subfolder") or ""),
            "type": str(raw_card.get("type") or "temp"),
            "width": int(raw_card.get("width") or 0),
            "height": int(raw_card.get("height") or 0),
            "prompt_text": str(raw_card.get("prompt_text") or ""),
            "lora_snapshot": str(raw_card.get("lora_snapshot") or ""),
            "created_at": str(raw_card.get("created_at") or ""),
            "selected": bool(raw_card.get("selected", False)),
            "saved_original": bool(raw_card.get("saved_original", False)),
            "upscaled": bool(raw_card.get("upscaled", False)),
        }
        saved_info = _sanitize_image_ref(raw_card.get("saved_original_image"), default_type="output")
        if saved_info is not None:
            card_entry["saved_original"] = True
            card_entry["saved_original_image"] = saved_info
        up_info = _sanitize_upscaled_image(raw_card.get("upscaled_image"))
        if up_info is not None:
            card_entry["upscaled_image"] = up_info
        cards.append(card_entry)
    return {"cards": cards}


def trim_pool_cards(cards: list[dict[str, Any]], max_pool_size: int) -> list[dict[str, Any]]:
    """按上限裁剪卡池（最新在前、最老在后），优先从尾部淘汰未选中卡。"""
    limit = max(1, int(max_pool_size))
    result = list(cards)
    while len(result) > limit:
        remove_idx = next((i for i in range(len(result) - 1, -1, -1) if not result[i].get("selected")), None)
        if remove_idx is None:
            remove_idx = len(result) - 1
        result.pop(remove_idx)
    return result


def load_shared_pool_cards(pool_id: int = 1) -> list[dict[str, Any]]:
    path = get_shared_pool_file_path(pool_id)
    with _POOL_LOCK:
        if not os.path.isfile(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return parse_cards_state(data).get("cards", [])
        except Exception:
            return []


def save_shared_pool_cards(cards: list[dict[str, Any]], pool_id: int = 1) -> list[dict[str, Any]]:
    cleaned = parse_cards_state({"cards": cards if isinstance(cards, list) else []}).get("cards", [])
    path = get_shared_pool_file_path(pool_id)
    tmp_path = f"{path}.tmp"
    with _POOL_LOCK:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"cards": cleaned}, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    return cleaned


def append_shared_pool_cards(
    pool_id: int, new_cards: list[dict[str, Any]], max_pool_size: int = 24
) -> list[dict[str, Any]]:
    with _POOL_LOCK:
        cur = load_shared_pool_cards(pool_id)
        existing_ids = {c.get("id") for c in cur}
        to_prepend = [c for c in reversed(new_cards) if c.get("id") and c.get("id") not in existing_ids]
        merged = trim_pool_cards(to_prepend + cur, max(int(max_pool_size or 16), 24))
        return save_shared_pool_cards(merged, pool_id)


def mark_shared_pool_upscaled(
    pool_id: int, card_ids: list[str], auto_uncheck: bool = True
) -> list[dict[str, Any]]:
    id_set = set(card_ids or [])
    if not id_set:
        return load_shared_pool_cards(pool_id)
    with _POOL_LOCK:
        cur = load_shared_pool_cards(pool_id)
        changed = False
        for c in cur:
            if c.get("id") in id_set:
                c["upscaled"] = True
                if auto_uncheck:
                    c["selected"] = False
                changed = True
        if changed:
            return save_shared_pool_cards(cur, pool_id)
        return cur


def attach_shared_pool_upscaled_image(
    pool_id: int, card_id: str, img_info: dict[str, Any], auto_uncheck: bool = True
) -> list[dict[str, Any]]:
    sanitized = _sanitize_upscaled_image(img_info)
    if not sanitized or not card_id:
        return load_shared_pool_cards(pool_id)
    with _POOL_LOCK:
        cur = load_shared_pool_cards(pool_id)
        changed = False
        for c in cur:
            if c.get("id") == card_id:
                c["upscaled"] = True
                c["upscaled_image"] = sanitized
                if auto_uncheck:
                    c["selected"] = False
                changed = True
        if changed:
            return save_shared_pool_cards(cur, pool_id)
        return cur


def attach_shared_pool_saved_original(
    pool_id: int, card_id: str, img_info: dict[str, Any]
) -> list[dict[str, Any]]:
    sanitized = _sanitize_image_ref(img_info, default_type="output")
    if not sanitized or not card_id:
        return load_shared_pool_cards(pool_id)
    with _POOL_LOCK:
        cur = load_shared_pool_cards(pool_id)
        changed = False
        for c in cur:
            if c.get("id") == card_id:
                c["saved_original"] = True
                c["saved_original_image"] = sanitized
                changed = True
        if changed:
            return save_shared_pool_cards(cur, pool_id)
        return cur


def load_image_tensor(image_path: str):
    """将本地图片读取为 ComfyUI 标准 [1, H, W, 3] float32 Tensor。"""
    if torch is None:
        raise RuntimeError("torch is required to load image tensor")
    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img)
        rgb = img.convert("RGB")
        arr = np.array(rgb).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


def save_original_to_output(
    filename: str,
    subfolder: str = "",
    file_type: str = "temp",
    prefix: str | None = None,
) -> dict[str, Any]:
    """将池内临时原图无损另存到 output 正式目录（保留 PNG 元数据）。"""
    src_path = resolve_safe_image_path(filename, subfolder, file_type)
    if not src_path or not os.path.isfile(src_path):
        raise FileNotFoundError(f"原图文件不存在或已失效: {filename}")

    output_base = os.path.abspath(_get_base_dir("output"))
    date_str = datetime.now().strftime("%Y-%m-%d")
    base_prefix = (prefix or _SAVE_ORIGINAL_PREFIX).strip().replace("\\", "/").strip("/") or _SAVE_ORIGINAL_PREFIX
    rel_sub = f"{base_prefix}/{date_str}"
    dest_dir = os.path.abspath(os.path.join(output_base, *rel_sub.split("/")))
    os.makedirs(dest_dir, exist_ok=True)

    stem, ext = os.path.splitext(os.path.basename(src_path))
    ext = ext or ".png"
    dest_name = f"Anima_原图_{stem}{ext}"
    dest_path = os.path.join(dest_dir, dest_name)
    counter = 1
    while os.path.exists(dest_path):
        dest_name = f"Anima_原图_{stem}_{counter:02d}{ext}"
        dest_path = os.path.join(dest_dir, dest_name)
        counter += 1

    shutil.copy2(src_path, dest_path)
    w, h = 0, 0
    try:
        with Image.open(dest_path) as im:
            w, h = im.size
    except Exception:
        pass
    return {
        "filename": dest_name,
        "subfolder": rel_sub,
        "type": "output",
        "width": int(w),
        "height": int(h),
        "saved_path": dest_path,
    }


def _save_batch_to_temp(images, filename_prefix: str, prompt=None, extra_pnginfo=None) -> list[dict[str, Any]]:
    """使用 ComfyUI PreviewImage 机制保存批次图片到 temp/anima_pool/。"""
    clean_prefix = (filename_prefix or "AnimaPool").strip().replace("\\", "/").strip("/")
    if not clean_prefix:
        clean_prefix = "AnimaPool"
    full_prefix = f"{_POOL_SUBDIR}/{clean_prefix}"

    if comfy_nodes is not None and hasattr(comfy_nodes, "PreviewImage"):
        previewer = comfy_nodes.PreviewImage()
        res = previewer.save_images(
            images,
            filename_prefix=full_prefix,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
        )
        return list(res.get("ui", {}).get("images") or [])

    # 离线单测兜底路径
    temp_dir = os.path.abspath(os.path.join(_get_base_dir("temp"), _POOL_SUBDIR))
    os.makedirs(temp_dir, exist_ok=True)
    rand_tag = "".join(random.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(5))
    results: list[dict[str, Any]] = []
    for idx, img_tensor in enumerate(images):
        arr = img_tensor.cpu().numpy() if hasattr(img_tensor, "cpu") else np.asarray(img_tensor)
        pil_img = Image.fromarray(np.clip(255.0 * arr, 0, 255).astype(np.uint8))
        fname = f"{os.path.basename(clean_prefix)}_temp_{rand_tag}_{idx + 1:05d}_.png"
        pil_img.save(os.path.join(temp_dir, fname), compress_level=1)
        results.append({"filename": fname, "subfolder": _POOL_SUBDIR, "type": "temp"})
    return results


class AnimaCardPoolSender:
    """将 Stage 1 抽卡结果（支持多张 batch 与多次队列连抽）连同完整正向词送入前端选图池。"""

    NAME = "AnimaCardPoolSender"
    CATEGORY = "Anima CardPool"
    OUTPUT_NODE = True
    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "send_to_pool"
    DESCRIPTION = (
        "抽卡入池发送器：保存本轮抽到的所有原图到临时区，并连同完整正向提示词"
        "推送到同 pool_id 的「抽卡选图放大器」中供多选放大。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "positive_text": ("STRING", {"forceInput": True}),
                "pool_id": ("INT", {"default": 1, "min": 1, "max": 99, "step": 1}),
                "max_pool_size": ("INT", {"default": 16, "min": 2, "max": 64, "step": 1}),
                "filename_prefix": ("STRING", {"default": "AnimaPool"}),
            },
            "optional": {
                "lora_stack": ("LORA_STACK",),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    def send_to_pool(
        self,
        images,
        positive_text: str,
        pool_id: int = 1,
        max_pool_size: int = 16,
        filename_prefix: str = "AnimaPool",
        lora_stack=None,
        prompt=None,
        extra_pnginfo=None,
    ):
        saved_infos = _save_batch_to_temp(
            images,
            filename_prefix=filename_prefix,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
        )

        batch_len = len(images)
        height = int(images.shape[1]) if hasattr(images, "shape") and len(images.shape) >= 3 else 0
        width = int(images.shape[2]) if hasattr(images, "shape") and len(images.shape) >= 3 else 0
        now_ms = int(time.time() * 1000)
        created_at = datetime.now().strftime("%H:%M:%S")
        prompt_str = str(positive_text or "").strip()
        lora_snapshot_str = serialize_lora_stack(lora_stack)

        new_cards: list[dict[str, Any]] = []
        for idx, info in enumerate(saved_infos):
            if idx >= batch_len:
                break
            new_cards.append({
                "id": f"c_{now_ms}_{idx}_{uuid.uuid4().hex[:4]}",
                "filename": info["filename"],
                "subfolder": info.get("subfolder", ""),
                "type": info.get("type", "temp"),
                "width": width,
                "height": height,
                "prompt_text": prompt_str,
                "lora_snapshot": lora_snapshot_str,
                "created_at": created_at,
                "selected": False,
                "saved_original": False,
                "upscaled": False,
            })

        if new_cards:
            append_shared_pool_cards(int(pool_id), new_cards, max_pool_size=max(int(max_pool_size), 24))

        server_inst = getattr(PromptServer, "instance", None) if PromptServer is not None else None
        if server_inst is not None:
            server_inst.send_sync(
                "anima-card-pool-append",
                {
                    "pool_id": int(pool_id),
                    "max_pool_size": int(max_pool_size),
                    "items": new_cards,
                },
            )

        return {"ui": {"images": saved_infos}, "result": (images,)}


class AnimaCardPoolPicker:
    """多卡选图池：展示抽卡缩略图，将勾选的 1~N 张原图与各自绑定的正向词、LoRA 快照作为列表输出给 4K 放大链。"""

    NAME = "AnimaCardPoolPicker"
    CATEGORY = "Anima CardPool"
    RETURN_TYPES = ("IMAGE", "STRING", "INT", "STRING")
    RETURN_NAMES = ("images", "positive_texts", "selected_count", "lora_snapshots")
    OUTPUT_IS_LIST = (True, True, False, True)
    FUNCTION = "pick_cards"
    DESCRIPTION = (
        "抽卡选图放大器：支持从多批/连抽卡池中勾选任意 1 张或多张满意的原图，"
        "逐张串行送入 4K 放大重绘（每张自动匹配其抽卡时的正向提示词与 LoRA 快照）。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "pool_id": ("INT", {"default": 1, "min": 1, "max": 99, "step": 1}),
                "auto_uncheck": ("BOOLEAN", {"default": True}),
                "cards_json": (
                    "STRING",
                    {
                        "default": _DEFAULT_POOL_JSON,
                        "multiline": False,
                    },
                ),
                "use_card_lora": ("BOOLEAN", {"default": True}),
            },
            "hidden": {
                "unique_id": "UNIQUE_ID",
            },
        }

    @classmethod
    def IS_CHANGED(
        cls,
        pool_id=1,
        auto_uncheck=True,
        cards_json=_DEFAULT_POOL_JSON,
        use_card_lora=True,
        unique_id=None,
    ):
        state = parse_cards_state(cards_json)
        selected = [c for c in state["cards"] if c.get("selected")]
        if not selected:
            return float("NaN")
        sig_items = []
        for c in selected:
            r_path, r_info, r_src = resolve_card_image(c)
            sig_items.append((
                c["id"],
                (r_info or c).get("filename", ""),
                (r_info or c).get("subfolder", ""),
                (r_info or c).get("type", ""),
                r_src,
                c["prompt_text"],
                c.get("lora_snapshot", "") if use_card_lora else "",
            ))
        raw = json.dumps(
            {"pool_id": int(pool_id), "use_card_lora": bool(use_card_lora), "items": sig_items},
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def pick_cards(
        self,
        pool_id: int = 1,
        auto_uncheck: bool = True,
        cards_json: str = _DEFAULT_POOL_JSON,
        use_card_lora: bool = True,
        unique_id=None,
    ):
        state = parse_cards_state(cards_json)
        selected_cards = [c for c in state["cards"] if c.get("selected")]

        if not selected_cards:
            raise ValueError(
                "请先在「抽卡选图放大器」中至少勾选 1 张要放大的原图，再运行 4K 放大！"
            )

        out_images = []
        out_prompts: list[str] = []
        out_loras: list[str] = []
        missing_files: list[str] = []

        for card in selected_cards:
            full_path, resolved_info, src_kind = resolve_card_image(card)
            if not full_path or not os.path.isfile(full_path):
                missing_files.append(card["filename"])
                continue
            if src_kind == "upscaled_fallback":
                logger.info(
                    "[AnimaCardPool] 卡片 %s 原临时缓存已过期，回退读取已存成品图: %s",
                    card.get("id"),
                    full_path,
                )
            elif src_kind == "saved_original" and card.get("type", "temp") == "temp":
                logger.info(
                    "[AnimaCardPool] 卡片 %s 原临时缓存已过期，自动切换读取留档原图: %s",
                    card.get("id"),
                    full_path,
                )
            out_images.append(load_image_tensor(full_path))
            out_prompts.append(card.get("prompt_text", ""))
            out_loras.append(card.get("lora_snapshot", "") if use_card_lora else "")

        if missing_files:
            raise FileNotFoundError(
                "选中的原图与已存成品图均已失效（可能被清理或手动删除）："
                + ", ".join(missing_files)
            )

        card_ids = [c["id"] for c in selected_cards]
        mark_shared_pool_upscaled(int(pool_id), card_ids, bool(auto_uncheck))

        server_inst = getattr(PromptServer, "instance", None) if PromptServer is not None else None
        if server_inst is not None:
            server_inst.send_sync(
                "anima-card-pool-mark-upscaled",
                {
                    "node_id": unique_id,
                    "pool_id": int(pool_id),
                    "card_ids": card_ids,
                    "auto_uncheck": bool(auto_uncheck),
                },
            )

        return (out_images, out_prompts, len(out_images), out_loras)


class AnimaCardPoolLoraApplier:
    """按选图池卡片的 LoRA 快照动态挂载对应 LoRA（无快照或关闭开关时平滑回退到当前面板 LoRA）。"""

    NAME = "AnimaCardPoolLoraApplier"
    CATEGORY = "Anima CardPool"
    RETURN_TYPES = ("MODEL", "CLIP")
    RETURN_NAMES = ("MODEL", "CLIP")
    FUNCTION = "apply_snapshot"
    DESCRIPTION = (
        "卡池 LoRA 快照应用器：从纯底模与基础 CLIP 出发，按选中卡片抽卡时记录的 LoRA 快照逐张重建"
        " MODEL 与 CLIP；旧卡或关闭随卡 LoRA 时自动回退到 fallback_model / fallback_clip。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "clip": ("CLIP",),
                "lora_snapshot": ("STRING", {"forceInput": True}),
            },
            "optional": {
                "fallback_model": ("MODEL",),
                "fallback_clip": ("CLIP",),
            },
        }

    def apply_snapshot(
        self,
        model,
        clip,
        lora_snapshot: str = "",
        fallback_model=None,
        fallback_clip=None,
    ):
        has_snapshot, items = parse_lora_snapshot(lora_snapshot)
        if not has_snapshot:
            return (
                fallback_model if fallback_model is not None else model,
                fallback_clip if fallback_clip is not None else clip,
            )

        if not items:
            return (model, clip)

        entries: list[dict[str, Any]] = []
        for item in items:
            abs_path = _resolve_snapshot_lora_path(item["name"], item.get("path", ""))
            if not abs_path or not os.path.isfile(abs_path):
                raise FileNotFoundError(f"放大所需的快照 LoRA 文件不存在: {item['name']}")
            entries.append({
                "name": item["name"],
                "absolute_path": abs_path,
                "input_path": abs_path,
                "model_strength": float(item["model_strength"]),
                "clip_strength": float(item["clip_strength"]),
                "lbw": None,
                "trigger_words": [],
            })

        lm_loader = _get_lm_loader_module()
        if lm_loader is not None and hasattr(lm_loader, "_apply_entries") and hasattr(lm_loader, "detect_nunchaku_model_kind"):
            nunchaku_kind = lm_loader.detect_nunchaku_model_kind(model)
            out_model, out_clip, _, _ = lm_loader._apply_entries(model, clip, entries, nunchaku_kind)
            return (out_model, out_clip)

        if comfy is None:
            raise RuntimeError("comfy runtime is required to apply snapshot LoRAs")

        out_model, out_clip = model, clip
        for entry in entries:
            lora_sd = comfy.utils.load_torch_file(entry["absolute_path"], safe_load=True)
            out_model, out_clip = comfy.sd.load_lora_for_models(
                out_model,
                out_clip,
                lora_sd,
                entry["model_strength"],
                entry["clip_strength"],
            )
        return (out_model, out_clip)


NODE_CLASS_MAPPINGS = {
    "AnimaCardPoolSender": AnimaCardPoolSender,
    "AnimaCardPoolPicker": AnimaCardPoolPicker,
    "AnimaCardPoolLoraApplier": AnimaCardPoolLoraApplier,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "AnimaCardPoolSender": "抽卡入池发送器 (Anima)",
    "AnimaCardPoolPicker": "抽卡选图放大器 (Anima)",
    "AnimaCardPoolLoraApplier": "卡池 LoRA 快照应用器 (Anima)",
}
