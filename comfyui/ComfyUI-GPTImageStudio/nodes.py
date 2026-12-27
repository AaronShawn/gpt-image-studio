"""ComfyUI nodes: GPT Image (text to image / image editing), 2.6 first.

Talks to any OpenAI-compatible Images API with your own key. The GPT Image
2.6 family (gpt-image-2.6 / gpt-image-2.6-flare / gpt-image-2.6-sunburst) is
validated against its strict parameter whitelist; 2.5 and unknown models stay
permissive.

Install: copy this folder into ComfyUI/custom_nodes/ and restart ComfyUI.
Nodes show up under the "GPT Image Studio" category.
"""

import io
import json
import os

import numpy as np
import torch
from PIL import Image

import folder_paths

from . import client

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")

# 2.6 family only accepts these five size presets (ratio only, output ~1.573MP).
# 2.5 / generic gateways accept other WxH values through the client API.
SIZES = ["auto", "1024x1024", "1920x1080", "1536x1024", "1024x1536"]
# 2.6 uses low|high; medium/auto/xhigh/max are kept for 2.5 compatibility and
# rejected with a clear message when used with a 2.6 model.
QUALITIES = ["low", "high", "medium", "auto", "xhigh", "max"]
BACKGROUNDS = ["auto", "transparent", "opaque"]
FIDELITY = ["high", "low"]


def _conf():
    if os.path.isfile(CONFIG):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            pass
    return {}


def _conf_model(conf):
    m = conf.get("model")
    if isinstance(m, str) and m.strip():
        return m.strip()
    if isinstance(m, dict):
        return (m.get("gpt") or "").strip()
    return ""


def _profile_for(conf, model):
    """Pick a profile from a studio-style config.json (multi-key)."""
    profiles = conf.get("profiles")
    if not isinstance(profiles, list):
        return None
    items = [p for p in profiles if isinstance(p, dict) and p.get("api", "gpt") == "gpt"]
    for p in items:
        if model in (p.get("models") or []):
            return p
    active = conf.get("active_profile")
    pid = active.get("gpt") if isinstance(active, dict) else None
    for p in items:
        if p.get("id") == pid:
            return p
    return items[0] if items else None


def resolve(field_key, field_base, field_model):
    """Resolve (api_key, base_url, model) for one request.

    Priority: node fields > IMAGE_API_KEY env > config.json.
    config.json accepts both the flat layout (api_key / base_url / model) and
    the workbench's multi-profile layout (profiles[] + model.gpt); the profile
    whose models list contains the chosen model supplies its key and base_url.
    """
    conf = _conf()
    model = (field_model or "").strip() or _conf_model(conf) or client.DEFAULT_MODEL
    prof = _profile_for(conf, model)
    key = ((field_key or "").strip()
           or (os.environ.get("IMAGE_API_KEY") or "").strip()
           or ((prof or {}).get("api_key") or "").strip()
           or (conf.get("api_key") or "").strip())
    base = ((field_base or "").strip()
            or ((prof or {}).get("base_url") or "").strip()
            or (conf.get("base_url") or "").strip()
            or client.DEFAULT_BASE)
    if not key:
        raise RuntimeError(
            "No API key. Fill the api_key field, set IMAGE_API_KEY, or put "
            '{"api_key": "..."} (or a studio config.json with profiles) into %s' % CONFIG
        )
    return key, base.rstrip("/"), model


