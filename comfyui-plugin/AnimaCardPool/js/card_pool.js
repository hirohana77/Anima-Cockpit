import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const PICKER_TYPE = "AnimaCardPoolPicker";
const STYLE_ID = "acp-card-pool-styles-v2";
const PREFS_KEY = "anima_card_pool_cockpit_prefs_v1";
const LORA_RECIPES_KEY = "anima_card_pool_lora_recipes_v1";
const LORA_RECIPES_DIRTY_KEY = "anima_card_pool_lora_recipes_dirty_v1";
const MIN_WIDTH = 820;
const DEFAULT_WIDTH = 960;
const DEFAULT_HEIGHT = 740;

const STAGE1_GROUP_NAME = "① 原图抽卡（只跑前半段）";
const STAGE2_GROUP_NAME = "② 4K 放大重绘（抽到满意点这里）";

const FRAME_RATIOS = [
  { key: "9:20", full: "9:20 (Mobile Wallpaper)", w: 720, h: 1600, label: "9:20", desc: "手机竖屏壁纸 1080×2400" },
  { key: "9:16", full: "9:16 (Portrait Widescreen)", w: 720, h: 1280, label: "9:16" },
  { key: "3:4", full: "3:4 (Portrait Standard)", w: 864, h: 1152, label: "3:4" },
  { key: "1:1", full: "1:1 (Square)", w: 1024, h: 1024, label: "1:1" },
  { key: "16:9", full: "16:9 (Widescreen)", w: 1280, h: 720, label: "16:9" },
  { key: "20:9", full: "20:9 (Mobile Landscape)", w: 1600, h: 720, label: "20:9", desc: "手机横屏壁纸 2400×1080" },
  { key: "4:3", full: "4:3 (Standard)", w: 1152, h: 864, label: "4:3" },
];

function calc4kDim(w, h, maxEdge = 3840) {
  if (!w || !h) return "";
  if (h > w) return `${Math.round((w / h) * maxEdge)}×${maxEdge}`;
  if (w > h) return `${maxEdge}×${Math.round((h / w) * maxEdge)}`;
  return `${maxEdge}×${maxEdge}`;
}

const NSFW_LEVELS = [
  { key: "sfw", label: "0 全年龄" },
  { key: "suggestive", label: "1 擦边" },
  { key: "explicit", label: "2 成人" },
  { key: "hardcore", label: "3 过激" },
  { key: "extreme", label: "4 极端" },
  { key: "any", label: "不限" },
];

const TAG_CAP_CHOICES = ["自动", "16", "20", "24", "28", "32", "36", "40", "48"];
const BREAST_SIZE_CHOICES = ["不指定", "平胸", "小胸", "中等", "大胸", "巨乳", "爆乳"];
const FALLBACK_OUTFIT_STYLES = [
  "随机",
  "不限",
  "日常休闲",
  "学院制服",
  "正装OL",
  "礼服华服",
  "和风传统",
  "中式华风",
  "街头潮酷",
  "运动机能",
  "居家睡衣",
  "泳装沙滩",
  "幻想奇幻",
  "哥特暗黑",
  "女仆制服",
  "情趣内衣",
];

let loraLibraryCache = null;
let loraLibraryPromise = null;

async function fetchLoraLibrary(force = false) {
  if (loraLibraryCache && !force) return loraLibraryCache;
  if (loraLibraryPromise && !force) return loraLibraryPromise;
  loraLibraryPromise = fetch("/anima-lora-selector/library_info", { cache: "no-store" })
    .then((r) => r.json())
    .then((data) => {
      if (data && data.success) loraLibraryCache = data;
      return loraLibraryCache;
    })
    .catch(() => loraLibraryCache)
    .finally(() => {
      loraLibraryPromise = null;
    });
  return loraLibraryPromise;
}

function clampDrawCount(val, fallback = 2) {
  const n = Math.round(Number(val));
  if (!Number.isFinite(n) || n < 1) return fallback;
  return Math.max(1, Math.min(16, n));
}

function loadPrefs() {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (raw) {
      const p = JSON.parse(raw);
      return {
        sidebarOpen: p.sidebarOpen !== false,
        activeTab: p.activeTab === "lora" ? "lora" : "prompt",
        fixedPromptOpen: Boolean(p.fixedPromptOpen),
        catExpanded: p.catExpanded && typeof p.catExpanded === "object" ? p.catExpanded : { style: true },
        sharePrompt: Boolean(p.sharePrompt),
        drawCount: clampDrawCount(p.drawCount, 2),
      };
    }
  } catch (_) {
    /* ignore */
  }
  return {
    sidebarOpen: true,
    activeTab: "prompt",
    fixedPromptOpen: false,
    catExpanded: { style: true },
    sharePrompt: false,
    drawCount: 2,
  };
}

function savePrefs(prefs) {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch (_) {
    /* ignore */
  }
}

function sanitizeRecipes(list) {
  if (!Array.isArray(list)) return [];
  const out = [];
  const seen = new Set();
  for (const r of list) {
    if (!r || typeof r !== "object") continue;
    const id = String(r.id || "").trim();
    const name = String(r.name || "").trim();
    if (!id || !name || seen.has(id)) continue;
    seen.add(id);
    const items = Array.isArray(r.items)
      ? r.items
          .filter((it) => it && String(it.name || "").trim())
          .map((it) => {
            const strength = roundStrength(it.strength ?? 1.0);
            const clipStrength = roundStrength(it.clipStrength ?? strength);
            return { name: String(it.name).trim(), strength, clipStrength };
          })
      : [];
    out.push({
      id,
      name: name.slice(0, 64),
      items,
      updatedAt: Number(r.updatedAt) || 0,
    });
  }
  return out;
}

function loadLocalRecipes() {
  try {
    const raw = localStorage.getItem(LORA_RECIPES_KEY);
    if (raw) return sanitizeRecipes(JSON.parse(raw));
  } catch (_) {
    /* ignore */
  }
  return [];
}

function saveLocalRecipes(recipes) {
  const clean = sanitizeRecipes(recipes);
  try {
    localStorage.setItem(LORA_RECIPES_KEY, JSON.stringify(clean));
  } catch (_) {
    /* ignore */
  }
  return clean;
}

function nextDefaultRecipeName(recipes) {
  const used = new Set((recipes || []).map((r) => String(r.name || "").trim()));
  let idx = 1;
  while (used.has(`配方${idx}`)) idx += 1;
  return `配方${idx}`;
}

function extractActiveLoraItems(loraData) {
  const out = [];
  for (const cat of loraData?.categories || []) {
    for (const it of cat?.items || []) {
      if (!it?.active) continue;
      const strength = roundStrength(it.strength ?? 1.0);
      const clipStrength = roundStrength(it.clipStrength ?? strength);
      out.push({ name: String(it.name || "").trim(), strength, clipStrength });
    }
  }
  return out;
}

function isRecipeMatched(recipe, activeItems) {
  const rItems = recipe?.items || [];
  if (rItems.length !== activeItems.length) return false;
  const activeMap = new Map();
  for (const it of activeItems) {
    activeMap.set(String(it.name || "").trim().toLowerCase(), it);
  }
  for (const rit of rItems) {
    const hit = activeMap.get(String(rit.name || "").trim().toLowerCase());
    if (!hit) return false;
    if (Math.abs((Number(hit.strength) || 0) - (Number(rit.strength) || 0)) >= 0.005) {
      return false;
    }
  }
  return true;
}

function formatRecipeTooltip(recipe) {
  const items = recipe?.items || [];
  if (!items.length) return `${recipe?.name || "配方"}\n纯底模（0 个 LoRA）`;
  const lines = items.map((it) => `• ${it.name}: ${formatStrength(it.strength)}`);
  return `${recipe.name}（${items.length} 个 LoRA）\n${lines.join("\n")}\n\n点击直接套用此配方`;
}

