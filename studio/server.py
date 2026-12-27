"""Local web workbench for OpenAI-compatible image APIs (GPT Image 2.6 first).

    python server.py                     # http://127.0.0.1:8756
    python server.py --port 9000 --open  # custom port, open the browser

Turns clicks in the browser into Images API calls, stores the results under
../outputs, and keeps API keys in a local config.json only — they are never
sent to the page and never embedded in the HTML.

Every API key is a "profile" (label + base_url + api_key + models). A request
is routed to the profile that lists its model, so one machine can keep the
2.6-adapted key (gpt-image-2.6) and the real-model key (gpt-image-2.6-flare /
gpt-image-2.6-sunburst) side by side. Old single-key / two-provider configs
migrate automatically on load.
"""

import argparse
import base64
import json
import mimetypes
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(PROJ, "core"))

import image_api as api  # noqa: E402

CONFIG_PATH = os.path.join(PROJ, "config.json")
OUT_DIR = os.path.join(PROJ, "outputs")

PROVIDERS = ("gpt", "nano")
PROVIDER_LABEL = {"gpt": "GPT Image", "nano": "Nano Banana"}

DEFAULT_GPT = {"base_url": api.DEFAULT_BASE, "api_key": "", "model": api.DEFAULT_MODEL}
DEFAULT_NANO = {"base_url": api.DEFAULT_NANO_BASE, "api_key": "", "model": api.DEFAULT_NANO_MODEL}

# Fresh install ships with three profiles:
#   std  - the adapted single-model entry (gpt-image-2.6), one key
#   real - the two real 2.6 variants (flare / sunburst), another key
#   nano - Gemini image models over the chat route
DEFAULT_PROFILES = (
    {"id": "std", "label": "2.6 标准", "api": "gpt",
     "base_url": api.DEFAULT_BASE, "api_key": "", "models": ["gpt-image-2.6"]},
    {"id": "real", "label": "2.6 真实版", "api": "gpt",
     "base_url": api.DEFAULT_BASE, "api_key": "",
     "models": ["gpt-image-2.6-flare", "gpt-image-2.6-sunburst"]},
    {"id": "nano", "label": "Nano Banana", "api": "nano",
     "base_url": api.DEFAULT_NANO_BASE, "api_key": "", "models": []},
)

# 每次调用的参考价（元）。仅用于界面显示；换网关/换分组后价格会变，
# 可以直接在界面「价格…」里改，或在 config.json 的 "prices" 里覆盖。
PRICES_CNY = {
    "gpt-image-2.6": 0.05,
    "gpt-image-2.6-flare": 0.03,
    "gpt-image-2.6-sunburst": 0.03,
    "gemini-3.1-flash-image": 0.18,
    "gemini-3.1-flash-image-preview": 0.181,
    "gemini-3-pro-image-preview": 0.288,
    "gemini-nano-banana-2.1": 0.18,
    "gemini-2.5-flash-image": 0.048,
    "gemini-2.5-flash-image-preview": 0.06,
}
LOCK = threading.Lock()

# ---------- 并发闸门 ----------
# 上限只有两档：默认 3 路；页面里勾上「允许 5 路并发」才放开到 5 路。
PARALLEL_CHOICES = (3, 5)
PARALLEL_DEFAULT = 3
MAX_WORKERS = max(PARALLEL_CHOICES)

# ---------- 任务队列 ----------
JOBS = {}
JOB_ORDER = []
JOBS_LOCK = threading.Lock()
TASK_Q = queue.Queue()
MAX_JOBS = 40
RECENT = {}  # 防抖：(api, profile, mode, model, prompt, count, size, quality, 参考图数) -> (ts, job_id)

# ---------- 模型列表缓存 ----------
MODELS_CACHE = {}  # (base_url, api_key) -> (ts, ids)
MODELS_TTL = 180
CONFIG_LOCK = threading.Lock()  # config.json 的读-改-写要串行，多把 Key 会并发拉模型


# ---------------------------------------------------------------- profiles
def norm_provider(value, fallback="gpt"):
    return value if value in PROVIDERS else fallback


def _clean_models(value):
    if isinstance(value, str):
        items = re.split(r"[\s,，;；]+", value)
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        items = []
    out = []
    for it in items:
        s = str(it).strip()[:120] if it is not None else ""
        if s and s not in out:
            out.append(s)
    return out[:200]


def _norm_profile(raw, api_hint=None, existing_ids=()):
    raw = raw if isinstance(raw, dict) else {}
    api_name = raw.get("api") if raw.get("api") in PROVIDERS else (
        api_hint if api_hint in PROVIDERS else "gpt")
    base_default = DEFAULT_GPT if api_name == "gpt" else DEFAULT_NANO
    pid = re.sub(r"[^a-z0-9_-]", "", str(raw.get("id") or "").strip().lower())
    if not pid or pid in existing_ids:
        n = 1
        while ("p%d" % n) in existing_ids:
            n += 1
        pid = "p%d" % n
    label = str(raw.get("label") or "").strip()[:40] or PROVIDER_LABEL[api_name]
    base_url = str(raw.get("base_url") or "").strip().rstrip("/") or base_default["base_url"]
    api_key = raw.get("api_key").strip() if isinstance(raw.get("api_key"), str) else ""
    return {"id": pid, "label": label, "api": api_name, "base_url": base_url,
            "api_key": api_key, "models": _clean_models(raw.get("models"))}


