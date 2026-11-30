# -*- coding: utf-8 -*-
"""ANIMA12 输出图库服务端能力：
1. 增量扫描 output/图片/Anima/ANIMA12 目录，按日期子目录、规格（4K/2K/原图）、画幅比例、前缀分类统计；
2. 生成并磁盘缓存轻量化 WebP 缩略图（/anima-mobile/thumb），避免手机端直接加载 15MB+ 4K 原图卡顿/OOM；
3. 按需解析 PNG 元数据（正向提示词、负向词、LoRA、采样参数），供手机看图器查看与一键复用。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from typing import Any

from aiohttp import web
from PIL import Image, ImageOps

from .nodes import _get_base_dir

logger = logging.getLogger(__name__)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_GALLERY_SUBPATH = ("图片", "Anima", "ANIMA12")
_THUMB_SUBDIR = "anima_gallery_thumbs"
_INDEX_CACHE_FILE = "_gallery_index.json"
_GALLERY_LOCK = threading.RLock()
_INDEX_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_DISK_CACHE_LOADED = False
_LORA_TAG_RE = re.compile(r"<lora:([^:>]+):([0-9.\-]+)>")


def _load_disk_index_once() -> None:
    global _DISK_CACHE_LOADED
    if _DISK_CACHE_LOADED:
        return
    _DISK_CACHE_LOADED = True
    try:
        idx_path = os.path.join(get_thumb_cache_dir(), _INDEX_CACHE_FILE)
        if not os.path.isfile(idx_path):
            return
        with open(idx_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return
        for rel_path, rec in raw.items():
            if isinstance(rec, dict) and isinstance(rec.get("entry"), dict):
                _INDEX_CACHE[rel_path] = (
                    int(rec.get("mtime_ns") or 0),
                    int(rec.get("size") or 0),
                    rec["entry"],
                )
    except Exception:
        pass


def _save_disk_index() -> None:
    try:
        idx_path = os.path.join(get_thumb_cache_dir(), _INDEX_CACHE_FILE)
        tmp_path = f"{idx_path}.{os.getpid()}.tmp"
        payload = {
            rel: {"mtime_ns": m_ns, "size": sz, "entry": ent}
            for rel, (m_ns, sz, ent) in _INDEX_CACHE.items()
        }
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, idx_path)
    except Exception:
        pass


def get_gallery_root() -> str:
    out_dir = os.path.abspath(_get_base_dir("output"))
    return os.path.abspath(os.path.join(out_dir, *_GALLERY_SUBPATH))


def get_thumb_cache_dir() -> str:
    temp_dir = os.path.abspath(_get_base_dir("temp"))
    tdir = os.path.abspath(os.path.join(temp_dir, _THUMB_SUBDIR))
    os.makedirs(tdir, exist_ok=True)
    return tdir


def resolve_gallery_file(rel_path: str) -> tuple[str | None, str]:
    """安全解析相对于 ANIMA12 根目录的图片路径，防止路径穿越。"""
    raw = str(rel_path or "").replace("\\", "/").strip().lstrip("/")
    if not raw:
        return None, ""
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None, ""
    norm_rel = "/".join(parts)
    ext = os.path.splitext(norm_rel)[1].lower()
    if ext not in _IMAGE_EXTS:
        return None, ""

    root = get_gallery_root()
    if not os.path.isdir(root):
        return None, ""
    full = os.path.abspath(os.path.join(root, *parts))
    try:
        if os.path.commonpath([root, full]) != root:
            return None, ""
    except ValueError:
        return None, ""
    if not os.path.isfile(full):
        return None, ""
    return full, norm_rel


def classify_ratio(w: int, h: int) -> str:
    if not w or not h:
        return "other"
    r = w / h
    if r <= 0.506:
        return "9:20"
    if r <= 0.656:
        return "9:16"
    if r <= 0.875:
        return "3:4"
    if r <= 1.167:
        return "1:1"
    if r <= 1.556:
        return "4:3"
    if r <= 2.0:
        return "16:9"
    return "20:9"


def classify_tier(w: int, h: int) -> str:
    max_dim = max(int(w or 0), int(h or 0))
    if max_dim >= 3000:
        return "4k"
    if max_dim >= 1800:
        return "2k"
    return "orig"


def extract_prefix(filename: str) -> str:
    if filename.startswith("Anima_4K"):
        return "Anima_4K"
    if filename.startswith("平涂"):
        return "平涂"
    if filename.startswith("4K_"):
        return "4K"
    if filename.startswith("2K_"):
        return "2K"
    if filename.startswith("%_"):
        return "%"
    stem = os.path.splitext(filename)[0]
    head = stem.split("_")[0].strip() if "_" in stem else stem
    return (head or "其他")[:16]


def scan_gallery() -> dict[str, Any]:
    root = get_gallery_root()
    if not os.path.isdir(root):
        return {
            "root_dir": root,
            "total": 0,
            "items": [],
            "facets": {"folders": [], "tiers": {}, "ratios": {}, "prefixes": []},
        }

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    with _GALLERY_LOCK:
        _load_disk_index_once()
        cache_dirty = False
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted([d for d in dirnames if not d.startswith(".")])
            rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
            if rel_dir == ".":
                rel_dir = ""
            folder_label = rel_dir if rel_dir else "根目录"
            sub_parts = ["图片", "Anima", "ANIMA12"]
            if rel_dir:
                sub_parts.append(rel_dir)
            subfolder = "/".join(sub_parts)

            for fname in filenames:
                if fname.startswith("."):
                    continue
                ext = os.path.splitext(fname)[1].lower()
                if ext not in _IMAGE_EXTS:
                    continue
                fp = os.path.join(dirpath, fname)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue

                rel_path = f"{rel_dir}/{fname}" if rel_dir else fname
                seen_keys.add(rel_path)
                mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
                size_bytes = int(st.st_size)

                cached = _INDEX_CACHE.get(rel_path)
                if cached and cached[0] == mtime_ns and cached[1] == size_bytes:
                    items.append(cached[2])
                    continue

                w, h = 0, 0
                try:
                    with Image.open(fp) as im:
                        w, h = im.size
                        if ext in (".jpg", ".jpeg", ".webp"):
                            try:
                                exif = im.getexif()
                                if exif and exif.get(274) in (6, 8):
                                    w, h = h, w
                            except Exception:
                                pass
                except Exception:
                    pass

                mtime_ms = int(st.st_mtime * 1000)
                date_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                entry = {
                    "rel_path": rel_path,
                    "filename": fname,
                    "folder": folder_label,
                    "subfolder": subfolder,
                    "type": "output",
                    "width": int(w),
                    "height": int(h),
                    "ratio": classify_ratio(w, h),
                    "tier": classify_tier(w, h),
                    "prefix": extract_prefix(fname),
                    "size_bytes": size_bytes,
                    "mtime": mtime_ms,
                    "date_str": date_str,
                }
                _INDEX_CACHE[rel_path] = (mtime_ns, size_bytes, entry)
                cache_dirty = True
                items.append(entry)

        for stale in list(_INDEX_CACHE.keys()):
            if stale not in seen_keys:
                _INDEX_CACHE.pop(stale, None)
                cache_dirty = True

        if cache_dirty:
            _save_disk_index()

    items.sort(key=lambda x: (x["mtime"], x["filename"]), reverse=True)

    folder_counts: dict[str, int] = {}
    tier_counts: dict[str, int] = {"4k": 0, "2k": 0, "orig": 0}
    ratio_counts: dict[str, int] = {}
    prefix_counts: dict[str, int] = {}

    for it in items:
        f = it["folder"]
        folder_counts[f] = folder_counts.get(f, 0) + 1
        t = it["tier"]
        tier_counts[t] = tier_counts.get(t, 0) + 1
        r = it["ratio"]
        ratio_counts[r] = ratio_counts.get(r, 0) + 1
        p = it["prefix"]
        prefix_counts[p] = prefix_counts.get(p, 0) + 1

    folders_sorted = sorted(
        [{"name": k, "count": v} for k, v in folder_counts.items()],
        key=lambda x: (x["name"] == "根目录", x["name"]),
        reverse=True,
    )
    prefixes_sorted = sorted(
        [{"name": k, "count": v} for k, v in prefix_counts.items()],
        key=lambda x: x["count"],
        reverse=True,
    )

    return {
        "root_dir": root,
        "total": len(items),
        "items": items,
        "facets": {
            "folders": folders_sorted,
            "tiers": tier_counts,
            "ratios": ratio_counts,
            "prefixes": prefixes_sorted,
        },
    }


def _create_thumb_sync(full_path: str, rel_path: str, width: int) -> str:
    st = os.stat(full_path)
    mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
    key_raw = f"{rel_path}|{mtime_ns}|{st.st_size}|{width}".encode("utf-8")
    digest = hashlib.sha1(key_raw).hexdigest()

    cache_dir = get_thumb_cache_dir()
    webp_path = os.path.join(cache_dir, f"{digest}.webp")
    if os.path.isfile(webp_path) and os.path.getsize(webp_path) > 0:
        return webp_path

    tmp_path = f"{webp_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with Image.open(full_path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        im.thumbnail((width, width * 3), Image.Resampling.LANCZOS)
        im.save(tmp_path, format="WEBP", quality=82, method=4)
    os.replace(tmp_path, webp_path)
    return webp_path


def _parse_prompt_from_graph(prompt_obj: dict[str, Any], rel_filename: str = "") -> dict[str, Any]:
    positive = ""
    negative = ""
    loras: list[str] = []
    sampler_parts: list[str] = []

    if not isinstance(prompt_obj, dict):
        return {"positive": "", "negative": "", "loras": [], "sampler": ""}

    # 1. 优先读 AnimaCardPoolPicker 选中卡记录
    for node in prompt_obj.values():
        if not isinstance(node, dict):
            continue
        if node.get("class_type") == "AnimaCardPoolPicker":
            raw_cards = (node.get("inputs") or {}).get("cards_json")
            if isinstance(raw_cards, str) and raw_cards.strip():
                try:
                    cobj = json.loads(raw_cards)
                    cards = cobj.get("cards") if isinstance(cobj, dict) else []
                    chosen = next((c for c in (cards or []) if isinstance(c, dict) and c.get("selected")), None)
                    if not chosen and cards:
                        chosen = cards[0]
                    if isinstance(chosen, dict):
                        if chosen.get("prompt_text"):
                            positive = str(chosen.get("prompt_text")).strip()
                        snap = chosen.get("lora_snapshot")
                        if isinstance(snap, str) and snap.strip():
                            try:
                                snap_items = json.loads(snap)
                                for s_it in snap_items:
                                    if isinstance(s_it, dict) and s_it.get("name"):
                                        loras.append(f"{s_it['name']}:{s_it.get('model_strength', 1.0)}")
                            except Exception:
                                pass
                except Exception:
                    pass

    # 2. 查找 anima_v4_prompt / anima_v3_prompt（Wardrobe V6）
    if not positive:
        for node in prompt_obj.values():
            if not isinstance(node, dict):
                continue
            ins = node.get("inputs") or {}
            for key in ("anima_v4_prompt", "anima_v3_prompt"):
                val = ins.get(key)
                if isinstance(val, str) and val.strip():
                    try:
                        parsed = json.loads(val)
                        if isinstance(parsed, dict) and parsed.get("positive"):
                            positive = str(parsed["positive"]).strip()
                            break
                    except Exception:
                        pass
            if positive:
                break

    # 3. 回退到 CLIPTextEncode / CR Text
    clip_texts: list[str] = []
    for nid, node in prompt_obj.items():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        ins = node.get("inputs") or {}
        if ct == "CLIPTextEncode":
            txt = ins.get("text")
            if isinstance(txt, str) and txt.strip():
                low = txt.lower()
                if "worst quality" in low or "lowres" in low:
                    if not negative:
                        negative = txt.strip()
                else:
                    clip_texts.append(txt.strip())
        elif ct == "CR Text" and not positive:
            txt = ins.get("text")
            if isinstance(txt, str) and len(txt.strip()) > 20:
                clip_texts.append(txt.strip())

    if not positive and clip_texts:
        positive = max(clip_texts, key=len)

    # 4. LoRA 提取（AnimaLoraCategorySelector 或 Lora Loader）
    if not loras:
        for node in prompt_obj.values():
            if not isinstance(node, dict):
                continue
            ct = str(node.get("class_type") or "")
            ins = node.get("inputs") or {}
            if ct == "AnimaLoraCategorySelector":
                cats_raw = ins.get("categories_json")
                if isinstance(cats_raw, str) and cats_raw.strip():
                    try:
                        cats = json.loads(cats_raw).get("categories") or []
                        for cat in cats:
                            for it in (cat.get("items") or []):
                                if it.get("active") and it.get("name"):
                                    loras.append(f"{it['name']}:{it.get('strength', 1.0)}")
                    except Exception:
                        pass
            elif "Lora Loader" in ct:
                txt = str(ins.get("text") or ins.get("__lm_autocomplete_meta_text") or "")
                for name, w in _LORA_TAG_RE.findall(txt):
                    loras.append(f"{name}:{w}")

    # 5. 采样参数摘要
    for node in prompt_obj.values():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        ins = node.get("inputs") or {}
        if "KSampler" in ct or "UltimateSDUpscale" in ct:
            parts = []
            if ins.get("steps") is not None:
                parts.append(f"{ins['steps']}步")
            if ins.get("cfg") is not None:
                parts.append(f"CFG {ins['cfg']}")
            if ins.get("sampler_name"):
                parts.append(str(ins["sampler_name"]))
            if ins.get("scheduler"):
                parts.append(str(ins["scheduler"]))
            if ins.get("denoise") is not None:
                parts.append(f"denoise {ins['denoise']}")
            if ins.get("seed") is not None and not isinstance(ins.get("seed"), list):
                parts.append(f"seed {ins['seed']}")
            if parts:
                sampler_parts.append(f"{ct}: " + " · ".join(parts))

    return {
        "positive": positive,
        "negative": negative,
        "loras": loras,
        "sampler": " | ".join(sampler_parts[:2]),
    }


def extract_image_metadata(full_path: str, rel_path: str) -> dict[str, Any]:
    st = os.stat(full_path)
    w, h = 0, 0
    positive = ""
    negative = ""
    loras: list[str] = []
    sampler = ""

    with Image.open(full_path) as im:
        w, h = im.size
        info = getattr(im, "info", {}) or {}
        for key in ("anima_v4_prompt", "anima_v3_prompt"):
            raw = info.get(key)
            if isinstance(raw, str) and raw.strip():
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and obj.get("positive"):
                        positive = str(obj["positive"]).strip()
                        break
                except Exception:
                    pass

        prompt_raw = info.get("prompt")
        if isinstance(prompt_raw, str) and prompt_raw.strip():
            try:
                p_obj = json.loads(prompt_raw)
                parsed = _parse_prompt_from_graph(p_obj, os.path.basename(full_path))
                if not positive:
                    positive = parsed["positive"]
                negative = parsed["negative"]
                loras = parsed["loras"]
                sampler = parsed["sampler"]
            except Exception:
                pass

        if not positive and isinstance(info.get("parameters"), str):
            positive = info["parameters"].strip()

    return {
        "rel_path": rel_path,
        "filename": os.path.basename(full_path),
        "width": int(w),
        "height": int(h),
        "ratio": classify_ratio(w, h),
        "tier": classify_tier(w, h),
        "size_bytes": int(st.st_size),
        "date_str": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "positive": positive,
        "negative": negative,
        "loras": loras,
        "sampler": sampler,
    }


def register_gallery_routes(routes: Any) -> None:
    @routes.get("/anima-mobile/api/gallery")
    async def mobile_gallery_list(_request: web.Request) -> web.Response:
        try:
            data = await asyncio.to_thread(scan_gallery)
            return web.json_response({"success": True, **data})
        except Exception as exc:
            logger.exception("Failed to scan ANIMA12 gallery")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.get("/anima-mobile/api/gallery/meta")
    async def mobile_gallery_meta(request: web.Request) -> web.Response:
        rel_path = str(request.rel_url.query.get("path") or "").strip()
        full_path, norm_rel = resolve_gallery_file(rel_path)
        if not full_path:
            return web.json_response({"success": False, "error": "图片不存在或路径无效"}, status=404)
        try:
            meta = await asyncio.to_thread(extract_image_metadata, full_path, norm_rel)
            return web.json_response({"success": True, "meta": meta})
        except Exception as exc:
            logger.exception("Failed to read gallery metadata")
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.get("/anima-mobile/thumb")
    async def mobile_gallery_thumb(request: web.Request) -> web.Response:
        rel_path = str(request.rel_url.query.get("path") or "").strip()
        full_path, norm_rel = resolve_gallery_file(rel_path)
        if not full_path:
            return web.Response(text="Image not found", status=404)
        try:
            w = int(request.rel_url.query.get("w") or 360)
        except Exception:
            w = 360
        w = max(180, min(720, w))
        try:
            thumb_path = await asyncio.to_thread(_create_thumb_sync, full_path, norm_rel, w)
            return web.FileResponse(
                thumb_path,
                headers={
                    "Content-Type": "image/webp",
                    "Cache-Control": "public, max-age=604800",
                },
            )
        except Exception as exc:
            logger.warning("Thumbnail fallback to original for %s: %s", norm_rel, exc)
            return web.FileResponse(full_path, headers={"Cache-Control": "public, max-age=3600"})
