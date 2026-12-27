"""Minimal, dependency-free client for OpenAI-compatible image APIs.

GPT Image 2.6 is the primary target; 2.5 / generic OpenAI-compatible gateways
still work through the same entry points:

  POST {base_url}/images/generations   -> text to image
  POST {base_url}/images/edits         -> image editing (multipart)
  POST {base_url}/chat/completions     -> Gemini image models ("Nano Banana")

Facts verified against the APINebula gpt-image-2.6 gateway (2026-12-18):

  * Every request carries a browser User-Agent; urllib's default UA is
    rejected by Cloudflare with HTTP 403 / error code 1010.
  * Only real parameters are sent: prompt, reference images, input_fidelity,
    size (aspect ratio only), quality, background, response_format (transport).
    moderation / user are only sent when a caller explicitly passes them.
  * 2.6 family (gpt-image-2.6 / -flare / -sunburst) accepts quality low|high
    and background transparent only; size is one of five presets and only
    picks the aspect ratio (output is ~1.573 MP regardless). 2.5 and unknown
    models stay permissive.
  * response_format defaults to url: b64_json was measured >3x slower.

Only the Python standard library is used, so this module runs unchanged under
the official CPython, the Windows embeddable distribution, or the interpreter
bundled with ComfyUI.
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
DEFAULT_NANO_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_NANO_MODEL = "gemini-3.1-flash-image"

# Cloudflare blocks urllib's default UA (403, error code 1010).
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# ![image](data:image/jpeg;base64,...)  —— 网关把结果塞在 assistant 文本里
_MD_IMG = re.compile(
    r"!\[[^\]]*\]\(\s*(data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+|https?://[^)\s]+)\s*\)"
)
_DATA_IMG = re.compile(r"data:image/([a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)")

# ---------------------------------------------------------------- model rules
# Families share one parameter surface. Add a new family here instead of
# special-casing model names across the code base.
FAMILY_26 = "gpt26"
FAMILY_25 = "gpt25"
FAMILY_ANY = "generic"

SIZES_26 = ("auto", "1024x1024", "1920x1080", "1536x1024", "1024x1536")
QUALITIES_26 = ("low", "high")
BACKGROUNDS_26 = (None, "transparent")

MODEL_SPECS = {
    FAMILY_26: {
        "label": "GPT Image 2.6",
        "sizes": SIZES_26,
        "qualities": QUALITIES_26,
        "backgrounds": BACKGROUNDS_26,
        "response_formats": ("url",),
        "fidelities": ("low", "high"),
    },
    FAMILY_25: {
        "label": "GPT Image 2.5",
        "sizes": None,  # auto / 任意 宽x高
        "qualities": ("low", "medium", "high", "auto", "xhigh", "max"),
        "backgrounds": (None, "opaque", "transparent"),
        "response_formats": ("url", "b64_json"),
        "fidelities": ("low", "high"),
    },
    FAMILY_ANY: {
        "label": "通用",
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
    """Map a model id to its parameter family."""
    m = (model or "").strip().lower()
    if m.startswith("gpt-image-2.6"):
        return FAMILY_26
    if m.startswith("gpt-image-2.5") or m == "gpt-image-2":
        return FAMILY_25
    return FAMILY_ANY


def model_spec(model):
    return MODEL_SPECS[model_family(model)]


def _join(values):
    return " / ".join("默认" if v is None else str(v) for v in values)


def resolve_options(model, size=None, quality=None, background=None,
                    response_format=None, input_fidelity=None):
    """Validate and normalise options for this model family.

    Unknown/missing values fall back to family defaults. For the 2.6 family
    this is a strict whitelist: a value outside it raises ValueError instead
    of being silently sent to the gateway. response_format is transport-level
    and is forced to "url" on 2.6. input_fidelity is only included in the
    returned dict when the caller passes it (edit requests).
    """
    name = model or DEFAULT_MODEL
    spec = model_spec(name)
    fam = model_family(name)
    out = {}

    s = (str(size).strip() if size is not None else "") or "auto"
    if s != "auto" and not re.match(r"^\d{2,5}x\d{2,5}$", s):
        raise ValueError("%s：size 只能是 auto 或 宽x高，收到 %r" % (name, size))
    if spec["sizes"] is not None and s not in spec["sizes"]:
        raise ValueError("%s 只支持 size = %s，收到 %s" % (name, _join(spec["sizes"]), s))
    out["size"] = s

    q = (str(quality).strip() if quality is not None else "") or "high"
    if q not in spec["qualities"]:
        raise ValueError("%s 只支持 quality = %s，收到 %s" % (name, _join(spec["qualities"]), q))
    out["quality"] = q

    bg = background
    if isinstance(bg, str):
        bg = bg.strip() or None
    if bg == "auto":
        bg = None
    if bg not in spec["backgrounds"]:
        raise ValueError("%s 只支持 background = %s，收到 %s"
                         % (name, _join(spec["backgrounds"]), bg))
    out["background"] = bg

    rf = (str(response_format).strip() if response_format is not None else "") or "url"
    if rf not in spec["response_formats"]:
        if fam == FAMILY_26:
            rf = "url"
        else:
            raise ValueError("%s 只支持 response_format = %s，收到 %s"
                             % (name, _join(spec["response_formats"]), rf))
    out["response_format"] = rf

    if input_fidelity is not None:
        fid = str(input_fidelity).strip() or "high"
        if fid not in spec["fidelities"]:
            raise ValueError("%s 只支持 input_fidelity = %s，收到 %s"
                             % (name, _join(spec["fidelities"]), fid))
        out["input_fidelity"] = fid

    return out


def _opener():
    ctx = ssl.create_default_context()
    # Honours HTTP(S)_PROXY from the environment when present.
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
    """Build a multipart/form-data body without any third-party library."""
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
        out += (
            'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
            % (name, filename)
        ).encode("utf-8")
        out += ("Content-Type: %s\r\n\r\n" % mime).encode()
        out += blob + b"\r\n"
    out += ("--%s--\r\n" % boundary).encode()
    return bytes(out), "multipart/form-data; boundary=%s" % boundary


def _download(url, timeout=120, retries=2):
    """Fetch the image from the temporary CDN link (browser UA + retries)."""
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


def sniff_ext(blob):
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if blob[:2] == b"\xff\xd8":
        return ".jpg"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return ".webp"
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ".png"


def _extract(resp):
    """Return (image_bytes, extension) for either b64_json or url responses."""
    item = (resp.get("data") or [{}])[0]
    if item.get("b64_json"):
        blob = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        blob = _download(item["url"])
    else:
        raise APIError(0, "response contains neither b64_json nor url: %s" % str(resp)[:300])
    return blob, sniff_ext(blob)


def list_models(base_url=DEFAULT_BASE, api_key="", timeout=30):
    """Return the model ids this endpoint exposes (GET {base_url}/models)."""
    url = (base_url or DEFAULT_BASE).rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + api_key,
        "User-Agent": USER_AGENT,
    })
    try:
        with _opener().open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:300]
        raise APIError(e.code, body) from None
    except urllib.error.URLError as e:
        raise APIError(0, "network error: %s" % (e.reason,)) from None
    except json.JSONDecodeError as e:
        raise APIError(0, "response is not JSON: %s" % e) from None
    items = data.get("data") if isinstance(data, dict) else data
    ids = []
    for it in items or []:
        mid = it.get("id") if isinstance(it, dict) else it
        if isinstance(mid, str) and mid:
            ids.append(mid)
    return ids


def _fields(model, opts):
    return {
        "model": model or DEFAULT_MODEL,
        "size": opts["size"],
        "quality": opts["quality"],
        "background": opts["background"],
        "response_format": opts["response_format"],
    }


def generate(prompt, api_key, base_url=DEFAULT_BASE, model=DEFAULT_MODEL, size="auto",
             quality="high", background=None, response_format="url",
             moderation=None, user=None, timeout=300):
    """Text to image. Returns dict with image / ext / usage / elapsed / raw."""
    started = time.time()
    body = _fields(model, resolve_options(model, size, quality, background, response_format))
    if moderation is not None:
        body["moderation"] = moderation
    if user is not None:
        body["user"] = user
    body["prompt"] = prompt
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    resp = _post(
        (base_url or DEFAULT_BASE).rstrip("/") + "/images/generations",
        data,
        {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        timeout,
    )
    blob, ext = _extract(resp)
    return {
        "image": blob,
        "ext": ext,
        "usage": resp.get("usage") or {},
        "elapsed": round(time.time() - started, 2),
        "raw": resp,
    }


def edit(prompt, images, api_key, base_url=DEFAULT_BASE, model=DEFAULT_MODEL, size="auto",
         quality="high", background=None, input_fidelity="high",
         response_format="url", moderation=None, user=None, timeout=300):
    """Image editing with one or more reference images.

    images: [(filename, bytes), ...] — order matters, the first one is the subject.
    """
    if not images:
        raise ValueError("editing requires at least one reference image")
    started = time.time()
    opts = resolve_options(model, size, quality, background, response_format, input_fidelity)
    fields = {"model": model or DEFAULT_MODEL}
    fields.update(opts)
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
    return {
        "image": blob,
        "ext": ext,
        "usage": resp.get("usage") or {},
        "elapsed": round(time.time() - started, 2),
        "raw": resp,
    }


# ---------------------------------------------------------------- Nano Banana
def _data_url(blob, filename="ref.png"):
    mime = mimetypes.guess_type(filename or "ref.png")[0] or "image/png"
    return "data:%s;base64,%s" % (mime, base64.b64encode(blob).decode("ascii"))


def _b64_blob(s):
    return base64.b64decode("".join(s.split()))


def _from_url(url, timeout=120):
    if url.startswith("data:"):
        return _b64_blob(url.split(",", 1)[1])
    return _download(url, timeout=timeout)


def _text_of(content):
    """Flatten an OpenAI chat `content` (string or part list) into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text") or "" for p in content if isinstance(p, dict))
    return ""


