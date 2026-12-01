# -*- coding: utf-8 -*-
"""ANIMA12 & 朋友出图库服务端能力（仅主人端 :8188 注册暴露，朋友端 :8199 彻底隔离拦截）：
1. 增量扫描 output/图片/Anima/ANIMA12（主人）、output/图片/Anima/Friends（朋友留档/4K）
   以及朋友独立抽卡池（pool_id=2）尚未留档的临时图，按目录、规格（4K/2K/原图）、画幅比例、前缀分类统计；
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
from datetime import datetime
from typing import Any

from aiohttp import web
from PIL import Image, ImageOps

from .nodes import _get_base_dir, load_shared_pool_cards, resolve_safe_image_path

logger = logging.getLogger(__name__)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_GALLERY_SUBPATHS: dict[str, tuple[str, ...]] = {
    "mine": ("图片", "Anima", "ANIMA12"),
    "friends": ("图片", "Anima", "Friends"),
}
_THUMB_SUBDIR = "anima_gallery_thumbs"
_INDEX_CACHE_FILE = "_gallery_index_v2.json"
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
        for cache_key, rec in raw.items():
            if isinstance(rec, dict) and isinstance(rec.get("entry"), dict):
                _INDEX_CACHE[cache_key] = (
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
            ck: {"mtime_ns": m_ns, "size": sz, "entry": ent}
            for ck, (m_ns, sz, ent) in _INDEX_CACHE.items()
        }
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, idx_path)
    except Exception:
        pass


def get_gallery_root(source: str = "mine") -> str:
    src = "friends" if str(source or "").strip().lower() == "friends" else "mine"
    out_dir = os.path.abspath(_get_base_dir("output"))
    return os.path.abspath(os.path.join(out_dir, *_GALLERY_SUBPATHS[src]))


def get_thumb_cache_dir() -> str:
    temp_dir = os.path.abspath(_get_base_dir("temp"))
    tdir = os.path.abspath(os.path.join(temp_dir, _THUMB_SUBDIR))
    os.makedirs(tdir, exist_ok=True)
    return tdir


def resolve_gallery_file(rel_path: str, source: str = "mine") -> tuple[str | None, str]:
    """安全解析指定图库来源的图片路径，防止路径穿越与越权读取。"""
    src = str(source or "mine").strip().lower()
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

    if src == "friend_pool":
        if len(parts) != 1:
            return None, ""
        fname = parts[0]
        allowed = fname.startswith("FriendPool_")
        if not allowed:
            try:
                allowed = any(str(c.get("filename") or "") == fname for c in load_shared_pool_cards(2))
            except Exception:
                allowed = False
        if not allowed:
            return None, ""
        full = resolve_safe_image_path(fname, "anima_pool", "temp")
        if not full or not os.path.isfile(full):
            return None, ""
        return full, fname

    if src not in _GALLERY_SUBPATHS:
        return None, ""

    root = get_gallery_root(src)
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
    if filename.startswith("Friend_4K"):
        return "Friend_4K"
    if filename.startswith("Anima_原图"):
        return "原图留档"
    if filename.startswith("FriendPool_"):
        return "朋友抽卡"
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


def _read_image_dims(fp: str, ext: str) -> tuple[int, int]:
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
    return int(w), int(h)


def _scan_output_source(source: str) -> list[dict[str, Any]]:
    root = get_gallery_root(source)
    sub_base = list(_GALLERY_SUBPATHS[source])
    owner_group = "friends" if source == "friends" else "mine"
    folder_prefix = "朋友" if source == "friends" else ""

    if not os.path.isdir(root):
        with _GALLERY_LOCK:
            _load_disk_index_once()
            prefix_key = f"{source}:"
            stale = [k for k in _INDEX_CACHE if k.startswith(prefix_key)]
            if stale:
                for k in stale:
                    _INDEX_CACHE.pop(k, None)
                _save_disk_index()
        return []

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    prefix_key = f"{source}:"

    with _GALLERY_LOCK:
        _load_disk_index_once()
        cache_dirty = False
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted([d for d in dirnames if not d.startswith(".")])
            rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
            if rel_dir == ".":
                rel_dir = ""
            if folder_prefix:
                folder_label = f"{folder_prefix} · {rel_dir}" if rel_dir else f"{folder_prefix} · 根目录"
            else:
                folder_label = rel_dir if rel_dir else "根目录"
            sub_parts = list(sub_base)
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
                cache_key = f"{source}:{rel_path}"
                seen_keys.add(cache_key)
                mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
                size_bytes = int(st.st_size)

                cached = _INDEX_CACHE.get(cache_key)
                if cached and cached[0] == mtime_ns and cached[1] == size_bytes:
                    ent = cached[2]
                    if ent.get("uid") == cache_key and ent.get("owner_group") == owner_group:
                        items.append(ent)
                        continue

                w, h = _read_image_dims(fp, ext)
                mtime_ms = int(st.st_mtime * 1000)
                date_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                entry = {
                    "uid": cache_key,
                    "source": source,
                    "owner_group": owner_group,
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
                _INDEX_CACHE[cache_key] = (mtime_ns, size_bytes, entry)
                cache_dirty = True
                items.append(entry)

        for stale in list(_INDEX_CACHE.keys()):
            if stale.startswith(prefix_key) and stale not in seen_keys:
                _INDEX_CACHE.pop(stale, None)
                cache_dirty = True

        if cache_dirty:
            _save_disk_index()

    return items


def _has_existing_ref(ref: Any) -> bool:
    if not isinstance(ref, dict):
        return False
    fn = str(ref.get("filename") or "").strip()
    if not fn:
        return False
    sub = str(ref.get("subfolder") or "").strip()
    ft = str(ref.get("type") or "output").strip()
    fp = resolve_safe_image_path(fn, sub, ft)
    return bool(fp and os.path.isfile(fp))


def _scan_friend_pool_items() -> list[dict[str, Any]]:
    """补充扫描朋友抽卡池（pool_id=2）中尚未留档/4K 的临时图片，让主人图库直接看到全部朋友出图。"""
    items: list[dict[str, Any]] = []
    try:
        cards = load_shared_pool_cards(2)
    except Exception:
        return items

    seen_files: set[str] = set()
    for card in cards:
        if not isinstance(card, dict):
            continue
        # 若该卡已留档或已 4K 放大并落盘在 Friends 目录，则跳过临时图避免重复
        if _has_existing_ref(card.get("upscaled_image")) or _has_existing_ref(card.get("saved_original_image")):
            continue
        fname = str(card.get("filename") or "").strip()
        if not fname or fname in seen_files:
            continue
        sub = str(card.get("subfolder") or "anima_pool").strip()
        ftype = str(card.get("type") or "temp").strip()
        if ftype != "temp":
            continue
        fp = resolve_safe_image_path(fname, sub, ftype)
        if not fp or not os.path.isfile(fp):
            continue
        seen_files.add(fname)
        try:
            st = os.stat(fp)
        except OSError:
            continue

        ext = os.path.splitext(fname)[1].lower()
        w = int(card.get("width") or 0)
        h = int(card.get("height") or 0)
        if w <= 0 or h <= 0:
            w, h = _read_image_dims(fp, ext)

        mtime_ms = int(st.st_mtime * 1000)
        date_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
        items.append({
            "uid": f"friend_pool:{fname}",
            "source": "friend_pool",
            "owner_group": "friends",
            "rel_path": fname,
            "filename": fname,
            "folder": "朋友 · 抽卡池(未留档)",
            "subfolder": sub,
            "type": "temp",
            "width": int(w),
            "height": int(h),
            "ratio": classify_ratio(w, h),
            "tier": classify_tier(w, h),
            "prefix": extract_prefix(fname),
            "size_bytes": int(st.st_size),
            "mtime": mtime_ms,
            "date_str": date_str,
        })
    return items


def _build_facets(items: list[dict[str, Any]]) -> dict[str, Any]:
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
        key=lambda x: (x["name"] == "根目录", x["name"].startswith("朋友 ·"), x["name"]),
        reverse=True,
    )
    prefixes_sorted = sorted(
        [{"name": k, "count": v} for k, v in prefix_counts.items()],
        key=lambda x: x["count"],
        reverse=True,
    )
    return {
        "folders": folders_sorted,
        "tiers": tier_counts,
        "ratios": ratio_counts,
        "prefixes": prefixes_sorted,
    }


def scan_gallery(source: str = "mine") -> dict[str, Any]:
    src = str(source or "mine").strip().lower()
    if src not in ("mine", "friends", "all"):
        src = "mine"

    mine_items = _scan_output_source("mine")
    friends_items = _scan_output_source("friends") + _scan_friend_pool_items()

    if src == "friends":
        items = friends_items
        root = get_gallery_root("friends")
    elif src == "all":
        items = mine_items + friends_items
        root = os.path.dirname(get_gallery_root("mine"))
    else:
        items = mine_items
        root = get_gallery_root("mine")

    items.sort(key=lambda x: (x["mtime"], x["filename"]), reverse=True)

    return {
        "root_dir": root,
        "source": src,
        "total": len(items),
        "counts": {
            "mine": len(mine_items),
            "friends": len(friends_items),
            "all": len(mine_items) + len(friends_items),
        },
        "items": items,
        "facets": _build_facets(items),
    }


def _create_thumb_sync(full_path: str, cache_key: str, width: int) -> str:
    st = os.stat(full_path)
    mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
    key_raw = f"{cache_key}|{mtime_ns}|{st.st_size}|{width}".encode("utf-8")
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
    for _nid, node in prompt_obj.items():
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
    async def mobile_gallery_list(request: web.Request) -> web.Response:
        source = str(request.rel_url.query.get("source") or "mine").strip().lower()
        try:
            data = await asyncio.to_thread(scan_gallery, source)
            return web.json_response({"success": True, **data})
        except Exception as exc:
            logger.exception("Failed to scan gallery (%s)", source)
            return web.json_response({"success": False, "error": str(exc)}, status=500)

    @routes.get("/anima-mobile/api/gallery/meta")
    async def mobile_gallery_meta(request: web.Request) -> web.Response:
        rel_path = str(request.rel_url.query.get("path") or "").strip()
        source = str(request.rel_url.query.get("source") or "mine").strip().lower()
        full_path, norm_rel = resolve_gallery_file(rel_path, source)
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
        source = str(request.rel_url.query.get("source") or "mine").strip().lower()
        full_path, norm_rel = resolve_gallery_file(rel_path, source)
        if not full_path:
            return web.Response(text="Image not found", status=404)
        try:
            w = int(request.rel_url.query.get("w") or 360)
        except Exception:
            w = 360
        w = max(180, min(720, w))
        cache_key = f"{source}:{norm_rel}"
        try:
            thumb_path = await asyncio.to_thread(_create_thumb_sync, full_path, cache_key, w)
            return web.FileResponse(
                thumb_path,
                headers={
                    "Content-Type": "image/webp",
                    "Cache-Control": "public, max-age=604800",
                },
            )
        except Exception as exc:
            logger.warning("Thumbnail fallback to original for %s: %s", cache_key, exc)
            return web.FileResponse(full_path, headers={"Cache-Control": "public, max-age=3600"})