def profiles_of(cfg, api_name):
    return [p for p in cfg["profiles"] if p["api"] == api_name]


def get_profile(cfg, pid):
    for p in cfg["profiles"]:
        if p["id"] == pid:
            return p
    return None


def active_profile(cfg, api_name):
    pid = (cfg.get("active_profile") or {}).get(api_name)
    p = get_profile(cfg, pid) if pid else None
    if p is not None and p["api"] == api_name:
        return p
    plist = profiles_of(cfg, api_name)
    return plist[0] if plist else None


def _default_model_for(cfg, api_name):
    p = active_profile(cfg, api_name)
    if p is not None and p["models"]:
        return p["models"][0]
    return DEFAULT_GPT["model"] if api_name == "gpt" else DEFAULT_NANO["model"]


def _ensure_api_profiles(profiles):
    seen = {p["id"] for p in profiles}
    for api_name in PROVIDERS:
        if not any(p["api"] == api_name for p in profiles):
            p = _norm_profile({"id": api_name, "label": PROVIDER_LABEL[api_name],
                               "api": api_name, "models": []}, existing_ids=seen)
            seen.add(p["id"])
            profiles.append(p)
    return profiles


def _default_config():
    seen = set()
    profiles = []
    for item in DEFAULT_PROFILES:
        p = _norm_profile(item, existing_ids=seen)
        seen.add(p["id"])
        profiles.append(p)
    return {
        "version": 3,
        "provider": "gpt",
        "max_parallel": PARALLEL_DEFAULT,
        "active_profile": {"gpt": "std", "nano": "nano"},
        "model": {"gpt": DEFAULT_GPT["model"], "nano": DEFAULT_NANO["model"]},
        "profiles": profiles,
        "prices": {"gpt": {}, "nano": {}},
    }


def load_config():
    """Read config.json; migrate v1 (flat) and v2 (gpt/nano sections) on the fly."""
    cfg = _default_config()
    raw = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                raw = json.load(f) or {}
        except Exception:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    if not raw:
        # 全新安装（没有 config.json 或文件为空）：保留 _default_config() 的
        # 三个预置配置档（2.6 标准 / 2.6 真实版 / Nano Banana），不要掉进下面的
        # v1/v2 迁移分支。
        return cfg

    if isinstance(raw.get("profiles"), list) and raw["profiles"]:
        seen = set()
        profiles = []
        for item in raw["profiles"]:
            if not isinstance(item, dict):
                continue
            p = _norm_profile(item, existing_ids=seen)
            seen.add(p["id"])
            profiles.append(p)
        cfg["profiles"] = _ensure_api_profiles(profiles)
        cfg["provider"] = norm_provider(raw.get("provider"), "gpt")
        raw_models = raw.get("model") if isinstance(raw.get("model"), dict) else {}
        raw_active = raw.get("active_profile") if isinstance(raw.get("active_profile"), dict) else {}
        for api_name in PROVIDERS:
            plist = profiles_of(cfg, api_name)
            ids = [p["id"] for p in plist]
            pid = raw_active.get(api_name)
            cfg["active_profile"][api_name] = pid if pid in ids else ids[0]
            m = raw_models.get(api_name)
            cfg["model"][api_name] = m.strip() if isinstance(m, str) and m.strip() else _default_model_for(cfg, api_name)
        cfg["max_parallel"] = norm_parallel(raw.get("max_parallel"), PARALLEL_DEFAULT)
        cfg["prices"] = normalize_prices(raw.get("prices"))
        return cfg

    # ---- v2: {provider, gpt: {...}, nano: {...}}  /  v1: flat {base_url, api_key, model} ----
    gpt_sec = raw.get("gpt") if isinstance(raw.get("gpt"), dict) else {}
    nano_sec = raw.get("nano") if isinstance(raw.get("nano"), dict) else {}
    if not gpt_sec and any(k in raw for k in ("base_url", "api_key", "model")):
        gpt_sec = {"base_url": raw.get("base_url"), "api_key": raw.get("api_key"), "model": raw.get("model")}
    seen = set()
    profiles = []
    for pid, label, api_name, sec in (
        ("gpt", "GPT Image", "gpt", gpt_sec),
        ("nano", "Nano Banana", "nano", nano_sec),
    ):
        p = _norm_profile({"id": pid, "label": label, "api": api_name,
                           "base_url": sec.get("base_url"), "api_key": sec.get("api_key"),
                           "models": []}, existing_ids=seen)
        seen.add(p["id"])
        profiles.append(p)
    cfg["profiles"] = profiles
    cfg["provider"] = norm_provider(raw.get("provider"), "gpt")
    cfg["active_profile"] = {"gpt": "gpt", "nano": "nano"}
    gm = gpt_sec.get("model").strip() if isinstance(gpt_sec.get("model"), str) and gpt_sec.get("model").strip() else ""
    nm = nano_sec.get("model").strip() if isinstance(nano_sec.get("model"), str) and nano_sec.get("model").strip() else ""
    # 旧配置不限制模型（models 为空），模型名沿用原来的值，行为完全不变
    cfg["model"] = {"gpt": gm or DEFAULT_GPT["model"], "nano": nm or DEFAULT_NANO["model"]}
    cfg["max_parallel"] = norm_parallel(raw.get("max_parallel"), PARALLEL_DEFAULT)
    cfg["prices"] = normalize_prices(raw.get("prices"))
    return cfg


