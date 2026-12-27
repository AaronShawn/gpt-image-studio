"""Minimal, dependency-free client for OpenAI-compatible image APIs.

Self-contained copy for the ComfyUI node (custom_nodes/ only gets this folder,
so it cannot import the repo's core/image_api.py). Kept in sync with it:

  * browser User-Agent on every request (Cloudflare rejects urllib's default
    with HTTP 403 / error code 1010);
  * GPT Image 2.6 family = strict parameter whitelist (size preset, quality
    low|high, background transparent only, response_format forced to url);
    2.5 and unknown models stay permissive;
  * response_format defaults to "url"; moderation / user are opt-in only.

Only the Python standard library is used.
"""

import base64
import json
import mimetypes
import os
import re
import ssl
import time
import urllib.error
import urllib.request
import uuid

DEFAULT_BASE = "https://api.apinebula.org/v1"
DEFAULT_MODEL = "gpt-image-2.6"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

FAMILY_26 = "gpt26"
FAMILY_25 = "gpt25"
FAMILY_ANY = "generic"

SIZES_26 = ("auto", "1024x1024", "1920x1080", "1536x1024", "1024x1536")

MODEL_SPECS = {
    FAMILY_26: {
        "sizes": SIZES_26,
        "qualities": ("low", "high"),
        "backgrounds": (None, "transparent"),
        "response_formats": ("url",),
        "fidelities": ("low", "high"),
    },
    FAMILY_25: {
        "sizes": None,
        "qualities": ("low", "medium", "high", "auto", "xhigh", "max"),
        "backgrounds": (None, "opaque", "transparent"),
        "response_formats": ("url", "b64_json"),
        "fidelities": ("low", "high"),
    },
    FAMILY_ANY: {
        "sizes": None,
        "qualities": ("low", "medium", "high", "auto"),
        "backgrounds": (None, "opaque", "transparent"),
        "response_formats": ("url", "b64_json"),
        "fidelities": ("low", "high"),
    },
}


class APIError(Exception):
    """Raised for any non-2xx response or transport failure."""

    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__("HTTP %s: %s" % (status, str(body)[:500]))


def model_family(model):
    m = (model or "").strip().lower()
    if m.startswith("gpt-image-2.6"):
        return FAMILY_26
    if m.startswith("gpt-image-2.5") or m == "gpt-image-2":
        return FAMILY_25
    return FAMILY_ANY


def _join(values):
    return " / ".join("默认" if v is None else str(v) for v in values)


def resolve_options(model, size=None, quality=None, background=None,
                    response_format=None, input_fidelity=None):
    """Validate options for the model family; raise ValueError on bad values."""
    name = model or DEFAULT_MODEL
    fam = model_family(name)
    spec = MODEL_SPECS[fam]
    out = {}

    s = (str(size).strip() if size is not None else "") or "auto"
    if s != "auto" and not re.match(r"^\d{2,5}x\d{2,5}$", s):
        raise ValueError("%s: size must be auto or WxH, got %r" % (name, size))
    if spec["sizes"] is not None and s not in spec["sizes"]:
        raise ValueError("%s only supports size = %s, got %s" % (name, _join(spec["sizes"]), s))
    out["size"] = s

    q = (str(quality).strip() if quality is not None else "") or "high"
    if q not in spec["qualities"]:
        raise ValueError("%s only supports quality = %s, got %s" % (name, _join(spec["qualities"]), q))
    out["quality"] = q

    bg = background
    if isinstance(bg, str):
        bg = bg.strip() or None
    if bg == "auto":
        bg = None
    if bg not in spec["backgrounds"]:
        raise ValueError("%s only supports background = %s, got %s"
                         % (name, _join(spec["backgrounds"]), bg))
    out["background"] = bg

    rf = (str(response_format).strip() if response_format is not None else "") or "url"
    if rf not in spec["response_formats"]:
        if fam == FAMILY_26:
            rf = "url"
        else:
            raise ValueError("%s only supports response_format = %s, got %s"
                             % (name, _join(spec["response_formats"]), rf))
    out["response_format"] = rf

    if input_fidelity is not None:
        fid = str(input_fidelity).strip() or "high"
        if fid not in spec["fidelities"]:
            raise ValueError("%s only supports input_fidelity = %s, got %s"
                             % (name, _join(spec["fidelities"]), fid))
        out["input_fidelity"] = fid
    return out


def _opener():
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))