function ensureStyles() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = `
    .acp-root {
      box-sizing: border-box;
      width: 100%;
      height: 100%;
      min-width: 0;
      display: flex;
      flex-direction: column;
      background: #12151d;
      border: 1px solid #2b3344;
      border-radius: 8px;
      color: #e6ebf4;
      font-family: "Segoe UI", "Microsoft YaHei", system-ui, -apple-system, sans-serif;
      font-size: 12px;
      overflow: hidden;
      user-select: none;
    }
    .acp-root * { box-sizing: border-box; }
    .acp-root ::-webkit-scrollbar { width: 6px; height: 6px; }
    .acp-root ::-webkit-scrollbar-track { background: transparent; }
    .acp-root ::-webkit-scrollbar-thumb { background: #364054; border-radius: 999px; }
    .acp-root ::-webkit-scrollbar-thumb:hover { background: #4f5d78; }

    /* ── 顶部总控栏 ── */
    .acp-topbar {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 6px 10px;
      background: linear-gradient(180deg, #1d2330 0%, #171c27 100%);
      border-bottom: 1px solid #2b3446;
      flex-shrink: 0;
    }
    .acp-top-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 6px;
      width: 100%;
    }
    .acp-top-left, .acp-top-mid, .acp-top-right {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .acp-top-right {
      margin-left: auto;
    }
    .acp-brand {
      font-weight: 700;
      font-size: 12.5px;
      color: #f8fafc;
      letter-spacing: 0.2px;
      margin-right: 2px;
    }
    .acp-seg {
      display: inline-flex;
      align-items: center;
      background: #10141c;
      border: 1px solid #2d364a;
      border-radius: 6px;
      padding: 2px;
      gap: 2px;
    }
    .acp-seg-btn {
      border: none;
      background: transparent;
      color: #8f9fb8;
      padding: 3px 8px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.12s ease;
      white-space: nowrap;
    }
    .acp-seg-btn:hover { color: #e2e8f0; background: #1e2636; }
    .acp-seg-btn.is-active {
      background: #2563eb;
      color: #ffffff;
      box-shadow: 0 1px 4px rgba(37, 99, 235, 0.4);
    }
    .acp-seg-btn.is-active-4k {
      background: #0d9488;
      color: #ffffff;
      box-shadow: 0 1px 4px rgba(13, 148, 136, 0.4);
    }
    .acp-seg-btn.is-active-shared {
      background: #7c3aed;
      color: #ffffff;
      box-shadow: 0 1px 4px rgba(124, 58, 237, 0.4);
    }
    .acp-top-label {
      font-size: 11px;
      color: #8f9fb8;
      font-weight: 600;
    }
    .acp-dim-badge {
      font-size: 10.5px;
      color: #7dd3fc;
      background: #142236;
      border: 1px solid #233c5e;
      border-radius: 4px;
      padding: 2px 6px;
      font-variant-numeric: tabular-nums;
    }
    .acp-batch-input {
      width: 42px;
      height: 22px;
      background: #10141c;
      border: 1px solid #354159;
      border-radius: 4px;
      color: #e2e8f0;
      font-size: 11px;
      font-weight: 700;
      text-align: center;
      outline: none;
      font-variant-numeric: tabular-nums;
    }
    .acp-batch-input:focus { border-color: #3b82f6; }

    /* ── 通用按钮 ── */
    .acp-btn {
      background: #232937;
      color: #cdd6e5;
      border: 1px solid #363f54;
      border-radius: 5px;
      padding: 3px 9px;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
      line-height: 1.45;
      transition: all 0.12s ease;
      white-space: nowrap;
    }
    .acp-btn:hover { background: #2d3548; border-color: #505e7c; color: #ffffff; }
    .acp-btn.is-active { background: #274469; border-color: #4b7bb8; color: #e0f2fe; }
    .acp-btn.is-danger:hover { background: #4d2027; border-color: #943946; color: #fecaca; }
    .acp-btn.is-draw {
      background: linear-gradient(135deg, #2563eb, #4f46e5);
      border-color: #60a5fa;
      color: #ffffff;
      font-weight: 700;
      padding: 4px 12px;
    }
    .acp-btn.is-draw:hover { filter: brightness(1.12); }
    .acp-btn.is-primary {
      background: linear-gradient(135deg, #0f766e, #0369a1);
      border-color: #22d3ee;
      color: #ffffff;
      font-weight: 700;
      padding: 4px 12px;
    }
    .acp-btn.is-primary:hover { filter: brightness(1.12); }
    .acp-btn:disabled { opacity: 0.45; cursor: not-allowed; filter: none; }

    /* ── 主分栏 ── */
    .acp-main-split {
      flex: 1 1 auto;
      min-height: 0;
      display: flex;
      overflow: hidden;
    }

    /* ── 左侧控制抽屉 ── */
    .acp-sidebar {
      width: 328px;
      flex-shrink: 0;
      display: flex;
      flex-direction: column;
      background: #161b24;
      border-right: 1px solid #2a3244;
      min-height: 0;
    }
    .acp-sidebar.is-collapsed {
      display: none;
    }
    .acp-tabs {
      display: flex;
      padding: 6px 8px 0 8px;
      gap: 4px;
      border-bottom: 1px solid #283042;
      background: #191f2b;
      flex-shrink: 0;
    }
    .acp-tab {
      flex: 1 1 0;
      text-align: center;
      padding: 6px 8px;
      font-size: 11.5px;
      font-weight: 600;
      color: #8f9fb8;
      background: transparent;
      border: 1px solid transparent;
      border-bottom: none;
      border-radius: 6px 6px 0 0;
      cursor: pointer;
      transition: all 0.12s ease;
    }
    .acp-tab:hover { color: #e2e8f0; background: #202736; }
    .acp-tab.is-active {
      color: #f8fafc;
      background: #161b24;
      border-color: #2a3244;
      border-bottom: 1px solid #161b24;
      margin-bottom: -1px;
    }
    .acp-side-body {
      flex: 1 1 auto;
      min-height: 0;
      overflow-y: auto;
      padding: 10px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }

    .acp-sec {
      background: #1b212e;
      border: 1px solid #2a3244;
      border-radius: 7px;
      padding: 8px 9px;
      display: flex;
      flex-direction: column;
      gap: 7px;
    }
    .acp-sec-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-size: 11px;
      font-weight: 700;
      color: #cbd5e1;
    }
    .acp-sec-sub {
      font-size: 10.5px;
      color: #7c8aa3;
      font-weight: 500;
    }

    .acp-studio-btn {
      width: 100%;
      padding: 7px 10px;
      border-radius: 6px;
      border: 1px solid #4c6ef5;
      background: linear-gradient(135deg, #273759, #1f2b47);
      color: #e0e7ff;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: filter 0.12s ease;
    }
    .acp-studio-btn:hover { filter: brightness(1.14); }

    .acp-chip-grid {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 4px;
    }
    .acp-chip {
      border: 1px solid #303a4f;
      background: #131822;
      color: #9fb0c8;
      border-radius: 5px;
      padding: 4px 5px;
      font-size: 11px;
      font-weight: 600;
      text-align: center;
      cursor: pointer;
      transition: all 0.12s ease;
      white-space: nowrap;
    }
    .acp-chip:hover { border-color: #4f6287; color: #e2e8f0; }
    .acp-chip.is-active {
      background: #1d4ed8;
      border-color: #60a5fa;
      color: #ffffff;
    }
    .acp-chip.is-nsfw.is-active {
      background: #9f1239;
      border-color: #fb7185;
    }

    .acp-row {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .acp-field {
      flex: 1 1 0;
      min-width: 110px;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .acp-field label {
      font-size: 10.5px;
      color: #8f9fb8;
      font-weight: 600;
    }
    .acp-input, .acp-select, .acp-textarea {
      width: 100%;
      background: #111620;
      border: 1px solid #323c52;
      border-radius: 5px;
      color: #e6ebf4;
      font-size: 11.5px;
      padding: 4px 7px;
      outline: none;
      font-family: inherit;
    }
    .acp-input:focus, .acp-select:focus, .acp-textarea:focus {
      border-color: #3b82f6;
    }
    .acp-textarea {
      resize: vertical;
      min-height: 54px;
      line-height: 1.45;
      user-select: text;
    }
    .acp-seed-box {
      display: flex;
      align-items: center;
      gap: 5px;
    }
    .acp-seed-input {
      flex: 1 1 auto;
      min-width: 0;
      font-variant-numeric: tabular-nums;
    }
    .acp-role-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      background: #233049;
      border: 1px solid #3a5280;
      color: #bfdbfe;
      border-radius: 999px;
      padding: 2px 8px;
      font-size: 10.5px;
      max-width: 100%;
    }
    .acp-role-pill span {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acp-role-clear {
      border: none;
      background: transparent;
      color: #fca5a5;
      cursor: pointer;
      font-size: 11px;
      padding: 0 2px;
      font-weight: 700;
    }

    /* ── LoRA 列表（同步 #1142）── */
    .acp-lora-cat {
      background: #181d28;
      border: 1px solid #2b3346;
      border-radius: 6px;
      overflow: hidden;
    }
    .acp-lora-cat.has-active { border-color: #2f517a; }
    .acp-lora-head {
      padding: 6px 8px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      cursor: pointer;
      background: #1d2331;
      font-size: 11.5px;
      font-weight: 700;
      color: #dce4f2;
    }
    .acp-lora-head:hover { background: #232a3b; }
    .acp-lora-badge {
      font-size: 10px;
      padding: 1px 6px;
      border-radius: 999px;
      background: #283144;
      color: #93a1b8;
      font-weight: 600;
    }
    .acp-lora-badge.has-active { background: #1e3a5f; color: #7dd3fc; }
    .acp-lora-pills {
      padding: 0 8px 6px 8px;
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      background: #1d2331;
    }
    .acp-lora-pill {
      font-size: 10px;
      padding: 1px 6px;
      border-radius: 4px;
      background: #152b44;
      border: 1px solid #284c75;
      color: #bae6fd;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acp-lora-list {
      padding: 6px;
      display: flex;
      flex-direction: column;
      gap: 4px;
      border-top: 1px solid #262e40;
    }
    .acp-lora-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 4px 6px;
      border-radius: 5px;
      background: #131720;
      border: 1px solid #242b3b;
    }
    .acp-lora-item.is-active {
      background: #152438;
      border-color: #2f598a;
    }
    .acp-lora-check {
      display: flex;
      align-items: center;
      gap: 6px;
      flex: 1 1 auto;
      min-width: 0;
      cursor: pointer;
    }
    .acp-lora-check input {
      accent-color: #38bdf8;
      cursor: pointer;
      flex-shrink: 0;
    }
    .acp-lora-name {
      font-size: 11px;
      color: #d6deec;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acp-lora-item.is-active .acp-lora-name { color: #f8fafc; font-weight: 600; }
    .acp-lora-w {
      display: flex;
      align-items: center;
      gap: 2px;
      flex-shrink: 0;
    }
    .acp-w-btn {
      width: 18px;
      height: 18px;
      border: 1px solid #364156;
      background: #202736;
      color: #cbd5e1;
      border-radius: 3px;
      cursor: pointer;
      padding: 0;
      font-size: 11px;
      line-height: 1;
    }
    .acp-w-btn:hover { background: #334155; color: #fff; }
    .acp-w-val {
      width: 36px;
      height: 18px;
      background: #0f131b;
      border: 1px solid #2f384b;
      border-radius: 3px;
      color: #93c5fd;
      font-size: 10.5px;
      text-align: center;
      outline: none;
      font-variant-numeric: tabular-nums;
    }
    .acp-tw-wrap {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }
    .acp-tw-chip {
      font-size: 10.5px;
      padding: 2px 7px;
      border-radius: 999px;
      border: 1px solid #354156;
      background: #141923;
      color: #8291ab;
      cursor: pointer;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      transition: all 0.12s ease;
    }
    .acp-tw-chip.is-active {
      background: #163b2f;
      border-color: #2c7a5d;
      color: #6ee7b7;
    }

    /* ── LoRA 配方区 ── */
    .acp-recipe-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }
    .acp-recipe-chip {
      font-size: 11px;
      padding: 3px 8px;
      border-radius: 5px;
      border: 1px solid #354156;
      background: #141923;
      color: #cbd5e1;
      cursor: pointer;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      transition: all 0.12s ease;
    }
    .acp-recipe-chip:hover {
      background: #1f2738;
      border-color: #54698d;
      color: #ffffff;
    }
    .acp-recipe-chip.is-selected {
      border-color: #64748b;
    }
    .acp-recipe-chip.is-active {
      background: #1b3864;
      border-color: #3b82f6;
      color: #ffffff;
      font-weight: 600;
      box-shadow: 0 0 0 1px rgba(59, 130, 246, 0.25);
    }
    .acp-recipe-manage {
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .acp-recipe-manage .acp-select {
      flex: 1 1 auto;
      min-width: 68px;
      height: 24px;
      padding: 2px 5px;
      font-size: 11px;
    }
    .acp-recipe-manage .acp-btn {
      padding: 2px 6px;
      font-size: 10.5px;
      flex-shrink: 0;
    }
    .acp-recipe-form {
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .acp-recipe-form .acp-input {
      flex: 1 1 auto;
      min-width: 80px;
      height: 24px;
      padding: 2px 7px;
      font-size: 11px;
    }
    .acp-recipe-form .acp-btn {
      padding: 2px 7px;
      font-size: 10.5px;
      flex-shrink: 0;
    }

    /* ── 右侧多卡选图池 ── */
    .acp-pool-pane {
      flex: 1 1 auto;
      min-width: 0;
      min-height: 0;
      display: flex;
      flex-direction: column;
      background: #11141b;
    }
    .acp-pool-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 5px;
      padding: 5px 10px;
      background: #171b24;
      border-bottom: 1px solid #252c3b;
      flex-shrink: 0;
    }
    .acp-pool-bar .acp-btn {
      padding: 2px 7px;
      font-size: 11px;
    }
    .acp-stats, .acp-actions {
      display: flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
    }
    .acp-pill {
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      background: #252c3b;
      color: #9fb0c8;
      border: 1px solid #353f54;
      font-variant-numeric: tabular-nums;
    }
    .acp-pill.is-selected {
      background: #163b2f;
      color: #6ee7b7;
      border-color: #286e54;
    }

    .acp-grid-wrap {
      flex: 1 1 auto;
      min-height: 0;
      overflow-y: auto;
      padding: 10px;
    }
    .acp-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      align-content: start;
    }
    .acp-empty {
      height: 100%;
      min-height: 240px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 8px;
      color: #77839a;
      text-align: center;
      padding: 24px;
      border: 1.5px dashed #2b3344;
      border-radius: 8px;
      background: #161a23;
    }
    .acp-empty-icon { font-size: 32px; opacity: 0.75; }
    .acp-empty-main { font-size: 13px; color: #aeb8ca; font-weight: 600; }
    .acp-empty-sub { font-size: 11.5px; color: #717c91; max-width: 460px; line-height: 1.5; }

    .acp-card {
      position: relative;
      display: flex;
      flex-direction: column;
      background: #1b202b;
      border: 2px solid #2a3142;
      border-radius: 8px;
      overflow: hidden;
      cursor: pointer;
      transition: border-color 0.14s ease, box-shadow 0.14s ease;
    }
    .acp-card:hover { border-color: #4b5d80; }
    .acp-card.is-selected {
      border-color: #10b981;
      box-shadow: 0 0 0 1px rgba(16, 185, 129, 0.35), 0 6px 16px rgba(16, 185, 129, 0.14);
    }
    .acp-card.is-missing { opacity: 0.55; border-style: dashed; }

    .acp-thumb-box {
      position: relative;
      width: 100%;
      height: 194px;
      background: #0d1016;
      display: flex;
      align-items: center;
      justify-content: center;
      overflow: hidden;
    }
    .acp-thumb {
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
      display: block;
    }
    .acp-missing-mask {
      position: absolute;
      inset: 0;
      background: rgba(15, 18, 25, 0.78);
      display: flex;
      align-items: center;
      justify-content: center;
      color: #fca5a5;
      font-size: 11px;
      font-weight: 600;
      padding: 8px;
      text-align: center;
    }
    .acp-card-top {
      position: absolute;
      top: 6px;
      left: 6px;
      right: 6px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      pointer-events: none;
    }
    .acp-check-badge {
      pointer-events: auto;
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      background: rgba(15, 20, 30, 0.82);
      color: #cbd5e1;
      border: 1px solid rgba(148, 163, 184, 0.4);
      backdrop-filter: blur(4px);
    }
    .acp-card.is-selected .acp-check-badge {
      background: #10b981;
      color: #052e1f;
      border-color: #6ee7b7;
    }
    .acp-card-tools {
      pointer-events: auto;
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .acp-icon-btn {
      width: 24px;
      height: 24px;
      border-radius: 5px;
      border: 1px solid rgba(148, 163, 184, 0.35);
      background: rgba(15, 20, 30, 0.82);
      color: #e2e8f0;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 12px;
      cursor: pointer;
      padding: 0;
      line-height: 1;
      backdrop-filter: blur(4px);
    }
    .acp-icon-btn:hover { background: #334155; border-color: #94a3b8; color: #fff; }
    .acp-icon-btn.is-del:hover { background: #7f1d1d; border-color: #f87171; }

    .acp-card-foot {
      padding: 6px 8px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      background: #1b202b;
      border-top: 1px solid #262d3d;
      font-size: 10.5px;
      color: #93a1b8;
    }
    .acp-card-meta {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-variant-numeric: tabular-nums;
    }
    .acp-card-tags { display: flex; align-items: center; gap: 3px; flex-shrink: 0; }
    .acp-tag { padding: 1px 5px; border-radius: 4px; font-size: 10px; font-weight: 600; }
    .acp-tag.is-upscaled { background: #1e3a5f; color: #93c5fd; }
    .acp-tag.is-fallback { background: #3b2a14; color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.35); }
    .acp-tag.is-saved { background: #144032; color: #6ee7b7; }
    .acp-tag.is-lora { background: #2d1f47; color: #d8b4fe; }
    .acp-btn.is-snap-on {
      background: #17253d;
      border-color: #3b82f6;
      color: #93c5fd;
    }
    .acp-btn.is-snap-off {
      background: #362714;
      border-color: #d97706;
      color: #fcd34d;
    }

    .acp-toast {
      position: fixed;
      right: 22px;
      bottom: 22px;
      z-index: 10600;
      padding: 9px 14px;
      border-radius: 7px;
      background: #182232;
      border: 1px solid #3b82f6;
      color: #e2e8f0;
      font-size: 12.5px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
      pointer-events: none;
    }

    .acp-lightbox {
      position: fixed;
      inset: 0;
      z-index: 10500;
      background: rgba(6, 9, 14, 0.88);
      backdrop-filter: blur(6px);
      display: flex;
      flex-direction: column;
      padding: 16px 24px;
      gap: 12px;
      color: #e6ebf4;
      font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
    }
    .acp-lb-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
    }
    .acp-lb-body {
      flex: 1 1 auto;
      min-height: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 16px;
      position: relative;
    }
    .acp-lb-img {
      max-width: calc(100vw - 160px);
      max-height: calc(100vh - 200px);
      object-fit: contain;
      border-radius: 8px;
      border: 1px solid #334155;
      background: #0a0c11;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.65);
    }
    .acp-lb-nav {
      width: 44px;
      height: 64px;
      border-radius: 8px;
      border: 1px solid #3c475d;
      background: rgba(25, 31, 44, 0.85);
      color: #e2e8f0;
      font-size: 20px;
      cursor: pointer;
      flex-shrink: 0;
    }
    .acp-lb-nav:hover { background: #334155; color: #fff; }
    .acp-lb-foot {
      flex-shrink: 0;
      background: #161b26;
      border: 1px solid #2b3549;
      border-radius: 8px;
      padding: 10px 14px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .acp-lb-prompt {
      font-size: 11.5px;
      color: #9fb0c8;
      max-height: 68px;
      overflow-y: auto;
      line-height: 1.5;
      word-break: break-word;
      user-select: text;
    }
    .acp-lb-loras {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      align-items: center;
    }
    .acp-lb-lora-pill {
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      background: #231b38;
      border: 1px solid #5b3b99;
      color: #e9d5ff;
      font-variant-numeric: tabular-nums;
    }
    .acp-lb-lora-empty {
      font-size: 11px;
      color: #94a3b8;
    }
  `;
  document.head.appendChild(style);
}

function showToast(msg, duration = 2600) {
  const el = document.createElement("div");
  el.className = "acp-toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

function buildViewUrl(card) {
  const params = new URLSearchParams({
    filename: card.filename || "",
    type: card.type || "temp",
    subfolder: card.subfolder || "",
  });
  return `/view?${params.toString()}${app.getPreviewFormatParam ? app.getPreviewFormatParam() : ""}`;
}

function getCardImageCandidates(card) {
  const list = [];
  if (!card) return list;
  const pushRef = (ref, kind) => {
    if (!ref || !ref.filename) return;
    const key = `${ref.type || "temp"}|${ref.subfolder || ""}|${ref.filename}`;
    if (list.some((x) => x.key === key)) return;
    list.push({ ref, kind, key });
  };
  pushRef(
    { filename: card.filename, subfolder: card.subfolder || "", type: card.type || "temp", width: card.width, height: card.height },
    (card.type || "temp") === "temp" ? "temp" : "saved_original"
  );
  if (card.saved_original_image?.filename) {
    pushRef(card.saved_original_image, "saved_original");
  }
  if (card.upscaled_image?.filename) {
    pushRef(card.upscaled_image, "upscaled_fallback");
  }
  return list;
}

function hideBackingWidget(widget) {
  if (!widget) return;
  widget.origType = widget.type;
  widget.type = "converted-widget";
  widget.options = {
    ...(widget.options || {}),
    hidden: true,
    hideInPanel: true,
    surfaces: { canvas: "never", vueNode: "never", panel: "never" },
  };
  widget.hidden = true;
  widget.computeSize = () => [0, -4];
  widget.draw = () => {};
}

function parsePoolState(raw) {
  if (raw && typeof raw === "object" && Array.isArray(raw.cards)) {
    return { cards: raw.cards.map((c) => ({ ...c })) };
  }
  if (typeof raw === "string" && raw.trim()) {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.cards)) {
        return { cards: parsed.cards.map((c) => ({ ...c })) };
      }
    } catch (_) {
      /* ignore */
    }
  }
  return { cards: [] };
}

function trimPoolCards(cards, maxPoolSize) {
  const limit = Math.max(1, Number(maxPoolSize) || 16);
  const res = [...cards];
  while (res.length > limit) {
    let removeIdx = -1;
    for (let i = res.length - 1; i >= 0; i--) {
      if (!res[i].selected) {
        removeIdx = i;
        break;
      }
    }
    if (removeIdx === -1) removeIdx = res.length - 1;
    res.splice(removeIdx, 1);
  }
  return res;
}

function getAllGraphNodes(root) {
  const g = root || app.graph;
  if (!g) return [];
  const out = [];
  const walk = (graph, depth) => {
    if (!graph || depth > 8) return;
    for (const n of graph._nodes || []) {
      out.push(n);
      if (n?.subgraph) walk(n.subgraph, depth + 1);
    }
  };
  walk(g, 0);
  return out;
}

function getGroupNodesByTitle(graph, groupTitle) {
  const g = graph || app.graph;
  if (!g) return [];
  const group = (g._groups || []).find((grp) => grp?.title === groupTitle);
  if (!group) return [];
  if (typeof group.recomputeInsideNodes === "function") {
    group.recomputeInsideNodes();
  }
  if (Array.isArray(group._nodes) && group._nodes.length > 0) {
    return group._nodes;
  }
  const b = group._bounding || group.bounding;
  if (!b) return [];
  const [gx, gy, gw, gh] = b;
  return (g._nodes || []).filter((n) => {
    const [nx, ny] = n.pos || [0, 0];
    return nx >= gx && nx <= gx + gw && ny >= gy && ny <= gy + gh;
  });
}