def resolve_route(cfg, api_name, model=None, profile_id=None):
    """Pick the profile (key) a request should use. Returns (profile, model).

    Explicit profile_id wins (the page sends the profile that owns the picked
    model). Otherwise the first profile listing the model is used; a profile
    with an empty model list is unrestricted. Raises ValueError with a
    user-facing message when nothing can serve the model.
    """
    plist = profiles_of(cfg, api_name)
    if not plist:
        raise ValueError("没有可用的接口配置，请到「设置」里添加")
    m = model.strip() if isinstance(model, str) else ""
    if profile_id:
        prof = get_profile(cfg, str(profile_id))
        if prof is None or prof["api"] != api_name:
            raise ValueError("配置档不存在：%s" % profile_id)
        if not m:
            m = (cfg["model"].get(api_name) or "").strip() or (prof["models"][0] if prof["models"] else "")
        if not m:
            raise ValueError("还没有选择模型")
        if prof["models"] and m not in prof["models"]:
            raise ValueError("配置档「%s」的可用模型里没有 %s（它有：%s）"
                             % (prof["label"], m, " / ".join(prof["models"])))
        return prof, m
    if not m:
        prof = active_profile(cfg, api_name)
        m = (cfg["model"].get(api_name) or "").strip() or (prof["models"][0] if prof["models"] else "")
        if not m:
            m = DEFAULT_GPT["model"] if api_name == "gpt" else DEFAULT_NANO["model"]
        return prof, m
    for prof in plist:
        if m in prof["models"]:
            return prof, m
    act = active_profile(cfg, api_name)
    if act is not None and not act["models"]:
        return act, m
    for prof in plist:
        if not prof["models"] and prof["api_key"]:
            return prof, m
    summary = "；".join("「%s」%s" % (p["label"], " / ".join(p["models"]) or "未限制") for p in plist)
    raise ValueError("没有哪把 Key 声明了模型 %s。当前配置档：%s。请在「设置」里为目标 Key 拉取模型列表，"
                     "或把 %s 加进对应配置档的可用模型。" % (m, summary, m))


def explain_error(exc, profile=None, model=None):
    """Turn gateway errors into something a user can act on."""
    if isinstance(exc, api.APIError):
        if exc.status == 403:
            who = "配置档「%s」" % profile["label"] if isinstance(profile, dict) else "当前 Key"
            return ("%s 无权访问模型 %s（HTTP 403）。这把 Key 的分组没开这个模型：换一个配置档，"
                    "或在「设置」里重新拉取该 Key 的模型列表。" % (who, model or "?"))
        return str(exc)
    return "%s: %s" % (type(exc).__name__, exc)


# ---------------------------------------------------------------- prices
def normalize_prices(raw):
    """价格按 provider 分组存：{"gpt": {...}, "nano": {...}}；同时兼容旧的平铺写法。"""
    prices = {p: {} for p in PROVIDERS}
    if not isinstance(raw, dict):
        return prices
    for key, val in raw.items():
        if key in PROVIDERS and isinstance(val, dict):
            for mid, pv in val.items():
                if isinstance(pv, (int, float)) and pv > 0:
                    prices[key][str(mid)] = float(pv)
        elif isinstance(val, (int, float)) and val > 0:
            m = str(key).lower()
            prov = "nano" if any(t in m for t in ("gemini", "banana", "imagen")) else "gpt"
            prices[prov][str(key)] = float(val)
    return prices


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def mask(key):
    if not key:
        return ""
    if len(key) <= 10:
        return key[:3] + "***"
    return key[:6] + "*" * 8 + key[-4:]


def custom_prices(cfg):
    out = {}
    for p in PROVIDERS:
        out.update((cfg.get("prices") or {}).get(p) or {})
    return out


def price_map(cfg):
    prices = dict(PRICES_CNY)
    prices.update(custom_prices(cfg))
    return prices