def _post(url, data, headers, timeout):
    headers = dict(headers or {})
    headers.setdefault("User-Agent", USER_AGENT)
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _opener().open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = raw
        raise APIError(e.code, body) from None
    except urllib.error.URLError as e:
        raise APIError(0, "network error: %s" % (e.reason,)) from None
    except json.JSONDecodeError as e:
        raise APIError(0, "response is not JSON: %s" % e) from None


def _multipart(fields, files):
    boundary = "----gptimagestudio" + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        if v is None:
            continue
        out += ("--%s\r\n" % boundary).encode()
        out += ('Content-Disposition: form-data; name="%s"\r\n\r\n' % k).encode()
        out += str(v).encode("utf-8") + b"\r\n"
    for name, filename, mime, blob in files:
        out += ("--%s\r\n" % boundary).encode()
        out += ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                % (name, filename)).encode("utf-8")
        out += ("Content-Type: %s\r\n\r\n" % mime).encode()
        out += blob + b"\r\n"
    out += ("--%s--\r\n" % boundary).encode()
    return bytes(out), "multipart/form-data; boundary=%s" % boundary


def _download(url, timeout=120, retries=2):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with _opener().open(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise APIError(0, "download failed after %d tries: %s" % (retries + 1, last))


def _extract(resp):
    item = (resp.get("data") or [{}])[0]
    if item.get("b64_json"):
        blob = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        blob = _download(item["url"])
    else:
        raise APIError(0, "response contains neither b64_json nor url: %s" % str(resp)[:300])
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif blob[:2] == b"\xff\xd8":
        ext = ".jpg"
    elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        ext = ".webp"
    elif blob[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    else:
        ext = ".png"
    return blob, ext


def generate(prompt, api_key, base_url=DEFAULT_BASE, model=DEFAULT_MODEL, size="auto",
             quality="high", background=None, response_format="url",
             moderation=None, user=None, timeout=300):
    started = time.time()
    body = {"model": model or DEFAULT_MODEL}
    body.update(resolve_options(model, size, quality, background, response_format))
    if moderation is not None:
        body["moderation"] = moderation
    if user is not None:
        body["user"] = user
    body["prompt"] = prompt
    resp = _post(
        (base_url or DEFAULT_BASE).rstrip("/") + "/images/generations",
        json.dumps(body, ensure_ascii=False).encode("utf-8"),
        {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        timeout,
    )
    blob, ext = _extract(resp)
    return {"image": blob, "ext": ext, "usage": resp.get("usage") or {},
            "elapsed": round(time.time() - started, 2), "raw": resp}


def edit(prompt, images, api_key, base_url=DEFAULT_BASE, model=DEFAULT_MODEL, size="auto",
         quality="high", background=None, input_fidelity="high",
         response_format="url", moderation=None, user=None, timeout=300):
    if not images:
        raise ValueError("editing requires at least one reference image")
    started = time.time()
    fields = {"model": model or DEFAULT_MODEL}
    fields.update(resolve_options(model, size, quality, background, response_format, input_fidelity))
    if moderation is not None:
        fields["moderation"] = moderation
    if user is not None:
        fields["user"] = user
    fields["prompt"] = prompt
    files = []
    for i, (filename, blob) in enumerate(images):
        mime = mimetypes.guess_type(filename or ("ref%d.png" % i))[0] or "image/png"
        files.append(("image", filename or ("ref%d.png" % i), mime, blob))
    payload, ctype = _multipart(fields, files)
    resp = _post(
        (base_url or DEFAULT_BASE).rstrip("/") + "/images/edits",
        payload,
        {"Authorization": "Bearer " + api_key, "Content-Type": ctype},
        timeout,
    )
    blob, ext = _extract(resp)
    return {"image": blob, "ext": ext, "usage": resp.get("usage") or {},
            "elapsed": round(time.time() - started, 2), "raw": resp}


def save(dest_dir, blob, ext=".png", prefix="img", meta=None):
    os.makedirs(dest_dir, exist_ok=True)
    stem = "%s-%s" % (prefix, time.strftime("%Y%m%d-%H%M%S"))
    path = None
    for attempt in range(50):
        suffix = "" if attempt == 0 else "-%s" % uuid.uuid4().hex[:4]
        candidate = os.path.join(dest_dir, stem + suffix + ext)
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        path = candidate
        break
    if path is None:
        raise OSError("could not allocate a unique filename in %s" % dest_dir)
    if meta is not None:
        try:
            with open(path + ".json", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return path