function getActiveStageInfo(node) {
  const g = node?.graph || app.graph;
  const s1 = getGroupNodesByTitle(g, STAGE1_GROUP_NAME);
  const s2 = getGroupNodesByTitle(g, STAGE2_GROUP_NAME);
  const s1Active = s1.some((n) => n.mode === 0);
  const s2Active = s2.some((n) => n.mode === 0);
  if (s2Active && !s1Active) return "4K";
  if (s1Active && !s2Active) return "抽卡";
  if (s1Active && s2Active) return "双开";
  return "全关";
}

function switchWorkflowStage(node, targetStage) {
  const g = node?.graph || app.graph;
  if (!g) return false;
  const s1 = getGroupNodesByTitle(g, STAGE1_GROUP_NAME);
  const s2 = getGroupNodesByTitle(g, STAGE2_GROUP_NAME);
  if (!s1.length && !s2.length) return false;

  const s1Mode = targetStage === "stage1" ? 0 : 2;
  const s2Mode = targetStage === "stage2" ? 0 : 2;

  for (const n of s1) n.mode = s1Mode;
  for (const n of s2) n.mode = s2Mode;
  g.setDirtyCanvas?.(true, true);
  app.graph?.setDirtyCanvas?.(true, true);
  return true;
}

function wget(node, name, dflt = "") {
  const w = node?.widgets?.find((x) => x.name === name);
  return w !== undefined ? w.value : dflt;
}

function wset(node, name, value) {
  const w = node?.widgets?.find((x) => x.name === name);
  if (!w) return false;
  w.value = value;
  if (w.callback) {
    try {
      w.callback(value, app.canvas, node, [0, 0], null);
    } catch (_) {
      /* ignore */
    }
  }
  app.graph?.setDirtyCanvas?.(true, true);
  return true;
}

function findCompanionNodes(pickerNode) {
  const g = pickerNode?.graph || app.graph;
  const nodes = g?._nodes || getAllGraphNodes(g);
  const byId = (id) => nodes.find((n) => n.id === id);
  const byType = (types) => nodes.find((n) => types.has(n.comfyClass) || types.has(n.type));

  const paramsNode =
    byType(new Set(["XB_ImageParamsMaster", "XB_ImageParamsMasterMini"])) || byId(1116) || null;
  const randomNode =
    byType(
      new Set([
        "AnimaV6RandomPrompt",
        "AnimaV5RandomPrompt",
        "AnimaV4RandomPrompt",
        "AnimaV3RandomPrompt",
      ])
    ) ||
    byId(1150) ||
    null;
  const loraNode = byType(new Set(["AnimaLoraCategorySelector"])) || byId(1142) || null;
  const triggerNode = byType(new Set(["TriggerWord Toggle (LoraManager)"])) || byId(1075) || null;

  const extraTextNode =
    byId(1310) ||
    nodes.find(
      (n) => (n.comfyClass === "CR Text" || n.type === "CR Text") && String(n.title || "").includes("附加词")
    ) ||
    null;

  const fixedTextNode =
    byId(1004) ||
    nodes.find(
      (n) =>
        (n.comfyClass === "CR Text" || n.type === "CR Text") &&
        n.id !== extraTextNode?.id &&
        !String(n.title || "").includes("附加词")
    ) ||
    null;

  return { paramsNode, randomNode, loraNode, triggerNode, extraTextNode, fixedTextNode };
}

function parseLoraCategories(loraNode) {
  const raw = wget(loraNode, "categories_json", "");
  if (!raw) return null;
  try {
    const obj = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (obj && Array.isArray(obj.categories)) return obj;
  } catch (_) {
    /* ignore */
  }
  return null;
}

function formatStrength(val) {
  const n = Number(val);
  return Number.isFinite(n) ? n.toFixed(2) : "1.00";
}

function roundStrength(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return 1.0;
  return Math.round(Math.max(-5, Math.min(5, n)) * 100) / 100;
}

function parseCardLoraSnapshot(card) {
  const raw = card?.lora_snapshot;
  if (typeof raw !== "string" || !raw.trim()) {
    return { hasSnapshot: false, items: [] };
  }
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return { hasSnapshot: false, items: [] };
    const items = parsed
      .filter((it) => it && (it.name || it.path))
      .map((it) => ({
        name: String(it.name || "").trim(),
        path: String(it.path || "").trim(),
        model_strength: Number.isFinite(Number(it.model_strength)) ? Number(it.model_strength) : 1.0,
        clip_strength: Number.isFinite(Number(it.clip_strength))
          ? Number(it.clip_strength)
          : Number.isFinite(Number(it.model_strength))
          ? Number(it.model_strength)
          : 1.0,
      }));
    return { hasSnapshot: true, items };
  } catch (_) {
    return { hasSnapshot: false, items: [] };
  }
}

function formatCardLoraLines(snap) {
  if (!snap.hasSnapshot) return "未记录 LoRA 快照（放大时将使用当前面板 LoRA）";
  if (!snap.items.length) return "纯底模（抽卡时未启用任何 LoRA）";
  return snap.items.map((it) => `${it.name} (${formatStrength(it.model_strength)})`).join("\n");
}

function openLightbox(cards, startIdx, callbacks) {
  let idx = Math.max(0, Math.min(cards.length - 1, startIdx));
  let prefer4k = false;
  const overlay = document.createElement("div");
  overlay.className = "acp-lightbox";

  const stop = (e) => e.stopPropagation();
  for (const ev of ["pointerdown", "mousedown", "click", "dblclick"]) {
    overlay.addEventListener(ev, stop);
  }

  const close = () => {
    window.removeEventListener("keydown", onKey);
    overlay.remove();
  };

  const onKey = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowLeft") {
      idx = (idx - 1 + cards.length) % cards.length;
      renderLb();
    } else if (e.key === "ArrowRight") {
      idx = (idx + 1) % cards.length;
      renderLb();
    } else if (e.key === " ") {
      e.preventDefault();
      callbacks.onToggle(cards[idx].id);
      renderLb();
    }
  };
  window.addEventListener("keydown", onKey);

  const renderLb = () => {
    const card = cards[idx];
    if (!card) {
      close();
      return;
    }
    overlay.innerHTML = "";

    const resolvedInfo = callbacks.getResolvedInfo ? callbacks.getResolvedInfo(card.id) : null;
    const srcKind = resolvedInfo?.source || "";
    const has4k = Boolean(card.upscaled_image?.filename);
    const origExpired = srcKind === "upscaled_fallback" || srcKind === "missing";
    const showing4k = has4k && (origExpired || prefer4k);
    const activeRef = showing4k
      ? card.upscaled_image
      : (srcKind === "saved_original" && card.saved_original_image?.filename ? card.saved_original_image : card);
    const showW = activeRef?.width || card.width || "?";
    const showH = activeRef?.height || card.height || "?";
    const modeTag = showing4k
      ? (origExpired ? "已存4K成品（原一采缓存已过期，不再保留原始信息）" : "4K成品")
      : (srcKind === "saved_original" ? "留档原图" : "一采原图");

    const head = document.createElement("div");
    head.className = "acp-lb-head";
    const leftInfo = document.createElement("div");
    leftInfo.style.cssText = "display:flex;align-items:center;gap:10px;font-weight:700;font-size:14px;flex-wrap:wrap;";
    leftInfo.textContent = `大图预览 #${idx + 1} / ${cards.length} · ${showW}×${showH} · ${modeTag}${card.created_at ? ` · ${card.created_at}` : ""}`;

    const rightBtns = document.createElement("div");
    rightBtns.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap;";

    if (has4k && !origExpired) {
      const verBtn = document.createElement("button");
      verBtn.type = "button";
      verBtn.className = `acp-btn ${showing4k ? "is-active" : ""}`;
      verBtn.textContent = showing4k ? "⚡ 当前：4K成品（点切原图）" : "🎴 当前：原图（点看4K）";
      verBtn.addEventListener("click", () => {
        prefer4k = !showing4k;
        renderLb();
      });
      rightBtns.appendChild(verBtn);
    }

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = `acp-btn ${card.selected ? "is-primary" : ""}`;
    selectBtn.textContent = card.selected ? "✓ 已选准备 4K 放大（空格切换）" : "☐ 勾选此图准备 4K 放大（空格）";
    selectBtn.addEventListener("click", () => {
      callbacks.onToggle(card.id);
      renderLb();
    });

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "acp-btn";
    saveBtn.textContent = card.saved_original ? "💾 已留档原图" : "💾 另存原图";
    saveBtn.addEventListener("click", async () => {
      await callbacks.onSaveOriginal(card);
      renderLb();
    });

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "acp-btn";
    closeBtn.textContent = "✕ 关闭 (ESC)";
    closeBtn.addEventListener("click", close);

    rightBtns.append(selectBtn, saveBtn, closeBtn);
    head.append(leftInfo, rightBtns);

    const body = document.createElement("div");
    body.className = "acp-lb-body";
    body.addEventListener("click", (e) => {
      if (e.target === body) close();
    });

    const prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "acp-lb-nav";
    prevBtn.textContent = "◀";
    prevBtn.addEventListener("click", () => {
      idx = (idx - 1 + cards.length) % cards.length;
      renderLb();
    });

    const img = document.createElement("img");
    img.className = "acp-lb-img";
    const candidates = showing4k
      ? [{ ref: activeRef, kind: "upscaled_fallback" }]
      : getCardImageCandidates(card);
    let candIdx = 0;
    if (candidates.length > 0) {
      img.src = buildViewUrl(candidates[0].ref);
    }
    img.addEventListener("error", () => {
      candIdx += 1;
      if (candIdx < candidates.length) {
        img.src = buildViewUrl(candidates[candIdx].ref);
      }
    });

    const nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.className = "acp-lb-nav";
    nextBtn.textContent = "▶";
    nextBtn.addEventListener("click", () => {
      idx = (idx + 1) % cards.length;
      renderLb();
    });

    body.append(prevBtn, img, nextBtn);

    const foot = document.createElement("div");
    foot.className = "acp-lb-foot";

    const snap = parseCardLoraSnapshot(card);
    const lHead = document.createElement("div");
    lHead.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:11.5px;font-weight:600;color:#cbd5e1;";
    const lTitle = document.createElement("span");
    lTitle.textContent = "绑定 LoRA 快照（4K 放大时自动应用）：";
    lHead.appendChild(lTitle);
    if (snap.hasSnapshot && typeof callbacks.onRestoreLoraToPanel === "function") {
      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "acp-btn";
      applyBtn.style.padding = "2px 8px";
      applyBtn.textContent = "↺ 套用此卡 LoRA 到左侧面板";
      applyBtn.title = "将左侧面板的 LoRA 勾选与权重同步恢复为此卡抽卡时的配置";
      applyBtn.addEventListener("click", () => {
        callbacks.onRestoreLoraToPanel(card);
      });
      lHead.appendChild(applyBtn);
    }

    const lWrap = document.createElement("div");
    lWrap.className = "acp-lb-loras";
    if (!snap.hasSnapshot) {
      const span = document.createElement("span");
      span.className = "acp-lb-lora-empty";
      span.textContent = "旧卡片未记录快照（放大时将自动回退使用当前面板 LoRA）";
      lWrap.appendChild(span);
    } else if (!snap.items.length) {
      const span = document.createElement("span");
      span.className = "acp-lb-lora-empty";
      span.textContent = "纯底模（抽卡时未开启任何 LoRA）";
      lWrap.appendChild(span);
    } else {
      for (const it of snap.items) {
        const pill = document.createElement("span");
        pill.className = "acp-lb-lora-pill";
        pill.textContent = `${it.name} · ${formatStrength(it.model_strength)}`;
        lWrap.appendChild(pill);
      }
    }

    const pHead = document.createElement("div");
    pHead.style.cssText = "display:flex;align-items:center;justify-content:space-between;font-size:11.5px;font-weight:600;color:#cbd5e1;";
    pHead.textContent = "绑定正向提示词（放大时将自动对应使用）：";
    const pText = document.createElement("div");
    pText.className = "acp-lb-prompt";
    pText.textContent = card.prompt_text || "（空）";
    foot.append(lHead, lWrap, pHead, pText);

    overlay.append(head, body, foot);
  };

  renderLb();
  document.body.appendChild(overlay);
}