def prune_prices_locked(cfg, api_name):
    """Drop custom prices for models no profile of this API can reach.

    Never prunes while any profile of the API has an empty model list (empty
    means unrestricted, so the reachable set is unknown). Caller holds
    CONFIG_LOCK. Returns (dropped, changed).
    """
    plist = profiles_of(cfg, api_name)
    if not plist or any(not p["models"] for p in plist):
        return [], False
    known = []
    for p in plist:
        for m in p["models"]:
            if m not in known:
                known.append(m)
    if not known:
        return [], False
    custom = (cfg.get("prices") or {}).get(api_name) or {}
    dropped = sorted(set(custom) - set(known))
    if dropped:
        cfg["prices"][api_name] = {m: v for m, v in custom.items() if m in known}
        return dropped, True
    return [], False


def gateway_models(base_url, api_key, timeout=30):
    """GET {base}/models with a short cache — the page asks per profile."""
    key = (base_url, api_key)
    now = time.time()
    with LOCK:
        hit = MODELS_CACHE.get(key)
        if hit and now - hit[0] < MODELS_TTL:
            return hit[1]
    ids = api.list_models(base_url, api_key, timeout=timeout)
    with LOCK:
        MODELS_CACHE[key] = (now, ids)
    return ids


def looks_image(model_id):
    m = (model_id or "").lower()
    return any(t in m for t in ("image", "banana", "imagen", "dall-e", "flux", "seedream", "grok-2-image"))


# ---------------------------------------------------------------- concurrency
class Gate:
    """可随时改上限的并发闸门（信号量）。

    worker 线程在开跑前 acquire()，跑完 release()。页面里切换勾选框时
    调用 set_limit()，正在跑的任务不会被中断，只是新任务能不能进来变了。
    """

    def __init__(self, limit):
        self._cond = threading.Condition()
        self._limit = max(1, int(limit))
        self._used = 0
        self._waiting = 0

    def acquire(self):
        with self._cond:
            self._waiting += 1
            try:
                while self._used >= self._limit:
                    self._cond.wait()
            finally:
                self._waiting -= 1
            self._used += 1

    def release(self):
        with self._cond:
            if self._used > 0:
                self._used -= 1
            self._cond.notify()

    def set_limit(self, limit):
        with self._cond:
            self._limit = max(1, int(limit))
            self._cond.notify_all()
            return self._limit

    def snapshot(self):
        with self._cond:
            return {"limit": self._limit, "running": self._used, "waiting": self._waiting}


GATE = Gate(PARALLEL_DEFAULT)