def tensor_to_pngs(image):
    """IMAGE ([B,H,W,C] float 0..1) -> [(filename, png bytes)]"""
    out = []
    if image is None:
        return out
    if image.dim() == 3:
        image = image.unsqueeze(0)
    for i in range(image.shape[0]):
        arr = (image[i].detach().cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
        img = Image.fromarray(arr, mode="RGBA") if arr.shape[-1] == 4 else Image.fromarray(arr[:, :, :3], mode="RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        out.append(("ref%d.png" % i, buf.getvalue()))
    return out


def png_to_tensor(blob):
    img = Image.open(io.BytesIO(blob))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    arr = np.array(img).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None,]


class GPTImageGenerate:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "", "dynamicPrompts": True}),
                "size": (SIZES, {"default": "auto"}),
                "quality": (QUALITIES, {"default": "high"}),
                "background": (BACKGROUNDS, {"default": "auto"}),
            },
            "optional": {
                "model": ("STRING", {"default": ""}),
                "base_url": ("STRING", {"default": ""}),
                "api_key": ("STRING", {"default": "", "multiline": False}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF,
                                 "control_after_generate": True}),
                "timeout": ("INT", {"default": 300, "min": 30, "max": 900}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "file_path", "usage")
    FUNCTION = "run"
    CATEGORY = "GPT Image Studio"
    DESCRIPTION = "Text to image via an OpenAI-compatible Images API (GPT Image 2.6 first)"

    def run(self, prompt, size, quality, background, model="", base_url="",
            api_key="", seed=0, timeout=300):
        if not prompt.strip():
            raise RuntimeError("prompt is empty")
        key, base, model = resolve(api_key, base_url, model)
        res = client.generate(
            prompt,
            key,
            base_url=base,
            model=model,
            size=size,
            quality=quality,
            background=None if background == "auto" else background,
            timeout=int(timeout),
        )
        meta = {"type": "generate", "model": model, "prompt": prompt, "size": size,
                "quality": quality, "background": background, "usage": res["usage"],
                "elapsed": res["elapsed"], "seed": seed}
        path = client.save(folder_paths.get_output_directory(), res["image"], res["ext"], "gptimage", meta)
        return (png_to_tensor(res["image"]), path, json.dumps(res["usage"], ensure_ascii=False))

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return kwargs.get("seed", 0)


class GPTImageEdit:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "", "dynamicPrompts": True}),
                "image1": ("IMAGE",),
                "size": (SIZES, {"default": "auto"}),
                "quality": (QUALITIES, {"default": "high"}),
                "input_fidelity": (FIDELITY, {"default": "high"}),
            },
            "optional": {
                "image2": ("IMAGE",),
                "image3": ("IMAGE",),
                "image4": ("IMAGE",),
                "background": (BACKGROUNDS, {"default": "auto"}),
                "model": ("STRING", {"default": ""}),
                "base_url": ("STRING", {"default": ""}),
                "api_key": ("STRING", {"default": "", "multiline": False}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF,
                                 "control_after_generate": True}),
                "timeout": ("INT", {"default": 300, "min": 30, "max": 900}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "file_path", "usage")
    FUNCTION = "run"
    CATEGORY = "GPT Image Studio"
    DESCRIPTION = "Edit images with up to 4 reference inputs"

    def run(self, prompt, image1, size, quality, input_fidelity,
            image2=None, image3=None, image4=None, background="auto",
            model="", base_url="", api_key="", seed=0, timeout=300):
        if not prompt.strip():
            raise RuntimeError("prompt is empty")
        refs = []
        for img in (image1, image2, image3, image4):
            refs.extend(tensor_to_pngs(img))
        refs = refs[:16]
        key, base, model = resolve(api_key, base_url, model)
        res = client.edit(
            prompt,
            refs,
            key,
            base_url=base,
            model=model,
            size=size,
            quality=quality,
            background=None if background == "auto" else background,
            input_fidelity=input_fidelity,
            timeout=int(timeout),
        )
        meta = {"type": "edit", "model": model, "prompt": prompt, "size": size, "quality": quality,
                "input_fidelity": input_fidelity, "refs": [r[0] for r in refs],
                "usage": res["usage"], "elapsed": res["elapsed"], "seed": seed}
        path = client.save(folder_paths.get_output_directory(), res["image"], res["ext"], "gptimage", meta)
        return (png_to_tensor(res["image"]), path, json.dumps(res["usage"], ensure_ascii=False))

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return kwargs.get("seed", 0)


NODE_CLASS_MAPPINGS = {
    "GPTImageGenerate": GPTImageGenerate,
    "GPTImageEdit": GPTImageEdit,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "GPTImageGenerate": "GPT Image · 文生图",
    "GPTImageEdit": "GPT Image · 参考图编辑",
}