def _images_of(content, timeout=120):
    """Pull every image out of an assistant message (data URLs, links, parts)."""
    found = []
    if isinstance(content, str) or content is None:
        text = content or ""
    else:
        text = _text_of(content)
        for p in content if isinstance(content, list) else []:
            if not isinstance(p, dict):
                continue
            url = (p.get("image_url") or {}).get("url") if isinstance(p.get("image_url"), dict) else p.get("image_url")
            if isinstance(url, str) and (url.startswith("data:") or url.startswith("http")):
                found.append(_from_url(url, timeout))
            inline = p.get("inline_data") or p.get("inlineData")
            if isinstance(inline, dict) and inline.get("data"):
                found.append(_b64_blob(inline["data"]))
    if text:
        for m in _MD_IMG.finditer(text):
            found.append(_from_url(m.group(1), timeout))
        if not found:
            for m in _DATA_IMG.finditer(text):
                found.append(_b64_blob(m.group(2)))
    return found


def nano_chat(prompt, images=(), api_key="", base_url=DEFAULT_NANO_BASE,
              model=DEFAULT_NANO_MODEL, aspect=None, timeout=300):
    """Generate or edit through a Gemini image model on the chat route.

    images: [(filename, bytes), ...] — optional, sent as multimodal content.
    aspect: kept for the record only; these models read the ratio from the
            prompt text, and most gateways drop image_config/aspect_ratio.

    Returns dict with image / ext / usage / elapsed / text / raw. `text` is
    whatever the model wrote next to the picture (often empty).
    """
    started = time.time()
    parts = [{"type": "text", "text": prompt}]
    for i, (filename, blob) in enumerate(images or []):
        parts.append({"type": "image_url",
                      "image_url": {"url": _data_url(blob, filename or ("ref%d.png" % i))}})
    body = {
        "model": model or DEFAULT_NANO_MODEL,
        "messages": [{"role": "user", "content": parts}],
        "modalities": ["text", "image"],
    }
    resp = _post(
        (base_url or DEFAULT_NANO_BASE).rstrip("/") + "/chat/completions",
        json.dumps(body, ensure_ascii=False).encode("utf-8"),
        {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        timeout,
    )
    blobs = []
    choices = resp.get("choices") or []
    msg = (choices[0].get("message") if choices else {}) or {}
    blobs.extend(_images_of(msg.get("content"), timeout))
    extra = msg.get("images")
    if isinstance(extra, list) and extra:
        blobs.extend(_images_of(extra, timeout))
    if not blobs and resp.get("data"):  # some gateways answer in Images format
        blobs.append(_from_url((resp["data"][0] or {}).get("url") or
                               "data:%s" % (resp["data"][0] or {}).get("b64_json", ""), timeout))
    if not blobs:
        raise APIError(0, "no image in the reply: %s" % str(resp)[:400])
    note = _text_of(msg.get("content")).strip()
    note = _MD_IMG.sub("", note).strip()
    return {
        "image": blobs[0],
        "ext": sniff_ext(blobs[0]),
        "usage": resp.get("usage") or {},
        "elapsed": round(time.time() - started, 2),
        "text": note,
        "raw": resp,
    }


def save(dest_dir, blob, ext=".png", prefix="img", meta=None):
    """Write the image plus an optional sidecar .json, return the path.

    Concurrent workers often finish in the same second, so the filename is
    claimed with O_EXCL and a short random suffix is used on collision —
    otherwise two threads would fight over the same path on Windows.
    """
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