def norm_parallel(value, fallback=PARALLEL_DEFAULT):
    """只接受 3 / 5 两档，其他值夹到最近的合法档。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return fallback
    return min(PARALLEL_CHOICES, key=lambda c: (abs(c - n), c))


# ---------------------------------------------------------------- jobs
def _job_public(job):
    return {
        "id": job["id"], "status": job["status"], "mode": job["mode"],
        "provider": job["provider"], "model": job["model"], "price": job["price"],
        "profile": job.get("profile"), "profile_label": job.get("profile_label"),
        "prompt": job["prompt"], "total": job["total"], "done": job["done"],
        "failed": job["failed"], "size": job["size"], "quality": job["quality"],
        "items": list(job["items"]), "errors": list(job["errors"])[:3],
        "created": job["created"], "finished": job["finished"],
    }


def list_jobs():
    with JOBS_LOCK:
        return [_job_public(JOBS[i]) for i in reversed(JOB_ORDER) if i in JOBS]


def worker_loop():
    while True:
        task = TASK_Q.get()
        if task is None:
            return
        jid, payload = task
        with JOBS_LOCK:
            job = JOBS.get(jid)
            if job is None:
                TASK_Q.task_done()
                continue
        # 等一个并发名额；名额由页面上的勾选框决定（3 或 5）
        GATE.acquire()
        try:
            with JOBS_LOCK:
                job = JOBS.get(jid)
                if job is None:
                    continue
                job["status"] = "running"
            opts = dict(payload.get("opts") or {})
            try:
                if payload["provider"] == "nano":
                    res = api.nano_chat(payload["prompt"], payload["files"], payload["api_key"], **opts)
                elif payload["mode"] == "edit":
                    res = api.edit(payload["prompt"], payload["files"], payload["api_key"], **opts)
                else:
                    res = api.generate(payload["prompt"], payload["api_key"], **opts)
                meta = {
                    "type": payload["mode"], "provider": payload["provider"],
                    "profile": payload["profile"]["label"],
                    "model": opts.get("model"), "prompt": payload["prompt"],
                    "size": opts.get("size") or opts.get("aspect"),
                    "quality": opts.get("quality"), "usage": res["usage"],
                    "elapsed": res["elapsed"], "job": jid, "price": job["price"],
                    "refs": [f[0] for f in payload["files"]],
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                if res.get("note"):
                    meta["note"] = res["note"]
                path = api.save(OUT_DIR, res["image"], res["ext"], payload["mode"], meta)
                item = {"file": os.path.basename(path), "url": "/outputs/" + os.path.basename(path),
                        "elapsed": res["elapsed"], "usage": res["usage"]}
                with JOBS_LOCK:
                    job["items"].append(item)
                    job["done"] += 1
            except Exception as e:  # noqa: BLE001
                msg = explain_error(e, payload.get("profile"), opts.get("model"))
                with JOBS_LOCK:
                    job["errors"].append(msg)
                    job["failed"] += 1
            finally:
                with JOBS_LOCK:
                    job = JOBS.get(jid)
                    if job and job["done"] + job["failed"] >= job["total"]:
                        job["status"] = "failed" if (job["failed"] and not job["done"]) else "done"
                        job["finished"] = time.time()
        finally:
            GATE.release()
            TASK_Q.task_done()


# ---------------------------------------------------------------- config view
def public_config(cfg):
    profiles = [{
        "id": p["id"], "label": p["label"], "api": p["api"],
        "base_url": p["base_url"], "has_key": bool(p["api_key"]),
        "key_masked": mask(p["api_key"]), "models": list(p["models"]),
    } for p in cfg["profiles"]]
    return {
        "ok": True,
        "version": cfg.get("version", 3),
        "provider": cfg["provider"],
        "profiles": profiles,
        "model": dict(cfg["model"]),
        "active_profile": dict(cfg["active_profile"]),
        "max_parallel": cfg["max_parallel"],
        "parallel_choices": list(PARALLEL_CHOICES),
        "parallel": GATE.snapshot(),
        "prices": price_map(cfg),
        "prices_custom": custom_prices(cfg),
        "prices_builtin": dict(PRICES_CNY),
    }


def read_body(handler):
    n = int(handler.headers.get("Content-Length") or 0)
    if not n:
        return {}
    return json.loads(handler.rfile.read(n).decode("utf-8"))


def data_url_to_bytes(s):
    if "," in s and s.strip().startswith("data:"):
        head, b64 = s.split(",", 1)
        mime = head[5:].split(";")[0] or "image/png"
        return b64, mime
    return s, "image/png"


def open_in_file_manager(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", path])  # noqa: S603,S607


class Server(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 允许两个进程抢同一端口，必须关掉，
    # 否则第二次启动会"成功"但请求被另一个实例吃掉。
    allow_reuse_address = False
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "GPTImageStudio/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    # ---------- helpers ----------
    def send_json(self, obj, code=200):
        blob = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(blob)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(blob)

    def send_file(self, path, download=False):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        if download:
            self.send_header(
                "Content-Disposition", 'attachment; filename="%s"' % os.path.basename(path)
            )
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    # ---------- routes ----------
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self.send_file(os.path.join(ROOT, "index.html"))
        elif path.startswith("/outputs/"):
            name = os.path.basename(path)
            self.send_file(os.path.join(OUT_DIR, name), download="dl=1" in self.path)
        elif path == "/api/config":
            self.send_json(public_config(load_config()))
        elif path == "/api/history":
            self.send_json({"items": list_outputs()})
        elif path == "/api/jobs":
            self.send_json({"jobs": list_jobs(), "pending": TASK_Q.qsize(), "parallel": GATE.snapshot()})
        else:
            self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            if path == "/api/config":
                return self.handle_config()

            if path == "/api/models":
                return self.handle_models()

            if path == "/api/prices":
                body = read_body(self)
                prov = norm_provider(body.get("provider") or load_config()["provider"])
                clean = {}
                for mid, val in (body.get("prices") or {}).items():
                    if val in (None, ""):
                        continue
                    try:
                        f = float(val)
                    except (TypeError, ValueError):
                        continue
                    if f > 0:
                        clean[str(mid)] = round(f, 4)
                with CONFIG_LOCK:
                    cfg = load_config()
                    cfg["prices"][prov] = clean
                    save_config(cfg)
                return self.send_json({
                    "ok": True, "provider": prov,
                    "prices": price_map(cfg),
                    "prices_custom": custom_prices(cfg),
                })

            if path == "/api/jobs":
                return self.handle_create_job(read_body(self))

            if path == "/api/generate":
                return self.handle_sync(read_body(self), "generate")

            if path == "/api/edit":
                return self.handle_sync(read_body(self), "edit")

            if path == "/api/open-folder":
                os.makedirs(OUT_DIR, exist_ok=True)
                open_in_file_manager(OUT_DIR)
                return self.send_json({"ok": True})

            if path == "/api/delete":
                body = read_body(self)
                name = os.path.basename(body.get("name") or "")
                for p in (os.path.join(OUT_DIR, name), os.path.join(OUT_DIR, name + ".json")):
                    if name and os.path.isfile(p):
                        os.remove(p)
                return self.send_json({"ok": True})

            self.send_error(404)
        except api.APIError as e:
            self.send_json({"ok": False, "error": str(e), "status": e.status, "detail": e.body}, 200)
        except Exception as e:  # noqa: BLE001
            self.send_json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 200)

    # ---------- config / profiles ----------
    def handle_config(self):
        body = read_body(self)
        with CONFIG_LOCK:
            cfg = load_config()
            err = None
            if body.get("activate") and body.get("provider"):
                cfg["provider"] = norm_provider(body.get("provider"), cfg["provider"])
            if "max_parallel" in body:
                cfg["max_parallel"] = norm_parallel(body.get("max_parallel"))
                GATE.set_limit(cfg["max_parallel"])

            add = body.get("profile_add")
            if isinstance(add, dict):
                api_name = norm_provider(add.get("api") or cfg["provider"], cfg["provider"])
                seen = {p["id"] for p in cfg["profiles"]}
                prof = _norm_profile({
                    "id": add.get("id"), "label": add.get("label"), "api": api_name,
                    "base_url": add.get("base_url"), "api_key": add.get("api_key"),
                    "models": add.get("models"),
                }, api_hint=api_name, existing_ids=seen)
                cfg["profiles"].append(prof)
                if not any(p["api"] == api_name and p["id"] != prof["id"] for p in cfg["profiles"]):
                    cfg["active_profile"][api_name] = prof["id"]

            pid = body.get("profile")
            if pid:
                prof = get_profile(cfg, str(pid))
                if prof is None:
                    err = "配置档不存在：%s" % pid
                elif body.get("delete"):
                    same = [p for p in cfg["profiles"] if p["api"] == prof["api"]]
                    if len(same) <= 1:
                        err = "每种接口至少保留一个配置档"
                    else:
                        cfg["profiles"] = [p for p in cfg["profiles"] if p["id"] != prof["id"]]
                        if cfg["active_profile"].get(prof["api"]) == prof["id"]:
                            cfg["active_profile"][prof["api"]] = profiles_of(cfg, prof["api"])[0]["id"]
                else:
                    if isinstance(body.get("label"), str) and body["label"].strip():
                        prof["label"] = body["label"].strip()[:40]
                    if isinstance(body.get("base_url"), str) and body["base_url"].strip():
                        prof["base_url"] = body["base_url"].strip().rstrip("/")
                    if isinstance(body.get("api_key"), str) and body["api_key"].strip():
                        prof["api_key"] = body["api_key"].strip()
                        with LOCK:
                            MODELS_CACHE.clear()
                    if body.get("clear_key"):
                        prof["api_key"] = ""
                        with LOCK:
                            MODELS_CACHE.clear()
                    if "models" in body:
                        prof["models"] = _clean_models(body.get("models"))
                    if body.get("make_active"):
                        cfg["active_profile"][prof["api"]] = prof["id"]

            # 选模型：{provider, model[, profile]} —— 模型属于哪个配置档就用哪把 Key
            if isinstance(body.get("model"), str) and body["model"].strip():
                api_name = norm_provider(body.get("provider") or cfg["provider"], cfg["provider"])
                m = body["model"].strip()
                cp = get_profile(cfg, str(body.get("profile") or "")) if body.get("profile") else None
                if cp is not None and cp["api"] == api_name and (not cp["models"] or m in cp["models"]):
                    owner = cp
                else:
                    owner = next((p for p in profiles_of(cfg, api_name) if m in p["models"]), None)
                cfg["model"][api_name] = m
                if owner is not None:
                    cfg["active_profile"][api_name] = owner["id"]
                if body.get("activate"):
                    cfg["provider"] = api_name

            if err:
                return self.send_json({"ok": False, "error": err}, 200)
            save_config(cfg)
        return self.send_json(public_config(cfg))

    def handle_models(self):
        body = read_body(self)
        with CONFIG_LOCK:
            cfg = load_config()
            prof = get_profile(cfg, str(body.get("profile") or "")) if body.get("profile") else None
            if prof is None:
                api_name = norm_provider(body.get("provider") or cfg["provider"], cfg["provider"])
                prof = active_profile(cfg, api_name)
                if prof is None:
                    return self.send_json({"ok": False, "error": "没有可用的配置档"}, 200)
            pid, api_name = prof["id"], prof["api"]
            base = (body.get("base_url") or prof["base_url"]).strip().rstrip("/") or prof["base_url"]
            key = (body.get("api_key") or prof["api_key"]).strip()
            # 只有表单里的地址/Key 与已保存的一致时才把发现结果写回配置档；
            # 用户在设置里试填新 Key 时，等点「保存」再落盘。
            persist = (base == prof["base_url"]) and (not body.get("api_key") or key == prof["api_key"])
        if not key:
            return self.send_json({"ok": False, "error": "请先填写 API Key", "profile": pid}, 200)
        ids = _clean_models(gateway_models(base, key, timeout=int(body.get("timeout") or 30)))
        ids.sort(key=lambda m: (0 if looks_image(m) else 1, m))
        with CONFIG_LOCK:
            cfg2 = load_config()
            p2 = get_profile(cfg2, pid)
            changed = False
            if p2 is not None and persist and p2["models"] != ids:
                p2["models"] = ids
                changed = True
            dropped, pruned = prune_prices_locked(cfg2, api_name)
            if changed or pruned:
                save_config(cfg2)
            prices = price_map(cfg2)
            custom = custom_prices(cfg2)
        return self.send_json({
            "ok": True, "profile": pid, "saved": bool(persist),
            "models": [{"id": m, "image": looks_image(m)} for m in ids],
            "dropped_prices": dropped, "prices": prices, "prices_custom": custom,
        })

    # ---------- business ----------
    def handle_create_job(self, body):
        cfg = load_config()
        api_name = norm_provider(body.get("provider") or cfg["provider"], cfg["provider"])
        try:
            prof, model = resolve_route(cfg, api_name, body.get("model"), body.get("profile"))
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 200)
        if not prof["api_key"]:
            return self.send_json({"ok": False, "error": "%s 配置档「%s」还没有填 API Key —— 点右上角「设置」补上。"
                                   % (PROVIDER_LABEL[api_name], prof["label"])}, 200)
        prompt = (body.get("prompt") or "").strip()
        if not prompt:
            return self.send_json({"ok": False, "error": "prompt 不能为空"}, 200)
        mode = "edit" if body.get("mode") == "edit" else "generate"
        limit = cfg["max_parallel"]
        try:
            count = max(1, min(limit, int(body.get("count") or 1)))
        except (TypeError, ValueError):
            count = 1
        files = []
        try:
            for i, item in enumerate(body.get("images") or []):
                b64, _ = data_url_to_bytes(item.get("data") or "")
                files.append((item.get("name") or ("ref%d.png" % i), base64.b64decode(b64)))
        except Exception:
            return self.send_json({"ok": False, "error": "参考图解码失败，换一张图再试"}, 200)
        if api_name == "nano":
            mode = "edit" if files else "generate"
        elif mode == "edit" and not files:
            return self.send_json({"ok": False, "error": "请先添加参考图"}, 200)

        opts = dict(base_url=prof["base_url"], model=model, timeout=int(body.get("timeout") or 300))
        if api_name == "nano":
            opts["aspect"] = body.get("aspect") or None
        else:
            try:
                opts.update(api.resolve_options(
                    model, size=body.get("size"), quality=body.get("quality"),
                    background=body.get("background"), response_format=body.get("response_format"),
                    input_fidelity=(body.get("input_fidelity") if mode == "edit" else None),
                ))
            except ValueError as e:
                return self.send_json({"ok": False, "error": str(e)}, 200)

        prices = price_map(cfg)
        price = prices.get(model)
        profile_ref = {"id": prof["id"], "label": prof["label"]}

        # 手抖点两次同一个按钮时，直接把刚才那批任务还回去，避免重复扣费。
        now = time.time()
        sig = (api_name, prof["id"], mode, model, prompt, count,
               opts.get("size") or opts.get("aspect"), opts.get("quality"), len(files))
        with JOBS_LOCK:
            for k in [k for k, v in RECENT.items() if now - v[0] > 10]:
                RECENT.pop(k, None)
            last = RECENT.get(sig)
            if last and now - last[0] < 1.5:
                prev = JOBS.get(last[1])
                if prev is not None:
                    return self.send_json({"ok": True, "job": _job_public(prev),
                                           "queued": TASK_Q.qsize(), "deduped": True,
                                           "count": prev["total"], "limit": limit})

        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "mode": mode, "provider": api_name, "model": model, "price": price,
               "profile": prof["id"], "profile_label": prof["label"],
               "prompt": prompt, "total": count, "done": 0, "failed": 0,
               "status": "queued", "size": opts.get("size") or opts.get("aspect"),
               "quality": opts.get("quality"),
               "items": [], "errors": [], "created": time.time(), "finished": None}
        with JOBS_LOCK:
            JOBS[jid] = job
            JOB_ORDER.append(jid)
            RECENT[sig] = (now, jid)
            while len(JOB_ORDER) > MAX_JOBS:
                JOBS.pop(JOB_ORDER.pop(0), None)
        payload = {"provider": api_name, "profile": profile_ref, "mode": mode, "prompt": prompt,
                   "api_key": prof["api_key"], "opts": opts, "files": files}
        for _ in range(count):
            TASK_Q.put((jid, payload))
        return self.send_json({"ok": True, "job": _job_public(job), "queued": TASK_Q.qsize(),
                               "count": count, "limit": limit, "parallel": GATE.snapshot()})

    def handle_sync(self, body, mode):
        """Legacy synchronous endpoints (/api/generate, /api/edit) — kept for old scripts."""
        cfg = load_config()
        api_name = norm_provider(body.get("provider") or cfg["provider"], cfg["provider"])
        if api_name == "nano":
            return self.send_json({"ok": False, "error": "Nano Banana 请使用 /api/jobs 队列接口"}, 200)
        try:
            prof, model = resolve_route(cfg, api_name, body.get("model"), body.get("profile"))
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 200)
        if not prof["api_key"]:
            return self.send_json({"ok": False, "error": "%s 配置档「%s」还没有填 API Key"
                                   % (PROVIDER_LABEL[api_name], prof["label"])}, 200)
        prompt = (body.get("prompt") or "").strip()
        if not prompt:
            return self.send_json({"ok": False, "error": "prompt 不能为空"}, 200)
        files = []
        try:
            for i, item in enumerate(body.get("images") or []):
                b64, _ = data_url_to_bytes(item.get("data") or "")
                files.append((item.get("name") or ("ref%d.png" % i), base64.b64decode(b64)))
        except Exception:
            return self.send_json({"ok": False, "error": "参考图解码失败，换一张图再试"}, 200)
        if mode == "edit" and not files:
            return self.send_json({"ok": False, "error": "请先添加参考图"}, 200)
        try:
            opts = api.resolve_options(
                model, size=body.get("size"), quality=body.get("quality"),
                background=body.get("background"), response_format=body.get("response_format"),
                input_fidelity=(body.get("input_fidelity") if mode == "edit" else None),
            )
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 200)
        try:
            if mode == "edit":
                res = api.edit(prompt, files, prof["api_key"], base_url=prof["base_url"],
                               timeout=int(body.get("timeout") or 300), **opts)
            else:
                res = api.generate(prompt, prof["api_key"], base_url=prof["base_url"],
                                   timeout=int(body.get("timeout") or 300), **opts)
        except api.APIError as e:
            return self.send_json({"ok": False, "error": explain_error(e, prof, model),
                                   "status": e.status, "detail": e.body}, 200)
        meta = {
            "type": mode, "provider": api_name, "profile": prof["label"], "model": model,
            "prompt": prompt, "size": opts.get("size"), "quality": opts.get("quality"),
            "usage": res["usage"], "elapsed": res["elapsed"],
            "refs": [f[0] for f in files] if files else [],
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        path = api.save(OUT_DIR, res["image"], res["ext"], mode, meta)
        return self.send_json({
            "ok": True,
            "file": os.path.basename(path),
            "url": "/outputs/" + os.path.basename(path),
            "elapsed": res["elapsed"],
            "usage": res["usage"],
        })


def list_outputs(limit=60):
    if not os.path.isdir(OUT_DIR):
        return []
    names = [
        n
        for n in os.listdir(OUT_DIR)
        if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
    ]
    names.sort(key=lambda n: os.path.getmtime(os.path.join(OUT_DIR, n)), reverse=True)
    items = []
    for n in names[:limit]:
        p = os.path.join(OUT_DIR, n)
        meta = {}
        if os.path.isfile(p + ".json"):
            try:
                with open(p + ".json", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                pass
        items.append(
            {
                "name": n,
                "url": "/outputs/" + n,
                "mtime": int(os.path.getmtime(p)),
                "size_kb": int(os.path.getsize(p) / 1024),
                "meta": meta,
            }
        )
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8756)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--workers", type=int, default=None,
                    help="初始并发数（3 或 5，默认用 config.json 里的设置；页面里可随时改）")
    args = ap.parse_args()

    cfg = load_config()
    # 首次运行或旧配置迁移后落盘一次，让磁盘上的结构和新版一致
    raw_cfg = None
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                raw_cfg = json.load(f)
        except Exception:
            raw_cfg = None
    if not isinstance(raw_cfg, dict) or not isinstance(raw_cfg.get("profiles"), list):
        save_config(cfg)

    if os.environ.get("APINEBULA_API_KEY") and not any(p["api_key"] for p in profiles_of(cfg, "gpt")):
        prof = active_profile(cfg, "gpt")
        if prof is not None:
            prof["api_key"] = os.environ["APINEBULA_API_KEY"]
            save_config(cfg)

    if args.workers is not None:
        cfg["max_parallel"] = norm_parallel(args.workers)
    GATE.set_limit(cfg["max_parallel"])

    os.makedirs(OUT_DIR, exist_ok=True)
    srv = None
    last_err = None
    for p in [args.port + i for i in range(21)]:  # 端口被占就往后挪，最多试 21 个
        try:
            srv = Server((args.host, p), Handler)
            args.port = p
            break
        except OSError as e:
            last_err = e
    if srv is None:
        print("启动失败：%s" % last_err)
        return
    srv.daemon_threads = True
    for _ in range(MAX_WORKERS):
        threading.Thread(target=worker_loop, daemon=True).start()
    url = "http://%s:%d/" % (args.host, args.port)
    print("=" * 52)
    print("  GPT Image Studio 已启动")
    print("  %s" % url)
    print("=" * 52)
    print("输出目录: %s" % OUT_DIR)
    for prof in cfg["profiles"]:
        print("配置档  : %-12s %s @ %s%s" % (
            prof["label"], " / ".join(prof["models"]) or "(未限制)", prof["base_url"],
            "" if prof["api_key"] else "  [未填 Key]"))
    print("并发生成: %d 路（页面里勾选可切到 5 路）" % GATE.snapshot()["limit"])
    print("关闭本窗口即停止服务。")
    if not any(p["api_key"] for p in cfg["profiles"]):
        print("提示: 尚未配置 API Key，请在页面右上角「设置」里填写。")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