function attachPickerUI(node) {
  if (node._acpInitialized) return;
  node._acpInitialized = true;

  ensureStyles();
  node.serialize_widgets = true;

  const cardsWidget = node.widgets?.find((w) => w.name === "cards_json");
  if (!cardsWidget) {
    console.warn("[AnimaCardPool] cards_json widget not found");
    return;
  }
  hideBackingWidget(cardsWidget);
  const useCardLoraWidget = node.widgets?.find((w) => w.name === "use_card_lora");
  hideBackingWidget(useCardLoraWidget);

  const prefs = loadPrefs();
  let loraRecipes = loadLocalRecipes();
  let selectedRecipeId = loraRecipes[0]?.id || "";
  let recipeFormMode = null; // null | "create" | "rename"
  let recipeFormDraft = "";
  let recipeDeleteArmedId = "";
  let recipeDeleteTimer = null;
  let state = parsePoolState(cardsWidget.value);
  let filterSelectedOnly = false;
  let clearConfirmArmed = false;
  let clearConfirmTimer = null;
  let missingSet = new Set();
  let resolvedMap = new Map();
  let writeLockUntil = 0;
  let lastExternalSig = "";
  let lastObservedNodeBatch = 1;

  const root = document.createElement("div");
  root.className = "acp-root";

  for (const evt of ["pointerdown", "mousedown", "click", "dblclick"]) {
    root.addEventListener(evt, (e) => e.stopPropagation());
  }
  root.addEventListener(
    "wheel",
    (e) => {
      const scrollable = e.target?.closest?.(".acp-grid-wrap, .acp-side-body");
      if (scrollable && scrollable.scrollHeight > scrollable.clientHeight) {
        e.stopPropagation();
      }
    },
    { passive: true }
  );

  const domWidget = node.addDOMWidget("acp_pool_panel", "custom", root, {
    serialize: false,
    hideOnZoom: false,
    hideInPanel: true,
    selectOn: ["click", "focus"],
    margin: 8,
  });
  domWidget.options.minNodeSize = [MIN_WIDTH, 520];

  const ensureDomWidthUnpinned = () => {
    if (domWidget.width !== undefined) domWidget.width = undefined;
  };

  const desktopSyncTag = `desktop_${Math.random().toString(36).slice(2, 10)}`;
  let serverSyncTimer = null;

  const pushStateToServer = () => {
    if (serverSyncTimer) clearTimeout(serverSyncTimer);
    serverSyncTimer = setTimeout(() => {
      const poolIdVal = Number(node.widgets?.find((w) => w.name === "pool_id")?.value ?? 1) || 1;
      api
        .fetchApi("/anima-card-pool/pool_state", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pool_id: poolIdVal,
            cards: state.cards,
            source: desktopSyncTag,
          }),
        })
        .catch(() => {});
    }, 100);
  };

  const commitState = (opts = {}) => {
    cardsWidget.value = JSON.stringify(state);
    app.graph?.setDirtyCanvas?.(true, true);
    if (opts.syncServer !== false) {
      pushStateToServer();
    }
  };

  const computeExternalSig = () => {
    const c = findCompanionNodes(node);
    const stage = getActiveStageInfo(node);
    const pSig = c.paramsNode
      ? [
          wget(c.paramsNode, "aspect_ratio", ""),
          wget(c.paramsNode, "width", 0),
          wget(c.paramsNode, "height", 0),
          wget(c.paramsNode, "batch_size", 1),
        ].join("|")
      : "";
    const rSig = c.randomNode
      ? [
          wget(c.randomNode, "nsfw_level", ""),
          wget(c.randomNode, "seed", -1),
          wget(c.randomNode, "control_after_generate", "fixed"),
          wget(c.randomNode, "tag_cap", ""),
          wget(c.randomNode, "base_prob", 0.65),
          wget(c.randomNode, "breast_size", ""),
          wget(c.randomNode, "outfit_style", ""),
          wget(c.randomNode, "selected_roles", ""),
          wget(c.randomNode, "force_role", ""),
          wget(c.randomNode, "role_works", ""),
        ].join("|")
      : "";
    const lSig = c.loraNode ? String(wget(c.loraNode, "categories_json", "")) : "";
    const tSig = c.triggerNode?.tagWidget
      ? JSON.stringify(
          (c.triggerNode.tagWidget.value || []).map((t) => [t.text, Boolean(t.active)])
        )
      : "";
    const eSig = c.extraTextNode ? String(wget(c.extraTextNode, "text", "")) : "";
    const fSig = c.fixedTextNode ? String(wget(c.fixedTextNode, "text", "")) : "";
    const uclSig = useCardLoraWidget ? String(Boolean(useCardLoraWidget.value)) : "true";
    return `${stage}::${uclSig}::${pSig}::${rSig}::${lSig}::${tSig}::${eSig}::${fSig}`;
  };

  const saveOriginal = async (card) => {
    try {
      const poolIdVal = Number(node.widgets?.find((w) => w.name === "pool_id")?.value ?? 1) || 1;
      const resp = await api.fetchApi("/anima-card-pool/save_original", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pool_id: poolIdVal,
          card_id: card.id,
          filename: card.filename,
          subfolder: card.subfolder,
          type: card.type,
          saved_original_image: card.saved_original_image || null,
        }),
      });
      const data = await resp.json();
      if (data?.success) {
        card.saved_original = true;
        if (data.filename) {
          card.saved_original_image = {
            filename: data.filename,
            subfolder: data.subfolder || "",
            type: data.type || "output",
            width: Number(data.width || card.width || 0),
            height: Number(data.height || card.height || 0),
          };
        }
        commitState();
        render();
        showToast(
          data.already_saved
            ? `💾 原图已在留档目录：${data.subfolder}/${data.filename}`
            : `✅ 原图已留档：${data.subfolder}/${data.filename}`
        );
      } else {
        const hasFallback4k = Boolean(card.upscaled_image?.filename);
        showToast(
          hasFallback4k
            ? "⚠️ 临时原图缓存已过期，无法另存一采原图（该卡 4K 成品已存在 output 目录）"
            : `❌ 留档失败：${data?.error || "未知错误"}`,
          3800
        );
      }
    } catch (err) {
      showToast(`❌ 留档异常：${err.message || err}`, 3500);
    }
  };

  const checkFilesOnDisk = async () => {
    if (!state.cards.length) {
      missingSet = new Set();
      resolvedMap = new Map();
      return;
    }
    try {
      const poolIdVal = Number(node.widgets?.find((w) => w.name === "pool_id")?.value ?? 1) || 1;
      const resp = await api.fetchApi("/anima-card-pool/check_files", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pool_id: poolIdVal,
          items: state.cards.map((c) => ({
            id: c.id,
            filename: c.filename,
            subfolder: c.subfolder,
            type: c.type,
            saved_original_image: c.saved_original_image || null,
            upscaled_image: c.upscaled_image || null,
          })),
        }),
      });
      const data = await resp.json();
      if (data?.success && data.exists) {
        const nextMissing = new Set();
        const nextResolved = new Map();
        let metaSynced = false;
        for (const c of state.cards) {
          const rEntry = data.resolved?.[c.id];
          if (rEntry) {
            nextResolved.set(c.id, rEntry);
            if (rEntry.saved_original_image && !c.saved_original_image) {
              c.saved_original_image = rEntry.saved_original_image;
              c.saved_original = true;
              metaSynced = true;
            }
            if (rEntry.upscaled_image && !c.upscaled_image) {
              c.upscaled_image = rEntry.upscaled_image;
              c.upscaled = true;
              metaSynced = true;
            }
          }
          if (data.exists[c.id] === false) {
            nextMissing.add(c.id);
            if (c.selected) {
              c.selected = false;
              metaSynced = true;
            }
          }
        }
        missingSet = nextMissing;
        resolvedMap = nextResolved;
        if (metaSynced) {
          commitState({ syncServer: false });
        }
        render();
      }
    } catch (_) {
      /* ignore */
    }
  };

  const toggleCard = (cardId) => {
    const target = state.cards.find((c) => c.id === cardId);
    if (!target) return;
    target.selected = !target.selected;
    commitState();

    // 非筛选模式下直接就地更新选中样式与计数，避免重建选图池 DOM 造成滚动跳动或图片闪烁
    if (!filterSelectedOnly) {
      const cardEl = Array.from(root.querySelectorAll(".acp-card")).find(
        (el) => el.dataset.acpCardId === String(cardId)
      );
      if (cardEl) {
        const selectedCount = state.cards.filter((c) => c.selected).length;
        cardEl.classList.toggle("is-selected", Boolean(target.selected));
        const badge = cardEl.querySelector(".acp-check-badge");
        if (badge) {
          const idxStr = badge.dataset.acpIndex || "";
          badge.textContent = target.selected ? `✓ #${idxStr}` : `☐ #${idxStr}`;
        }
        const selPill = root.querySelector('[data-acp-role="selected-pill"]');
        if (selPill) {
          selPill.className = `acp-pill ${selectedCount > 0 ? "is-selected" : ""}`;
          selPill.textContent = `已选 ${selectedCount} 张`;
        }
        const run4kBtn = root.querySelector('[data-acp-role="run4k-btn"]');
        if (run4kBtn) {
          run4kBtn.disabled = selectedCount === 0;
          run4kBtn.textContent =
            selectedCount > 0 ? `⚡ 切4K并放大 (${selectedCount}张)` : "⚡ 先勾图再放大";
        }
        return;
      }
    }

    render();
  };

  const removeCard = (cardId) => {
    state.cards = state.cards.filter((c) => c.id !== cardId);
    missingSet.delete(cardId);
    commitState();
    render();
  };

  const applyFrameRatio = (paramsNode, ratioSpec) => {
    if (!paramsNode) return;
    writeLockUntil = Date.now() + 500;
    paramsNode._xb_syncing = true;
    wset(paramsNode, "width", ratioSpec.w);
    wset(paramsNode, "height", ratioSpec.h);
    paramsNode._xb_syncing = false;
    const aspectWidget = paramsNode.widgets?.find((x) => x.name === "aspect_ratio");
    const allowedValues = aspectWidget?.options?.values;
    const targetRatio =
      Array.isArray(allowedValues) && allowedValues.length > 0 && !allowedValues.includes(ratioSpec.full)
        ? "自定义"
        : ratioSpec.full;
    wset(paramsNode, "aspect_ratio", targetRatio);
    lastExternalSig = computeExternalSig();
    render();
  };

  const syncNodeBatchWithPrefs = (paramsNode) => {
    if (!paramsNode) return;
    const targetNodeBatch = prefs.sharePrompt ? prefs.drawCount : 1;
    const actual = Number(wget(paramsNode, "batch_size", 1)) || 1;
    if (actual !== targetNodeBatch) {
      writeLockUntil = Date.now() + 500;
      wset(paramsNode, "batch_size", targetNodeBatch);
    }
    lastObservedNodeBatch = targetNodeBatch;
  };

  const applyDrawCount = (paramsNode, count) => {
    const clamped = clampDrawCount(count, prefs.drawCount || 2);
    prefs.drawCount = clamped;
    savePrefs(prefs);
    if (paramsNode) {
      const targetNodeBatch = prefs.sharePrompt ? clamped : 1;
      writeLockUntil = Date.now() + 500;
      wset(paramsNode, "batch_size", targetNodeBatch);
      lastObservedNodeBatch = targetNodeBatch;
    }
    lastExternalSig = computeExternalSig();
    render();
  };

  const applySharePrompt = (paramsNode, share) => {
    prefs.sharePrompt = Boolean(share);
    savePrefs(prefs);
    if (paramsNode) {
      const targetNodeBatch = prefs.sharePrompt ? prefs.drawCount : 1;
      writeLockUntil = Date.now() + 500;
      wset(paramsNode, "batch_size", targetNodeBatch);
      lastObservedNodeBatch = targetNodeBatch;
    }
    lastExternalSig = computeExternalSig();
    render();
  };

  const commitLoraState = (loraNode, loraData, { pushToToggle = true } = {}) => {
    if (!loraNode) return;
    writeLockUntil = Date.now() + 600;
    const w = loraNode.widgets?.find((x) => x.name === "categories_json");
    if (!w) return;
    w.value = JSON.stringify(loraData);
    if (typeof loraNode._alcsRefreshFromWidget === "function") {
      loraNode._alcsRefreshFromWidget({ pushToToggle });
    } else {
      app.graph?.setDirtyCanvas?.(true, true);
    }
    lastExternalSig = computeExternalSig();
    render();
  };

  const renderPromptTab = (body, companions) => {
    const { randomNode, extraTextNode, fixedTextNode } = companions;

    if (!randomNode) {
      const tip = document.createElement("div");
      tip.className = "acp-sec";
      tip.textContent = "未在当前画布找到随机提示词节点 (AnimaV6RandomPrompt)。";
      body.appendChild(tip);
    } else {
      // 1) 一键弹出 Wardrobe 大面板
      const studioSec = document.createElement("div");
      studioSec.className = "acp-sec";

      const studioBtn = document.createElement("button");
      studioBtn.type = "button";
      studioBtn.className = "acp-studio-btn";
      studioBtn.textContent = "⚙ 打开 Wardrobe 可视化随机大面板";
      studioBtn.title = "打开角色立绘、服装库、场景预览与三层权重精细面板";
      studioBtn.addEventListener("click", () => {
        const btnWidget = randomNode.widgets?.find(
          (w) => w.type === "button" && String(w.name || "").includes("打开随机面板")
        );
        if (btnWidget?.callback) {
          btnWidget.callback();
        } else {
          showToast("未找到随机面板按钮，请确认 Wardrobe 插件已加载");
        }
      });
      studioSec.appendChild(studioBtn);

      // 展示已锁定角色 / 作品提示，防止忘记清空
      const selRoles = String(wget(randomNode, "selected_roles", "") || "").trim();
      const forceRole = String(wget(randomNode, "force_role", "") || "").trim();
      const roleWorks = String(wget(randomNode, "role_works", "") || "").trim();
      if (selRoles || forceRole || roleWorks) {
        const lockRow = document.createElement("div");
        lockRow.className = "acp-row";
        if (selRoles || forceRole) {
          const pill = document.createElement("div");
          pill.className = "acp-role-pill";
          pill.title = selRoles || forceRole;
          const sp = document.createElement("span");
          sp.textContent = `👤 锁定角色: ${selRoles || forceRole}`;
          const clr = document.createElement("button");
          clr.type = "button";
          clr.className = "acp-role-clear";
          clr.textContent = "✕";
          clr.title = "清空已选角色，恢复随机";
          clr.addEventListener("click", () => {
            writeLockUntil = Date.now() + 400;
            wset(randomNode, "selected_roles", "");
            wset(randomNode, "force_role", "");
            lastExternalSig = computeExternalSig();
            render();
          });
          pill.append(sp, clr);
          lockRow.appendChild(pill);
        }
        if (roleWorks) {
          const pill = document.createElement("div");
          pill.className = "acp-role-pill";
          pill.title = roleWorks;
          const sp = document.createElement("span");
          sp.textContent = `📚 限定作品: ${roleWorks}`;
          const clr = document.createElement("button");
          clr.type = "button";
          clr.className = "acp-role-clear";
          clr.textContent = "✕";
          clr.title = "清空作品限定";
          clr.addEventListener("click", () => {
            writeLockUntil = Date.now() + 400;
            wset(randomNode, "role_works", "");
            lastExternalSig = computeExternalSig();
            render();
          });
          pill.append(sp, clr);
          lockRow.appendChild(pill);
        }
        studioSec.appendChild(lockRow);
      }
      body.appendChild(studioSec);

      // 2) 档位分级
      const levelSec = document.createElement("div");
      levelSec.className = "acp-sec";
      const curLevel = String(wget(randomNode, "nsfw_level", "sfw"));
      levelSec.innerHTML = `<div class="acp-sec-head"><span>🔞 内容档位 (nsfw_level)</span><span class="acp-sec-sub">${curLevel}</span></div>`;
      const chipGrid = document.createElement("div");
      chipGrid.className = "acp-chip-grid";
      for (const lv of NSFW_LEVELS) {
        const btn = document.createElement("button");
        btn.type = "button";
        const isDanger = lv.key !== "sfw" && lv.key !== "suggestive";
        btn.className = `acp-chip${isDanger ? " is-nsfw" : ""}${curLevel === lv.key ? " is-active" : ""}`;
        btn.textContent = lv.label;
        btn.addEventListener("click", () => {
          writeLockUntil = Date.now() + 400;
          wset(randomNode, "nsfw_level", lv.key);
          lastExternalSig = computeExternalSig();
          render();
        });
        chipGrid.appendChild(btn);
      }
      levelSec.appendChild(chipGrid);
      body.appendChild(levelSec);

      // 3) 种子 & 核心参数
      const paramSec = document.createElement("div");
      paramSec.className = "acp-sec";

      const curSeed = Number(wget(randomNode, "seed", -1));
      const curCtrl = String(wget(randomNode, "control_after_generate", "fixed") || "fixed");
      const isAutoRandom = curSeed < 0 || curCtrl === "randomize";
      const seedHead = document.createElement("div");
      seedHead.className = "acp-sec-head";
      seedHead.innerHTML = `<span>🎲 随机种子</span><span class="acp-sec-sub">${isAutoRandom ? "每次抽卡重抽" : "固定可复现"}</span>`;
      paramSec.appendChild(seedHead);

      const seedRow = document.createElement("div");
      seedRow.className = "acp-seed-box";
      const seedInput = document.createElement("input");
      seedInput.type = "number";
      seedInput.className = "acp-input acp-seed-input";
      seedInput.value = String(curSeed);
      seedInput.addEventListener("change", () => {
        const val = parseInt(seedInput.value, 10);
        if (Number.isFinite(val)) {
          writeLockUntil = Date.now() + 400;
          wset(randomNode, "seed", val);
          if (val >= 0) wset(randomNode, "control_after_generate", "fixed");
          lastExternalSig = computeExternalSig();
          render();
        }
      });

      const rerollBtn = document.createElement("button");
      rerollBtn.type = "button";
      rerollBtn.className = "acp-btn";
      rerollBtn.textContent = "🔁 换值";
      rerollBtn.title = "立即换一个新的正整数种子并固定";
      rerollBtn.addEventListener("click", () => {
        writeLockUntil = Date.now() + 400;
        wset(randomNode, "seed", Math.floor(Math.random() * 2147483000));
        wset(randomNode, "control_after_generate", "fixed");
        lastExternalSig = computeExternalSig();
        render();
      });

      const alwaysRandBtn = document.createElement("button");
      alwaysRandBtn.type = "button";
      alwaysRandBtn.className = `acp-btn ${isAutoRandom ? "is-active" : ""}`;
      alwaysRandBtn.textContent = isAutoRandom ? "🎲 每次重抽" : "🔒 已固定";
      alwaysRandBtn.title = isAutoRandom
        ? "当前每次运行自动换词；点击锁定为当前随机种子"
        : "当前固定种子可复现；点击切回每次自动重抽";
      alwaysRandBtn.addEventListener("click", () => {
        writeLockUntil = Date.now() + 400;
        if (isAutoRandom) {
          if (curSeed < 0) wset(randomNode, "seed", Math.floor(Math.random() * 2147483000));
          wset(randomNode, "control_after_generate", "fixed");
        } else {
          wset(randomNode, "seed", -1);
          wset(randomNode, "control_after_generate", "fixed");
        }
        lastExternalSig = computeExternalSig();
        render();
      });

      seedRow.append(seedInput, rerollBtn, alwaysRandBtn);
      paramSec.appendChild(seedRow);

      // 行1：服装智配 & 胸部大小
      const rowA = document.createElement("div");
      rowA.className = "acp-row";

      const outfitWidget = randomNode.widgets?.find((w) => w.name === "outfit_style");
      const outfitOpts = outfitWidget?.options?.values?.length ? outfitWidget.options.values : FALLBACK_OUTFIT_STYLES;
      const fOutfit = document.createElement("div");
      fOutfit.className = "acp-field";
      fOutfit.innerHTML = `<label>服装智配</label>`;
      const sOutfit = document.createElement("select");
      sOutfit.className = "acp-select";
      const curOutfit = String(wget(randomNode, "outfit_style", "随机"));
      for (const opt of outfitOpts) {
        const o = document.createElement("option");
        o.value = opt;
        o.textContent = opt;
        if (opt === curOutfit) o.selected = true;
        sOutfit.appendChild(o);
      }
      sOutfit.addEventListener("change", () => {
        writeLockUntil = Date.now() + 400;
        wset(randomNode, "outfit_style", sOutfit.value);
        lastExternalSig = computeExternalSig();
      });
      fOutfit.appendChild(sOutfit);

      const breastWidget = randomNode.widgets?.find((w) => w.name === "breast_size");
      const breastOpts = breastWidget?.options?.values?.length ? breastWidget.options.values : BREAST_SIZE_CHOICES;
      const fBreast = document.createElement("div");
      fBreast.className = "acp-field";
      fBreast.innerHTML = `<label>身材胸围</label>`;
      const sBreast = document.createElement("select");
      sBreast.className = "acp-select";
      const curBreast = String(wget(randomNode, "breast_size", "不指定"));
      for (const opt of breastOpts) {
        const o = document.createElement("option");
        o.value = opt;
        o.textContent = opt;
        if (opt === curBreast) o.selected = true;
        sBreast.appendChild(o);
      }
      sBreast.addEventListener("change", () => {
        writeLockUntil = Date.now() + 400;
        wset(randomNode, "breast_size", sBreast.value);
        lastExternalSig = computeExternalSig();
      });
      fBreast.appendChild(sBreast);
      rowA.append(fOutfit, fBreast);
      paramSec.appendChild(rowA);

      // 行2：标签上限 & 基础概率
      const rowB = document.createElement("div");
      rowB.className = "acp-row";

      const fCap = document.createElement("div");
      fCap.className = "acp-field";
      fCap.innerHTML = `<label>词条上限</label>`;
      const sCap = document.createElement("select");
      sCap.className = "acp-select";
      const curCap = String(wget(randomNode, "tag_cap", "自动"));
      for (const opt of TAG_CAP_CHOICES) {
        const o = document.createElement("option");
        o.value = opt;
        o.textContent = opt;
        if (opt === curCap) o.selected = true;
        sCap.appendChild(o);
      }
      sCap.addEventListener("change", () => {
        writeLockUntil = Date.now() + 400;
        wset(randomNode, "tag_cap", sCap.value);
        lastExternalSig = computeExternalSig();
      });
      fCap.appendChild(sCap);

      const fProb = document.createElement("div");
      fProb.className = "acp-field";
      const curProb = Number(wget(randomNode, "base_prob", 0.65));
      fProb.innerHTML = `<label>附加词概率 (${curProb.toFixed(2)})</label>`;
      const sProb = document.createElement("input");
      sProb.type = "range";
      sProb.min = "0";
      sProb.max = "1";
      sProb.step = "0.05";
      sProb.value = String(curProb);
      sProb.style.cssText = "width:100%;accent-color:#3b82f6;cursor:pointer;";
      sProb.addEventListener("input", () => {
        const val = parseFloat(sProb.value);
        fProb.querySelector("label").textContent = `附加词概率 (${val.toFixed(2)})`;
        writeLockUntil = Date.now() + 400;
        wset(randomNode, "base_prob", val);
        lastExternalSig = computeExternalSig();
      });
      fProb.appendChild(sProb);
      rowB.append(fCap, fProb);
      paramSec.appendChild(rowB);

      body.appendChild(paramSec);
    }

    // 4) 附加词 / 画师串 (#1310)
    if (extraTextNode) {
      const extraSec = document.createElement("div");
      extraSec.className = "acp-sec";
      const head = document.createElement("div");
      head.className = "acp-sec-head";
      head.innerHTML = `<span>✍️ 附加词 / 画师串</span>`;
      const clrBtn = document.createElement("button");
      clrBtn.type = "button";
      clrBtn.className = "acp-btn";
      clrBtn.style.cssText = "padding:1px 6px;font-size:10px;";
      clrBtn.textContent = "清空";
      clrBtn.addEventListener("click", () => {
        writeLockUntil = Date.now() + 400;
        wset(extraTextNode, "text", "");
        lastExternalSig = computeExternalSig();
        render();
      });
      head.appendChild(clrBtn);

      const ta = document.createElement("textarea");
      ta.className = "acp-textarea";
      ta.placeholder = "拼到正向词末尾（如 @画师、sketch、或 {权重} 串）";
      ta.value = String(wget(extraTextNode, "text", "") || "");
      ta.addEventListener("input", () => {
        writeLockUntil = Date.now() + 800;
        wset(extraTextNode, "text", ta.value);
        lastExternalSig = computeExternalSig();
      });
      extraSec.append(head, ta);
      body.appendChild(extraSec);
    }

    // 5) 固定手写正文 (#1004, 可折叠)
    if (fixedTextNode) {
      const fixedVal = String(wget(fixedTextNode, "text", "") || "");
      const fixedSec = document.createElement("div");
      fixedSec.className = "acp-sec";
      const head = document.createElement("div");
      head.className = "acp-sec-head";
      head.style.cursor = "pointer";
      head.innerHTML = `<span>📝 固定手写正文 ${fixedVal.trim() ? "(已填)" : "(可选/空)"}</span><span class="acp-sec-sub">${prefs.fixedPromptOpen ? "▴" : "▾"}</span>`;
      head.addEventListener("click", () => {
        prefs.fixedPromptOpen = !prefs.fixedPromptOpen;
        savePrefs(prefs);
        render();
      });
      fixedSec.appendChild(head);

      if (prefs.fixedPromptOpen || fixedVal.trim()) {
        const ta = document.createElement("textarea");
        ta.className = "acp-textarea";
        ta.placeholder = "全局固定手写提示词（与随机提示词拼接）";
        ta.value = fixedVal;
        ta.addEventListener("input", () => {
          writeLockUntil = Date.now() + 800;
          wset(fixedTextNode, "text", ta.value);
          lastExternalSig = computeExternalSig();
        });
        fixedSec.appendChild(ta);
      }
      body.appendChild(fixedSec);
    }
  };

  const renderLoraTab = (body, companions) => {
    const { loraNode, triggerNode } = companions;
    if (!loraNode) {
      const tip = document.createElement("div");
      tip.className = "acp-sec";
      tip.textContent = "未在当前画布找到 LoRA 分类选择器 (AnimaLoraCategorySelector)。";
      body.appendChild(tip);
      return;
    }

    const loraData = parseLoraCategories(loraNode);
    if (!loraData) {
      const tip = document.createElement("div");
      tip.className = "acp-sec";
      tip.textContent = "未能解析 LoRA 分类配置。";
      body.appendChild(tip);
      return;
    }

    if (!loraLibraryCache) {
      fetchLoraLibrary().then(() => {
        if (prefs.activeTab === "lora" && prefs.sidebarOpen) render();
      });
    }

    const metaMap = new Map();
    for (const m of loraLibraryCache?.items || []) {
      if (m?.name) metaMap.set(m.name.toLowerCase(), m);
    }

    const persistRecipes = (nextRecipes) => {
      loraRecipes = saveLocalRecipes(nextRecipes);
      if (selectedRecipeId && !loraRecipes.some((r) => r.id === selectedRecipeId)) {
        selectedRecipeId = loraRecipes[0]?.id || "";
      } else if (!selectedRecipeId && loraRecipes.length) {
        selectedRecipeId = loraRecipes[0].id;
      }
      api
        .fetchApi("/anima-card-pool/lora_recipes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ recipes: loraRecipes }),
        })
        .then((r) => {
          if (r.ok) {
            try {
              localStorage.removeItem(LORA_RECIPES_DIRTY_KEY);
            } catch (_) {}
          } else {
            try {
              localStorage.setItem(LORA_RECIPES_DIRTY_KEY, "1");
            } catch (_) {}
          }
        })
        .catch(() => {
          try {
            localStorage.setItem(LORA_RECIPES_DIRTY_KEY, "1");
          } catch (_) {}
        });
    };

    const applyLoraRecipe = (recipe) => {
      if (!recipe) return;
      const targetMap = new Map();
      for (const it of recipe.items || []) {
        if (it?.name) targetMap.set(String(it.name).trim().toLowerCase(), it);
      }
      const matchedKeys = new Set();
      for (const cat of loraData.categories) {
        for (const item of cat.items || []) {
          const key = String(item.name || "").trim().toLowerCase();
          const hit = targetMap.get(key);
          if (hit) {
            item.active = true;
            item.strength = roundStrength(hit.strength);
            item.clipStrength = roundStrength(hit.clipStrength ?? hit.strength);
            matchedKeys.add(key);
          } else {
            item.active = false;
          }
        }
      }
      const missingNames = (recipe.items || [])
        .filter((it) => it?.name && !matchedKeys.has(String(it.name).trim().toLowerCase()))
        .map((it) => it.name);

      selectedRecipeId = recipe.id;
      recipeFormMode = null;
      recipeDeleteArmedId = "";
      commitLoraState(loraNode, loraData, { pushToToggle: true });

      if (missingNames.length) {
        showToast(
          `⚠ 已套用「${recipe.name}」（以下 ${missingNames.length} 个 LoRA 不在当前列表：${missingNames.join(", ")}）`,
          4200
        );
      } else if (!recipe.items?.length) {
        showToast(`✅ 已套用「${recipe.name}」（已关闭全部 LoRA）`);
      } else {
        showToast(`✅ 已套用「${recipe.name}」（启用 ${matchedKeys.size} 个 LoRA）`);
      }
    };

    const submitRecipeForm = (rawValue) => {
      const name = String(rawValue || "").trim();
      if (!name) {
        showToast("请输入配方名称", 2200);
        return;
      }
      if (recipeFormMode === "create") {
        if (loraRecipes.some((r) => r.name === name)) {
          showToast(`已存在「${name}」，请换个名称或用下方「覆盖」更新`, 3000);
          return;
        }
        const items = extractActiveLoraItems(loraData);
        const newRecipe = {
          id: `r_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
          name: name.slice(0, 64),
          items,
          updatedAt: Date.now(),
        };
        selectedRecipeId = newRecipe.id;
        recipeFormMode = null;
        recipeFormDraft = "";
        persistRecipes([...loraRecipes, newRecipe]);
        render();
        showToast(`✅ 已保存「${newRecipe.name}」（${items.length} 个 LoRA）`);
      } else if (recipeFormMode === "rename") {
        const target = loraRecipes.find((r) => r.id === selectedRecipeId);
        if (!target) {
          recipeFormMode = null;
          render();
          return;
        }
        if (loraRecipes.some((r) => r.id !== target.id && r.name === name)) {
          showToast(`已存在同名配方「${name}」`, 2800);
          return;
        }
        const nextList = loraRecipes.map((r) =>
          r.id === target.id ? { ...r, name: name.slice(0, 64), updatedAt: Date.now() } : r
        );
        recipeFormMode = null;
        recipeFormDraft = "";
        persistRecipes(nextList);
        render();
        showToast(`✅ 已重命名为「${name}」`);
      }
    };

    const activeItems = extractActiveLoraItems(loraData);
    const matchedRecipe = loraRecipes.find((r) => isRecipeMatched(r, activeItems)) || null;
    if (selectedRecipeId && !loraRecipes.some((r) => r.id === selectedRecipeId)) {
      selectedRecipeId = loraRecipes[0]?.id || "";
    }
    if (!selectedRecipeId && loraRecipes.length) {
      selectedRecipeId = matchedRecipe?.id || loraRecipes[0].id;
    }

    // ── 🧪 LoRA 配方区 ──
    const recipeSec = document.createElement("div");
    recipeSec.className = "acp-sec";

    const rHead = document.createElement("div");
    rHead.className = "acp-sec-head";
    const rTitle = document.createElement("span");
    rTitle.textContent = "🧪 LoRA 配方";
    const rHeadRight = document.createElement("div");
    rHeadRight.className = "acp-row";
    rHeadRight.style.gap = "5px";

    const rSub = document.createElement("span");
    rSub.className = "acp-sec-sub";
    rSub.textContent = matchedRecipe ? `命中: ${matchedRecipe.name}` : `${loraRecipes.length} 个`;

    const newRecipeBtn = document.createElement("button");
    newRecipeBtn.type = "button";
    newRecipeBtn.className = `acp-btn${recipeFormMode === "create" ? " is-active" : ""}`;
    newRecipeBtn.style.cssText = "padding:1px 7px;font-size:10.5px;";
    newRecipeBtn.textContent = "+ 存为配方";
    newRecipeBtn.title = "将当前勾选的 LoRA 组合与权重保存为新配方（默认命名 配方n）";
    newRecipeBtn.addEventListener("click", () => {
      if (recipeFormMode === "create") {
        recipeFormMode = null;
      } else {
        recipeFormMode = "create";
        recipeFormDraft = nextDefaultRecipeName(loraRecipes);
      }
      recipeDeleteArmedId = "";
      render();
    });

    rHeadRight.append(rSub, newRecipeBtn);
    rHead.append(rTitle, rHeadRight);
    recipeSec.appendChild(rHead);

    // 内联新建 / 改名输入框
    if (recipeFormMode === "create" || recipeFormMode === "rename") {
      const form = document.createElement("div");
      form.className = "acp-recipe-form";

      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "acp-input";
      inp.placeholder = recipeFormMode === "create" ? "输入配方名称（如 配方1）" : "输入新名称";
      inp.value = recipeFormDraft;
      inp.addEventListener("input", () => {
        recipeFormDraft = inp.value;
      });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          submitRecipeForm(inp.value);
        } else if (e.key === "Escape") {
          e.preventDefault();
          recipeFormMode = null;
          render();
        }
      });

      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "acp-btn is-active";
      okBtn.textContent = "保存";
      okBtn.addEventListener("click", () => submitRecipeForm(inp.value));

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "acp-btn";
      cancelBtn.textContent = "取消";
      cancelBtn.addEventListener("click", () => {
        recipeFormMode = null;
        render();
      });

      form.append(inp, okBtn, cancelBtn);
      recipeSec.appendChild(form);
      setTimeout(() => {
        if (inp.isConnected) {
          inp.focus();
          inp.select();
        }
      }, 0);
    }

    if (!loraRecipes.length) {
      const emptyTip = document.createElement("div");
      emptyTip.className = "acp-sec-sub";
      emptyTip.textContent = "暂无配方，勾选下方 LoRA 后点右上角「+ 存为配方」即可";
      recipeSec.appendChild(emptyTip);
    } else {
      // 快捷一键套用胶囊
      const pillsWrap = document.createElement("div");
      pillsWrap.className = "acp-recipe-pills";
      for (const r of loraRecipes) {
        const isMatched = matchedRecipe?.id === r.id;
        const isSel = selectedRecipeId === r.id;
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = `acp-recipe-chip${isMatched ? " is-active" : ""}${isSel ? " is-selected" : ""}`;
        chip.textContent = `${isMatched ? "✓ " : ""}${r.name} (${r.items?.length || 0})`;
        chip.title = formatRecipeTooltip(r);
        chip.addEventListener("click", () => applyLoraRecipe(r));
        pillsWrap.appendChild(chip);
      }
      recipeSec.appendChild(pillsWrap);

      // 下拉选择 + 套用/覆盖/改名/删除管理条
      const manageRow = document.createElement("div");
      manageRow.className = "acp-recipe-manage";

      const sel = document.createElement("select");
      sel.className = "acp-select";
      sel.title = "选择配方后可直接套用、覆盖更新、改名或删除";
      for (const r of loraRecipes) {
        const opt = document.createElement("option");
        opt.value = r.id;
        opt.textContent = `${r.name} (${r.items?.length || 0})`;
        if (r.id === selectedRecipeId) opt.selected = true;
        sel.appendChild(opt);
      }
      sel.addEventListener("change", () => {
        selectedRecipeId = sel.value;
        recipeDeleteArmedId = "";
        render();
      });

      const applySelBtn = document.createElement("button");
      applySelBtn.type = "button";
      applySelBtn.className = "acp-btn is-active";
      applySelBtn.textContent = "套用";
      applySelBtn.title = "立即套用当前选中的配方";
      applySelBtn.addEventListener("click", () => {
        const target = loraRecipes.find((r) => r.id === selectedRecipeId);
        if (target) applyLoraRecipe(target);
      });

      const overwriteBtn = document.createElement("button");
      overwriteBtn.type = "button";
      overwriteBtn.className = "acp-btn";
      overwriteBtn.textContent = "覆盖";
      overwriteBtn.title = "用当前 LoRA 组合与权重覆盖更新选中配方";
      overwriteBtn.addEventListener("click", () => {
        const target = loraRecipes.find((r) => r.id === selectedRecipeId);
        if (!target) return;
        const items = extractActiveLoraItems(loraData);
        const nextList = loraRecipes.map((r) =>
          r.id === target.id ? { ...r, items, updatedAt: Date.now() } : r
        );
        recipeDeleteArmedId = "";
        persistRecipes(nextList);
        render();
        showToast(`✅ 已用当前组合覆盖「${target.name}」（${items.length} 个 LoRA）`);
      });

      const renameBtn = document.createElement("button");
      renameBtn.type = "button";
      renameBtn.className = "acp-btn";
      renameBtn.textContent = "改名";
      renameBtn.title = "重命名当前选中的配方";
      renameBtn.addEventListener("click", () => {
        const target = loraRecipes.find((r) => r.id === selectedRecipeId);
        if (!target) return;
        if (recipeFormMode === "rename") {
          recipeFormMode = null;
        } else {
          recipeFormMode = "rename";
          recipeFormDraft = target.name;
        }
        recipeDeleteArmedId = "";
        render();
      });

      const isDelArmed = recipeDeleteArmedId === selectedRecipeId;
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = `acp-btn is-danger${isDelArmed ? " is-active" : ""}`;
      if (isDelArmed) delBtn.style.cssText = "background:#7f1d1d;border-color:#f87171;color:#fff;";
      delBtn.textContent = isDelArmed ? "确认?" : "删";
      delBtn.title = isDelArmed ? "再次点击确认删除此配方" : "删除当前选中的配方";
      delBtn.addEventListener("click", () => {
        const target = loraRecipes.find((r) => r.id === selectedRecipeId);
        if (!target) return;
        if (recipeDeleteArmedId !== target.id) {
          recipeDeleteArmedId = target.id;
          clearTimeout(recipeDeleteTimer);
          recipeDeleteTimer = setTimeout(() => {
            if (recipeDeleteArmedId === target.id) {
              recipeDeleteArmedId = "";
              render();
            }
          }, 2600);
          render();
          return;
        }
        clearTimeout(recipeDeleteTimer);
        recipeDeleteArmedId = "";
        recipeFormMode = null;
        const nextList = loraRecipes.filter((r) => r.id !== target.id);
        persistRecipes(nextList);
        render();
        showToast(`🗑 已删除配方「${target.name}」`);
      });

      manageRow.append(sel, applySelBtn, overwriteBtn, renameBtn, delBtn);
      recipeSec.appendChild(manageRow);
    }

    body.appendChild(recipeSec);

    // 顶部展开/收起
    const bar = document.createElement("div");
    bar.className = "acp-row";
    bar.style.justifyContent = "space-between";
    let totalOn = 0;
    for (const cat of loraData.categories) {
      totalOn += (cat.items || []).filter((x) => x.active).length;
    }
    const sumEl = document.createElement("span");
    sumEl.className = "acp-sec-sub";
    sumEl.textContent = `当前启用 ${totalOn} 个 LoRA（实时同步 #${loraNode.id}）`;

    const barBtns = document.createElement("div");
    barBtns.className = "acp-row";
    const expBtn = document.createElement("button");
    expBtn.type = "button";
    expBtn.className = "acp-btn";
    expBtn.style.padding = "2px 7px";
    expBtn.textContent = "全展开";
    expBtn.addEventListener("click", () => {
      for (const c of loraData.categories) prefs.catExpanded[c.id] = true;
      savePrefs(prefs);
      render();
    });
    const colBtn = document.createElement("button");
    colBtn.type = "button";
    colBtn.className = "acp-btn";
    colBtn.style.padding = "2px 7px";
    colBtn.textContent = "全收起";
    colBtn.addEventListener("click", () => {
      for (const c of loraData.categories) prefs.catExpanded[c.id] = false;
      savePrefs(prefs);
      render();
    });
    barBtns.append(expBtn, colBtn);
    bar.append(sumEl, barBtns);
    body.appendChild(bar);

    // 各分类列表
    for (const cat of loraData.categories) {
      const items = cat.items || [];
      const activeItems = items.filter((x) => x.active);
      const isOpen = Boolean(prefs.catExpanded[cat.id]);

      const box = document.createElement("div");
      box.className = `acp-lora-cat${activeItems.length ? " has-active" : ""}`;

      const head = document.createElement("div");
      head.className = "acp-lora-head";
      head.innerHTML = `
        <span>${cat.icon || "📦"} ${cat.title}</span>
        <span class="acp-lora-badge ${activeItems.length ? "has-active" : ""}">${activeItems.length}/${items.length} ${isOpen ? "▴" : "▾"}</span>
      `;
      head.addEventListener("click", () => {
        prefs.catExpanded[cat.id] = !isOpen;
        savePrefs(prefs);
        render();
      });
      box.appendChild(head);

      if (!isOpen && activeItems.length > 0) {
        const pills = document.createElement("div");
        pills.className = "acp-lora-pills";
        for (const it of activeItems) {
          const p = document.createElement("span");
          p.className = "acp-lora-pill";
          p.textContent = `${it.name} (${formatStrength(it.strength)})`;
          p.title = p.textContent;
          pills.appendChild(p);
        }
        box.appendChild(pills);
      }

      if (isOpen) {
        const list = document.createElement("div");
        list.className = "acp-lora-list";
        for (const it of items) {
          const meta = metaMap.get(String(it.name || "").toLowerCase());
          const row = document.createElement("div");
          row.className = `acp-lora-item${it.active ? " is-active" : ""}`;
          const tips = meta?.usage_tips || {};
          const rangeTxt =
            tips.strength_min !== undefined && tips.strength_max !== undefined
              ? `推荐 ${tips.strength_min}~${tips.strength_max}`
              : "";
          row.title = [
            it.name,
            rangeTxt,
            meta?.trained_words?.length ? `触发词: ${meta.trained_words.join(", ")}` : "",
            meta?.notes || "",
          ]
            .filter(Boolean)
            .join("\n");

          const lbl = document.createElement("label");
          lbl.className = "acp-lora-check";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = Boolean(it.active);
          cb.addEventListener("change", () => {
            it.active = cb.checked;
            commitLoraState(loraNode, loraData, { pushToToggle: true });
          });
          const nm = document.createElement("span");
          nm.className = "acp-lora-name";
          nm.textContent = it.name;
          lbl.append(cb, nm);

          const wCtrl = document.createElement("div");
          wCtrl.className = "acp-lora-w";

          const minus = document.createElement("button");
          minus.type = "button";
          minus.className = "acp-w-btn";
          minus.textContent = "-";
          minus.addEventListener("click", () => {
            const next = roundStrength((it.strength ?? 1) - 0.05);
            it.strength = next;
            it.clipStrength = next;
            commitLoraState(loraNode, loraData, { pushToToggle: false });
          });

          const wIn = document.createElement("input");
          wIn.type = "text";
          wIn.className = "acp-w-val";
          wIn.value = formatStrength(it.strength);
          wIn.addEventListener("change", () => {
            const parsed = parseFloat(wIn.value);
            if (Number.isFinite(parsed)) {
              const next = roundStrength(parsed);
              it.strength = next;
              it.clipStrength = next;
              commitLoraState(loraNode, loraData, { pushToToggle: false });
            } else {
              wIn.value = formatStrength(it.strength);
            }
          });
          wIn.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              wIn.blur();
            }
          });

          const plus = document.createElement("button");
          plus.type = "button";
          plus.className = "acp-w-btn";
          plus.textContent = "+";
          plus.addEventListener("click", () => {
            const next = roundStrength((it.strength ?? 1) + 0.05);
            it.strength = next;
            it.clipStrength = next;
            commitLoraState(loraNode, loraData, { pushToToggle: false });
          });

          wCtrl.append(minus, wIn, plus);
          row.append(lbl, wCtrl);
          list.appendChild(row);
        }
        box.appendChild(list);
      }

      body.appendChild(box);
    }

    // 底部触发词开关同步 (#1075 TriggerWord Toggle)
    if (triggerNode?.tagWidget) {
      const tags = Array.isArray(triggerNode.tagWidget.value) ? triggerNode.tagWidget.value : [];
      const twSec = document.createElement("div");
      twSec.className = "acp-sec";
      twSec.innerHTML = `<div class="acp-sec-head"><span>🏷️ 触发词开关（点胶囊启停）</span><span class="acp-sec-sub">${tags.filter((t) => t.active).length}/${tags.length}</span></div>`;

      if (!tags.length) {
        const empty = document.createElement("div");
        empty.className = "acp-sec-sub";
        empty.textContent = "当前无触发词";
        twSec.appendChild(empty);
      } else {
        const wrap = document.createElement("div");
        wrap.className = "acp-tw-wrap";
        tags.forEach((tag, idx) => {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = `acp-tw-chip${tag.active ? " is-active" : ""}`;
          chip.textContent = `${tag.active ? "✓ " : ""}${tag.text}`;
          chip.title = `${tag.text}\n点击开启/关闭此组触发词`;
          chip.addEventListener("click", () => {
            writeLockUntil = Date.now() + 500;
            const current = Array.isArray(triggerNode.tagWidget.value)
              ? triggerNode.tagWidget.value
              : [];
            const next = current.map((t, i) => {
              if (i !== idx) return t;
              const nextActive = !t.active;
              return {
                ...t,
                active: nextActive,
                items: Array.isArray(t.items)
                  ? t.items.map((it) => ({ ...it, active: nextActive }))
                  : t.items,
              };
            });
            triggerNode.tagWidget.value = next;
            triggerNode.applyTriggerHighlightState?.();
            app.graph?.setDirtyCanvas?.(true, true);
            lastExternalSig = computeExternalSig();
            render();
          });
          wrap.appendChild(chip);
        });
        twSec.appendChild(wrap);
      }
      body.appendChild(twSec);
    }
  };

  const render = (opts = {}) => {
    ensureDomWidthUnpinned();
    const prevSide = root.querySelector(".acp-side-body");
    const prevGrid = root.querySelector(".acp-grid-wrap");
    const prevSideScroll = opts?.resetSideScroll ? 0 : prevSide ? prevSide.scrollTop : 0;
    const prevGridScroll = opts?.resetGridScroll ? 0 : prevGrid ? prevGrid.scrollTop : 0;
    root.innerHTML = "";

    const companions = findCompanionNodes(node);
    const { paramsNode, randomNode, loraNode } = companions;
    const aliveCards = state.cards.filter((c) => !missingSet.has(c.id));
    const totalCount = aliveCards.length;
    const selectedCards = aliveCards.filter((c) => c.selected);
    const selectedCount = selectedCards.length;
    const missingCount = state.cards.length - aliveCards.length;
    const stageLabel = getActiveStageInfo(node);
    const useCardLora = useCardLoraWidget ? Boolean(useCardLoraWidget.value) : true;

    const curRatioFull = String(wget(paramsNode, "aspect_ratio", "") || "");
    const curW = Number(wget(paramsNode, "width", 720)) || 720;
    const curH = Number(wget(paramsNode, "height", 1280)) || 1280;
    const drawCount = clampDrawCount(prefs.drawCount, 2);
    const isSharedPrompt = Boolean(prefs.sharePrompt);

    // ── 1. 顶部总控栏 ──
    const topbar = document.createElement("div");
    topbar.className = "acp-topbar";

    const topLeft = document.createElement("div");
    topLeft.className = "acp-top-left";

    const toggleSidebarBtn = document.createElement("button");
    toggleSidebarBtn.type = "button";
    toggleSidebarBtn.className = `acp-btn ${prefs.sidebarOpen ? "is-active" : ""}`;
    toggleSidebarBtn.textContent = prefs.sidebarOpen ? "« 收起参数" : "» 展开参数";
    toggleSidebarBtn.title = "展开或收起左侧提示词 / LoRA 控制栏";
    toggleSidebarBtn.addEventListener("click", () => {
      prefs.sidebarOpen = !prefs.sidebarOpen;
      savePrefs(prefs);
      render();
    });

    const brand = document.createElement("span");
    brand.className = "acp-brand";
    brand.textContent = "🎮 Anima 抽卡驾驶舱";

    // 阶段切换段
    const stageSeg = document.createElement("div");
    stageSeg.className = "acp-seg";
    const s1Btn = document.createElement("button");
    s1Btn.type = "button";
    s1Btn.className = `acp-seg-btn${stageLabel === "抽卡" ? " is-active" : ""}`;
    s1Btn.textContent = "🎴 抽原图";
    s1Btn.title = "仅开启①原图抽卡，静音②4K放大";
    s1Btn.addEventListener("click", () => {
      switchWorkflowStage(node, "stage1");
      lastExternalSig = computeExternalSig();
      render();
    });
    const s2Btn = document.createElement("button");
    s2Btn.type = "button";
    s2Btn.className = `acp-seg-btn${stageLabel === "4K" ? " is-active-4k" : ""}`;
    s2Btn.textContent = "⚡ 4K放大";
    s2Btn.title = "仅开启②4K放大重绘，静音①原图抽卡";
    s2Btn.addEventListener("click", () => {
      switchWorkflowStage(node, "stage2");
      lastExternalSig = computeExternalSig();
      render();
    });
    stageSeg.append(s1Btn, s2Btn);

    topLeft.append(toggleSidebarBtn, brand, stageSeg);

    // 中部：画幅比例 + 抽卡数量
    const topMid = document.createElement("div");
    topMid.className = "acp-top-mid";

    if (paramsNode) {
      const ratioSeg = document.createElement("div");
      ratioSeg.className = "acp-seg";
      for (const r of FRAME_RATIOS) {
        const btn = document.createElement("button");
        btn.type = "button";
        const isHit =
          curRatioFull === r.full ||
          curRatioFull.startsWith(`${r.key} `) ||
          (curRatioFull === "自定义" && curW === r.w && curH === r.h);
        btn.className = `acp-seg-btn${isHit ? " is-active" : ""}`;
        btn.textContent = r.label;
        const dim4k = calc4kDim(r.w, r.h);
        btn.title = `${r.desc ? `${r.desc} · ` : ""}${r.full}（一采 ${r.w}×${r.h} → 4K ${dim4k}）`;
        btn.addEventListener("click", () => applyFrameRatio(paramsNode, r));
        ratioSeg.appendChild(btn);
      }

      const dimBadge = document.createElement("span");
      dimBadge.className = "acp-dim-badge";
      dimBadge.textContent = `${curW}×${curH}`;
      const cur4k = calc4kDim(curW, curH);
      dimBadge.title = `当前原图分辨率：${curW}×${curH}（4K放大长边 3840 输出：${cur4k}，来自 #${paramsNode.id}）`;

      topMid.append(ratioSeg, dimBadge);
    }

    const batchLbl = document.createElement("span");
    batchLbl.className = "acp-top-label";
    batchLbl.textContent = "抽卡数:";

    const batchSeg = document.createElement("div");
    batchSeg.className = "acp-seg";
    for (const n of [1, 2, 3, 4]) {
      const bBtn = document.createElement("button");
      bBtn.type = "button";
      bBtn.className = `acp-seg-btn${drawCount === n ? " is-active" : ""}`;
      bBtn.textContent = String(n);
      bBtn.title = isSharedPrompt
        ? `单批同时抽 ${n} 张（共用随机词）`
        : `连续抽 ${n} 张（每张独立随机词）`;
      bBtn.addEventListener("click", () => applyDrawCount(paramsNode, n));
      batchSeg.appendChild(bBtn);
    }

    const batchInput = document.createElement("input");
    batchInput.type = "number";
    batchInput.min = "1";
    batchInput.max = "16";
    batchInput.className = "acp-batch-input";
    batchInput.value = String(drawCount);
    batchInput.title = "自定义抽卡数量 (1~16)";
    batchInput.addEventListener("change", () => applyDrawCount(paramsNode, batchInput.value));

    const modeSeg = document.createElement("div");
    modeSeg.className = "acp-seg";

    const indepBtn = document.createElement("button");
    indepBtn.type = "button";
    indepBtn.className = `acp-seg-btn${!isSharedPrompt ? " is-active" : ""}`;
    indepBtn.textContent = "🎲 独立随机词";
    indepBtn.title =
      "不共用随机提示词（默认）：点【立即抽卡】会按抽卡数排队连跑多轮，每张独立重抽随机词（#1116 批量=1，8G显存更稳）";
    indepBtn.addEventListener("click", () => applySharePrompt(paramsNode, false));

    const sharedBtn = document.createElement("button");
    sharedBtn.type = "button";
    sharedBtn.className = `acp-seg-btn${isSharedPrompt ? " is-active-shared" : ""}`;
    sharedBtn.textContent = "📋 共用随机词";
    sharedBtn.title =
      "共用同一组随机提示词：1次GPU批处理并行出多张同词不同种子的图（#1116 批量=抽卡数，出图更快但提示词相同）";
    sharedBtn.addEventListener("click", () => applySharePrompt(paramsNode, true));

    modeSeg.append(indepBtn, sharedBtn);

    const topRow1Right = document.createElement("div");
    topRow1Right.className = "acp-top-right";
    topRow1Right.append(modeSeg);

    topMid.append(batchLbl, batchSeg, batchInput);

    // 第2行右侧：两大核心行动按钮（贴右对齐）
    const topRight = document.createElement("div");
    topRight.className = "acp-top-right";

    const drawBtn = document.createElement("button");
    drawBtn.type = "button";
    drawBtn.className = "acp-btn is-draw";
    drawBtn.textContent = `🎴 立即抽卡 (${drawCount}张)`;
    drawBtn.title = isSharedPrompt
      ? `共用随机词批抽：切到①原图抽卡，单轮并行生成 ${drawCount} 张同词不同种子的原图`
      : `各自独立随机词：切到①原图抽卡，自动排队 ${drawCount} 轮，每张独立重抽随机词`;
    drawBtn.addEventListener("click", () => {
      switchWorkflowStage(node, "stage1");
      syncNodeBatchWithPrefs(paramsNode);
      if (!isSharedPrompt && drawCount > 1 && randomNode) {
        const curSeed = Number(wget(randomNode, "seed", -1));
        const curCtrl = String(wget(randomNode, "control_after_generate", "fixed") || "fixed");
        const isAutoRandom = curSeed < 0 || curCtrl === "randomize";
        if (!isAutoRandom) {
          showToast("提示：随机词种子当前已固定，如需每张不同请在左侧点「每次重抽」", 3600);
        }
      }
      lastExternalSig = computeExternalSig();
      render();
      if (typeof app.queuePrompt === "function") {
        app.queuePrompt(0, isSharedPrompt ? 1 : drawCount);
      } else {
        showToast("已切换到【① 原图抽卡】，请点运行");
      }
    });

    const run4kBtn = document.createElement("button");
    run4kBtn.type = "button";
    run4kBtn.className = "acp-btn is-primary";
    run4kBtn.dataset.acpRole = "run4k-btn";
    run4kBtn.disabled = selectedCount === 0;
    run4kBtn.textContent = selectedCount > 0 ? `⚡ 切4K并放大 (${selectedCount}张)` : "⚡ 先勾图再放大";
    run4kBtn.title = "自动切到②4K放大重绘阶段，并立即提交队列逐张放大选中原图";
    run4kBtn.addEventListener("click", () => {
      if (selectedCount === 0) return;
      switchWorkflowStage(node, "stage2");
      lastExternalSig = computeExternalSig();
      render();
      if (typeof app.queuePrompt === "function") {
        app.queuePrompt(0, 1);
      } else {
        showToast("已切到【② 4K 放大重绘】阶段，请点运行");
      }
    });

    topRight.append(drawBtn, run4kBtn);

    const topRow1 = document.createElement("div");
    topRow1.className = "acp-top-row";
    topRow1.append(topLeft, topRow1Right);

    const topRow2 = document.createElement("div");
    topRow2.className = "acp-top-row";
    topRow2.append(topMid, topRight);

    topbar.append(topRow1, topRow2);
    root.appendChild(topbar);

    // ── 2. 下方左右分栏 ──
    const split = document.createElement("div");
    split.className = "acp-main-split";

    // 左侧控制抽屉
    const sidebar = document.createElement("div");
    sidebar.className = `acp-sidebar${prefs.sidebarOpen ? "" : " is-collapsed"}`;

    if (prefs.sidebarOpen) {
      let activeLoraCount = 0;
      const loraData = loraNode ? parseLoraCategories(loraNode) : null;
      if (loraData) {
        for (const cat of loraData.categories) {
          activeLoraCount += (cat.items || []).filter((x) => x.active).length;
        }
      }

      const tabs = document.createElement("div");
      tabs.className = "acp-tabs";

      const tabPrompt = document.createElement("button");
      tabPrompt.type = "button";
      tabPrompt.className = `acp-tab${prefs.activeTab === "prompt" ? " is-active" : ""}`;
      tabPrompt.textContent = "🎲 提示词 & 随机";
      tabPrompt.addEventListener("click", () => {
        prefs.activeTab = "prompt";
        savePrefs(prefs);
        render({ resetSideScroll: true });
      });

      const tabLora = document.createElement("button");
      tabLora.type = "button";
      tabLora.className = `acp-tab${prefs.activeTab === "lora" ? " is-active" : ""}`;
      tabLora.textContent = `🎨 画风 & LoRA (${activeLoraCount})`;
      tabLora.addEventListener("click", () => {
        prefs.activeTab = "lora";
        savePrefs(prefs);
        render({ resetSideScroll: true });
      });

      tabs.append(tabPrompt, tabLora);
      sidebar.appendChild(tabs);

      const sideBody = document.createElement("div");
      sideBody.className = "acp-side-body";
      if (prefs.activeTab === "lora") {
        renderLoraTab(sideBody, companions);
      } else {
        renderPromptTab(sideBody, companions);
      }
      sidebar.appendChild(sideBody);
    }

    split.appendChild(sidebar);

    // 右侧选图池主区
    const poolPane = document.createElement("div");
    poolPane.className = "acp-pool-pane";

    const poolBar = document.createElement("div");
    poolBar.className = "acp-pool-bar";

    const stats = document.createElement("div");
    stats.className = "acp-stats";
    const poolIdVal = node.widgets?.find((w) => w.name === "pool_id")?.value ?? 1;
    stats.innerHTML = `
      <span style="font-weight:700;color:#dbe4f3;">🎴 选图池 #${poolIdVal}</span>
      <span class="acp-pill">池内 ${totalCount} 张</span>
      <span class="acp-pill ${selectedCount > 0 ? "is-selected" : ""}" data-acp-role="selected-pill">已选 ${selectedCount} 张</span>
    `;
    poolBar.appendChild(stats);

    const restoreLoraToPanel = (card) => {
      const snap = parseCardLoraSnapshot(card);
      if (!snap.hasSnapshot) {
        showToast("该卡片未记录 LoRA 快照");
        return;
      }
      if (!loraNode) {
        showToast("未找到 LoRA 分类选择器节点", 3000);
        return;
      }
      const loraData = parseLoraCategories(loraNode);
      if (!loraData) {
        showToast("无法解析 LoRA 分类配置", 3000);
        return;
      }
      const snapMap = new Map();
      for (const it of snap.items) {
        if (it.name) snapMap.set(it.name.toLowerCase(), it);
      }
      const matchedKeys = new Set();
      for (const cat of loraData.categories) {
        for (const item of cat.items || []) {
          const key = String(item.name || "").trim().toLowerCase();
          const hit = snapMap.get(key);
          if (hit) {
            item.active = true;
            item.strength = roundStrength(hit.model_strength);
            item.clipStrength = roundStrength(hit.clip_strength);
            matchedKeys.add(key);
          } else {
            item.active = false;
          }
        }
      }
      const missingInPanel = snap.items
        .filter((it) => it.name && !matchedKeys.has(it.name.toLowerCase()))
        .map((it) => it.name);
      commitLoraState(loraNode, loraData, { pushToToggle: true });
      if (missingInPanel.length) {
        showToast(`已套用快照 LoRA；未在分类列表中的项：${missingInPanel.join(", ")}`, 3800);
      } else {
        showToast(`✅ 已将 ${snap.items.length} 个快照 LoRA 套用到左侧面板`);
      }
    };

    const actions = document.createElement("div");
    actions.className = "acp-actions";

    if (useCardLoraWidget) {
      const snapModeBtn = document.createElement("button");
      snapModeBtn.type = "button";
      snapModeBtn.className = `acp-btn ${useCardLora ? "is-snap-on" : "is-snap-off"}`;
      snapModeBtn.textContent = useCardLora ? "🔒 随卡LoRA" : "🎛️ 用当前LoRA";
      snapModeBtn.title = useCardLora
        ? "当前开启：4K 放大时自动还原每张原卡抽卡时的 LoRA 与权重（点击可改为强行使用左侧当前 LoRA）"
        : "当前关闭：4K 放大时忽略原卡快照，统一改用左侧当前面板勾选的 LoRA（点击恢复随卡LoRA）";
      snapModeBtn.addEventListener("click", () => {
        writeLockUntil = Date.now() + 400;
        useCardLoraWidget.value = !Boolean(useCardLoraWidget.value);
        app.graph?.setDirtyCanvas?.(true, true);
        lastExternalSig = computeExternalSig();
        render();
      });
      actions.appendChild(snapModeBtn);
    }

    const selectAllBtn = document.createElement("button");
    selectAllBtn.type = "button";
    selectAllBtn.className = "acp-btn";
    selectAllBtn.textContent = "全选";
    selectAllBtn.addEventListener("click", () => {
      for (const c of state.cards) {
        if (!missingSet.has(c.id)) c.selected = true;
      }
      commitState();
      render();
    });

    const uncheckAllBtn = document.createElement("button");
    uncheckAllBtn.type = "button";
    uncheckAllBtn.className = "acp-btn";
    uncheckAllBtn.textContent = "取消勾选";
    uncheckAllBtn.addEventListener("click", () => {
      for (const c of state.cards) c.selected = false;
      commitState();
      render();
    });

    const filterBtn = document.createElement("button");
    filterBtn.type = "button";
    filterBtn.className = `acp-btn ${filterSelectedOnly ? "is-active" : ""}`;
    filterBtn.textContent = filterSelectedOnly ? "显示全部" : "仅看已选";
    filterBtn.addEventListener("click", () => {
      filterSelectedOnly = !filterSelectedOnly;
      render({ resetGridScroll: true });
    });

    const trimUnselectedBtn = document.createElement("button");
    trimUnselectedBtn.type = "button";
    trimUnselectedBtn.className = "acp-btn";
    trimUnselectedBtn.textContent = "清未选";
    trimUnselectedBtn.title = "只保留已勾选的好图，清除未选废卡";
    trimUnselectedBtn.addEventListener("click", () => {
      state.cards = state.cards.filter((c) => c.selected && !missingSet.has(c.id));
      commitState();
      render();
    });

    actions.append(selectAllBtn, uncheckAllBtn, filterBtn, trimUnselectedBtn);

    if (missingCount > 0) {
      const cleanMissingBtn = document.createElement("button");
      cleanMissingBtn.type = "button";
      cleanMissingBtn.className = "acp-btn is-danger";
      cleanMissingBtn.textContent = `清失效(${missingCount})`;
      cleanMissingBtn.addEventListener("click", () => {
        state.cards = state.cards.filter((c) => !missingSet.has(c.id));
        missingSet.clear();
        commitState();
        render();
      });
      actions.appendChild(cleanMissingBtn);
    }

    const clearAllBtn = document.createElement("button");
    clearAllBtn.type = "button";
    clearAllBtn.className = "acp-btn is-danger";
    clearAllBtn.textContent = clearConfirmArmed ? "确认清空?" : "清空池";
    clearAllBtn.addEventListener("click", () => {
      if (!clearConfirmArmed) {
        clearConfirmArmed = true;
        render();
        if (clearConfirmTimer) clearTimeout(clearConfirmTimer);
        clearConfirmTimer = setTimeout(() => {
          clearConfirmArmed = false;
          render();
        }, 2800);
        return;
      }
      clearConfirmArmed = false;
      if (clearConfirmTimer) clearTimeout(clearConfirmTimer);
      state.cards = [];
      missingSet.clear();
      commitState();
      render();
    });
    actions.appendChild(clearAllBtn);

    poolBar.appendChild(actions);
    poolPane.appendChild(poolBar);

    // 卡片网格
    const gridWrap = document.createElement("div");
    gridWrap.className = "acp-grid-wrap";

    const visibleCards = filterSelectedOnly ? selectedCards : aliveCards;

    if (visibleCards.length === 0) {
      const empty = document.createElement("div");
      empty.className = "acp-empty";
      empty.innerHTML = `
        <div class="acp-empty-icon">${filterSelectedOnly ? "☑️" : "🎴"}</div>
        <div class="acp-empty-main">${
          filterSelectedOnly
            ? "暂无已选中的卡片"
            : missingCount > 0
              ? `已自动屏蔽 ${missingCount} 张重启失效的临时原图`
              : "选图池还是空的"
        }</div>
        <div class="acp-empty-sub">${
          filterSelectedOnly
            ? "点击「显示全部」查看所有刚抽出的原图并打勾。"
            : missingCount > 0
              ? "未留档且未做 4K 的临时图会随 ComfyUI 重启自动清理，已留档原图或 4K 成品会自动保留；点击右上角【🎴 立即抽卡】即可继续生成。"
              : "在顶部选好画幅与抽卡数、左侧调好提示词与画风后，直接点右上角【🎴 立即抽卡】即可；抽出的原图都会汇总到这里。"
        }</div>
      `;
      gridWrap.appendChild(empty);
    } else {
      const grid = document.createElement("div");
      grid.className = "acp-grid";

      visibleCards.forEach((card, vIdx) => {
        const resolvedInfo = resolvedMap.get(card.id) || null;
        const srcKind = resolvedInfo?.source || "";
        const isMissing = missingSet.has(card.id);
        const snap = parseCardLoraSnapshot(card);
        const cardEl = document.createElement("div");
        cardEl.className = `acp-card${card.selected ? " is-selected" : ""}${isMissing ? " is-missing" : ""}`;
        cardEl.dataset.acpCardId = String(card.id);
        const loraHint = snap.hasSnapshot
          ? snap.items.length
            ? `LoRA快照(${snap.items.length})：${snap.items.map((x) => `${x.name}:${formatStrength(x.model_strength)}`).join(", ")}`
            : "LoRA快照：纯底模(0)"
          : "LoRA快照：未记录(用当前面板)";
        const fallbackHint =
          srcKind === "upscaled_fallback"
            ? "\n[状态] 一采临时缓存已过期，当前展示已存 4K 成品图（不再保留原一采像素/PNG原始信息）"
            : srcKind === "saved_original" && (card.type || "temp") === "temp"
            ? "\n[状态] 一采临时缓存已过期，已自动切换读取留档原图"
            : "";
        cardEl.title = `${loraHint}${fallbackHint}${card.prompt_text ? `\n正向词：${card.prompt_text}` : ""}`;

        const lbCallbacks = {
          onToggle: toggleCard,
          onSaveOriginal: saveOriginal,
          onRestoreLoraToPanel: restoreLoraToPanel,
          getResolvedInfo: (cid) => resolvedMap.get(cid) || null,
        };
        cardEl.addEventListener("click", () => toggleCard(card.id));
        cardEl.addEventListener("dblclick", () => {
          openLightbox(visibleCards, vIdx, lbCallbacks);
        });

        const thumbBox = document.createElement("div");
        thumbBox.className = "acp-thumb-box";

        const img = document.createElement("img");
        img.className = "acp-thumb";
        img.loading = "lazy";
        const candidates = [];
        if (resolvedInfo?.display_info?.filename) {
          candidates.push({ ref: resolvedInfo.display_info, kind: srcKind || "resolved" });
        }
        for (const cand of getCardImageCandidates(card)) {
          if (!candidates.some((x) => x.ref.filename === cand.ref.filename && (x.ref.type || "temp") === (cand.ref.type || "temp"))) {
            candidates.push(cand);
          }
        }
        let candIdx = 0;
        if (candidates.length > 0) {
          img.src = buildViewUrl(candidates[0].ref);
        }
        img.addEventListener("error", () => {
          candIdx += 1;
          if (candIdx < candidates.length) {
            const nextCand = candidates[candIdx];
            resolvedMap.set(card.id, {
              ...(resolvedMap.get(card.id) || {}),
              source: nextCand.kind,
              display_info: nextCand.ref,
            });
            img.src = buildViewUrl(nextCand.ref);
            return;
          }
          missingSet.add(card.id);
          if (card.selected) {
            card.selected = false;
            commitState({ syncServer: false });
          }
          if (!root._acpHideMissingTimer) {
            root._acpHideMissingTimer = setTimeout(() => {
              root._acpHideMissingTimer = null;
              render();
            }, 60);
          }
        });
        thumbBox.appendChild(img);

        const topBar = document.createElement("div");
        topBar.className = "acp-card-top";

        const checkBadge = document.createElement("div");
        checkBadge.className = "acp-check-badge";
        checkBadge.dataset.acpIndex = String(vIdx + 1);
        checkBadge.textContent = card.selected ? `✓ #${vIdx + 1}` : `☐ #${vIdx + 1}`;
        checkBadge.addEventListener("click", (e) => {
          e.stopPropagation();
          toggleCard(card.id);
        });

        const tools = document.createElement("div");
        tools.className = "acp-card-tools";

        const zoomBtn = document.createElement("button");
        zoomBtn.type = "button";
        zoomBtn.className = "acp-icon-btn";
        zoomBtn.textContent = "🔍";
        zoomBtn.title = "查看大图与提示词";
        zoomBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          openLightbox(visibleCards, vIdx, lbCallbacks);
        });

        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "acp-icon-btn";
        saveBtn.textContent = "💾";
        saveBtn.title =
          srcKind === "upscaled_fallback"
            ? "一采临时缓存已过期（4K 成品已存在 output 目录）"
            : "单独另存这张原图到 output 目录";
        saveBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          saveOriginal(card);
        });

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "acp-icon-btn is-del";
        delBtn.textContent = "✕";
        delBtn.title = "从池中移除这张卡";
        delBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          removeCard(card.id);
        });

        tools.append(zoomBtn, saveBtn, delBtn);
        topBar.append(checkBadge, tools);
        thumbBox.appendChild(topBar);
        cardEl.appendChild(thumbBox);

        const foot = document.createElement("div");
        foot.className = "acp-card-foot";

        const meta = document.createElement("span");
        meta.className = "acp-card-meta";
        const dimText = card.width && card.height ? `${card.width}×${card.height}` : "原图";
        meta.textContent = `${dimText}${card.created_at ? ` · ${card.created_at}` : ""}`;

        const tags = document.createElement("div");
        tags.className = "acp-card-tags";
        if (snap.hasSnapshot) {
          const lt = document.createElement("span");
          lt.className = "acp-tag is-lora";
          lt.textContent = `🎨 ${snap.items.length}L`;
          lt.title = formatCardLoraLines(snap);
          tags.appendChild(lt);
        }
        if (card.saved_original) {
          const t = document.createElement("span");
          t.className = "acp-tag is-saved";
          t.textContent = "已留档";
          tags.appendChild(t);
        }
        if (srcKind === "upscaled_fallback") {
          const t = document.createElement("span");
          t.className = "acp-tag is-fallback";
          t.textContent = "读已存4K";
          t.title = "一采临时原图已过期，当前自动读取已存 4K 成品图（不再保留原一采信息）";
          tags.appendChild(t);
        } else if (card.upscaled) {
          const t = document.createElement("span");
          t.className = "acp-tag is-upscaled";
          t.textContent = "已放大";
          tags.appendChild(t);
        }

        foot.append(meta, tags);
        cardEl.appendChild(foot);
        grid.appendChild(cardEl);
      });

      gridWrap.appendChild(grid);
    }

    poolPane.appendChild(gridWrap);
    split.appendChild(poolPane);
    root.appendChild(split);

    const nextSide = root.querySelector(".acp-side-body");
    const nextGrid = root.querySelector(".acp-grid-wrap");
    if (nextSide && prevSideScroll > 0) nextSide.scrollTop = prevSideScroll;
    if (nextGrid && prevGridScroll > 0) nextGrid.scrollTop = prevGridScroll;
  };

  node._acpAppendCards = (newItems, maxPoolSize) => {
    if (!Array.isArray(newItems) || !newItems.length) return;
    const existingIds = new Set(state.cards.map((c) => c.id));
    const toPrepend = [];
    for (let i = newItems.length - 1; i >= 0; i--) {
      const it = newItems[i];
      if (!it || !it.filename || existingIds.has(it.id)) continue;
      toPrepend.push({ ...it });
      missingSet.delete(it.id);
    }
    if (!toPrepend.length) return;
    state.cards = trimPoolCards([...toPrepend, ...state.cards], maxPoolSize);
    commitState({ syncServer: false });
    render({ resetGridScroll: true });
  };

  node._acpMarkUpscaled = (cardIds, autoUncheck) => {
    if (!Array.isArray(cardIds) || !cardIds.length) return;
    const idSet = new Set(cardIds);
    let changed = false;
    for (const c of state.cards) {
      if (idSet.has(c.id)) {
        c.upscaled = true;
        if (autoUncheck) c.selected = false;
        changed = true;
      }
    }
    if (changed) {
      commitState({ syncServer: false });
      render();
    }
  };

  node._acpSyncCards = (serverCards, sourceTag) => {
    if (sourceTag && sourceTag === desktopSyncTag) return;
    if (!Array.isArray(serverCards)) return;
    const nextStr = JSON.stringify({ cards: serverCards });
    if (nextStr === JSON.stringify(state)) return;
    state = parsePoolState(nextStr);
    commitState({ syncServer: false });
    render();
    setTimeout(checkFilesOnDisk, 120);
  };

  // 轻量双向监听：若外部节点/Wardrobe 面板修改了参数，同步刷新驾驶舱
  const syncTimer = setInterval(() => {
    if (!root.isConnected || document.hidden) return;
    if (Date.now() < writeLockUntil) return;
    const activeEl = document.activeElement;
    if (activeEl && root.contains(activeEl) && /^(INPUT|TEXTAREA|SELECT)$/.test(activeEl.tagName)) {
      return;
    }
    const nextSig = computeExternalSig();
    if (nextSig !== lastExternalSig) {
      const companions = findCompanionNodes(node);
      if (companions.paramsNode) {
        const nodeBatch = Number(wget(companions.paramsNode, "batch_size", 1)) || 1;
        if (nodeBatch !== lastObservedNodeBatch) {
          lastObservedNodeBatch = nodeBatch;
          if (nodeBatch > 1) {
            prefs.sharePrompt = true;
            prefs.drawCount = clampDrawCount(nodeBatch, 2);
            savePrefs(prefs);
          } else if (prefs.sharePrompt) {
            prefs.drawCount = 1;
            savePrefs(prefs);
          }
        }
      }
      lastExternalSig = nextSig;
      render();
    }
  }, 380);

  const origOnRemoved = node.onRemoved;
  node.onRemoved = function () {
    clearInterval(syncTimer);
    origOnRemoved?.apply(this, arguments);
  };

  const origOnResize = node.onResize;
  node.onResize = function (size) {
    if (size) {
      if (size[0] < 620) size[0] = 620;
      if (size[1] < 440) size[1] = 440;
    }
    ensureDomWidthUnpinned();
    origOnResize?.apply(this, arguments);
  };

  const origOnConfigure = node.onConfigure;
  node.onConfigure = function (info) {
    origOnConfigure?.apply(this, arguments);
    const namedVal = info?.widgets_values_named?.cards_json;
    const rawVal =
      (typeof namedVal === "string" && namedVal.trim() ? namedVal : null) ||
      (typeof cardsWidget.value === "string" && cardsWidget.value.trim() ? cardsWidget.value : null) ||
      (Array.isArray(info?.widgets_values) && typeof info.widgets_values[2] === "string"
        ? info.widgets_values[2]
        : null);
    if (rawVal && cardsWidget.value !== rawVal) {
      cardsWidget.value = rawVal;
    }
    state = parsePoolState(cardsWidget.value);
    lastExternalSig = computeExternalSig();
    render();
    setTimeout(() => {
      const c = findCompanionNodes(node);
      if (c.paramsNode) {
        syncNodeBatchWithPrefs(c.paramsNode);
        lastExternalSig = computeExternalSig();
        render();
      }
    }, 60);
    setTimeout(checkFilesOnDisk, 200);
  };

  if ((node.size?.[0] || 0) < DEFAULT_WIDTH || (node.size?.[1] || 0) < DEFAULT_HEIGHT) {
    node.setSize([
      Math.max(node.size?.[0] || 0, DEFAULT_WIDTH),
      Math.max(node.size?.[1] || 0, DEFAULT_HEIGHT),
    ]);
  }
  {
    const c = findCompanionNodes(node);
    if (c.paramsNode) syncNodeBatchWithPrefs(c.paramsNode);
  }
  lastExternalSig = computeExternalSig();
  render();

  // 启动时与服务端共享卡池同步（手机端与桌面端共用同一卡池）
  {
    const poolIdVal = Number(node.widgets?.find((w) => w.name === "pool_id")?.value ?? 1) || 1;
    api
      .fetchApi(`/anima-card-pool/pool_state?pool_id=${poolIdVal}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data?.success || !Array.isArray(data.cards)) return;
        if (data.cards.length > 0) {
          node._acpSyncCards(data.cards, "");
        } else if (state.cards.length > 0) {
          pushStateToServer();
        }
      })
      .catch(() => {});
  }

  // 异步同步本地文件配方（若服务端尚未重启返回 404，自动忽略并纯走 localStorage）
  api
    .fetchApi("/anima-card-pool/lora_recipes", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (!data?.success || !Array.isArray(data.recipes)) return;
      const serverRecipes = sanitizeRecipes(data.recipes);
      let isDirty = false;
      try {
        isDirty = localStorage.getItem(LORA_RECIPES_DIRTY_KEY) === "1";
      } catch (_) {}

      if (isDirty) {
        const mergedMap = new Map();
        for (const r of serverRecipes) mergedMap.set(r.id, r);
        for (const r of loraRecipes) mergedMap.set(r.id, r);
        const merged = saveLocalRecipes(Array.from(mergedMap.values()));
        loraRecipes = merged;
        api
          .fetchApi("/anima-card-pool/lora_recipes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ recipes: merged }),
          })
          .then((res) => {
            if (res.ok) {
              try {
                localStorage.removeItem(LORA_RECIPES_DIRTY_KEY);
              } catch (_) {}
            }
          })
          .catch(() => {});
        render();
      } else if (serverRecipes.length > 0) {
        const curRaw = JSON.stringify(loraRecipes);
        const srvRaw = JSON.stringify(serverRecipes);
        if (curRaw !== srvRaw) {
          loraRecipes = saveLocalRecipes(serverRecipes);
          if (!selectedRecipeId || !loraRecipes.some((r) => r.id === selectedRecipeId)) {
            selectedRecipeId = loraRecipes[0]?.id || "";
          }
          render();
        }
      } else if (loraRecipes.length > 0) {
        api
          .fetchApi("/anima-card-pool/lora_recipes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ recipes: loraRecipes }),
          })
          .catch(() => {});
      }
    })
    .catch(() => {});
}

let globalListenersRegistered = false;
function ensureGlobalListeners() {
  if (globalListenersRegistered) return;
  globalListenersRegistered = true;

  api.addEventListener("anima-card-pool-append", ({ detail }) => {
    if (!detail) return;
    const targetPoolId = Number(detail.pool_id ?? 1);
    const maxPoolSize = Number(detail.max_pool_size ?? 16);
    const items = detail.items || [];
    for (const n of getAllGraphNodes(app.graph)) {
      if (n?.comfyClass !== PICKER_TYPE && n?.type !== PICKER_TYPE) continue;
      const wPool = n.widgets?.find((w) => w.name === "pool_id");
      const nPoolId = Number(wPool?.value ?? 1);
      if (nPoolId === targetPoolId && typeof n._acpAppendCards === "function") {
        n._acpAppendCards(items, maxPoolSize);
      }
    }
  });

  api.addEventListener("anima-card-pool-mark-upscaled", ({ detail }) => {
    if (!detail) return;
    const targetPoolId = Number(detail.pool_id ?? 1);
    const cardIds = detail.card_ids || [];
    const autoUncheck = Boolean(detail.auto_uncheck);
    for (const n of getAllGraphNodes(app.graph)) {
      if (n?.comfyClass !== PICKER_TYPE && n?.type !== PICKER_TYPE) continue;
      const wPool = n.widgets?.find((w) => w.name === "pool_id");
      const nPoolId = Number(wPool?.value ?? 1);
      if (nPoolId === targetPoolId && typeof n._acpMarkUpscaled === "function") {
        n._acpMarkUpscaled(cardIds, autoUncheck);
      }
    }
  });

  api.addEventListener("anima-card-pool-sync", ({ detail }) => {
    if (!detail) return;
    const targetPoolId = Number(detail.pool_id ?? 1);
    const cards = detail.cards || [];
    const source = detail.source || "";
    for (const n of getAllGraphNodes(app.graph)) {
      if (n?.comfyClass !== PICKER_TYPE && n?.type !== PICKER_TYPE) continue;
      const wPool = n.widgets?.find((w) => w.name === "pool_id");
      const nPoolId = Number(wPool?.value ?? 1);
      if (nPoolId === targetPoolId && typeof n._acpSyncCards === "function") {
        n._acpSyncCards(cards, source);
      }
    }
  });
}

app.registerExtension({
  name: "Anima.CardPool",
  setup() {
    ensureGlobalListeners();
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== PICKER_TYPE) return;
    const origOnNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      origOnNodeCreated?.apply(this, arguments);
      attachPickerUI(this);
    };
  },
  loadedGraphNode(node) {
    if (node?.comfyClass === PICKER_TYPE || node?.type === PICKER_TYPE) {
      attachPickerUI(node);
    }
  },
});
