# ComfyUI-GPTImageStudio

用你自己的 Key 调 OpenAI 格式的图像接口，在 ComfyUI 里直接出图。**以 GPT Image 2.6 为主**，2.5 / 其他兼容网关照常可用。

## 安装

把本文件夹整体复制到 `ComfyUI/custom_nodes/` 下，重启 ComfyUI。节点出现在 **GPT Image Studio** 分类。

## 节点

| 节点 | 输入 | 输出 |
|---|---|---|
| GPT Image · 文生图 | prompt / size / quality / background / model / base_url / api_key / seed | IMAGE, file_path, usage |
| GPT Image · 参考图编辑 | prompt / image1–image4 / size / quality / input_fidelity / background / model / base_url / api_key / seed | IMAGE, file_path, usage |

`IMAGE` 输出可继续接下游节点；同时会落盘到 `ComfyUI/output/gptimage-*.png`。

## 配置

三个来源，优先级从高到低：

1. 节点上的 `model` / `base_url` / `api_key` 字段
2. 环境变量 `IMAGE_API_KEY`
3. 本目录下的 `config.json`

`config.json` 示例（该文件已在 .gitignore 中，不会被提交）：

```json
{
  "base_url": "https://api.apinebula.org/v1",
  "model": "gpt-image-2.6",
  "api_key": "sk-..."
}
```

也可以直接抄工作台的 `config.json`（多把 Key 的 `profiles[]` 结构）：节点会按 `model` 找到声明了它的配置档，用那一把 Key 和地址；没传 `model` 时用 `model.gpt`。

## 模型与参数

- **2.6 家族**（`gpt-image-2.6`、`gpt-image-2.6-flare`、`gpt-image-2.6-sunburst`）走严格白名单：
  `size` 只能是 `auto / 1024x1024 / 1920x1080 / 1536x1024 / 1024x1536`，`quality` 只能是 `low / high`，
  `background` 只能不传或 `transparent`；传别的值客户端会直接报错，不会静默改参数
- **2.5 家族**保留 `medium / auto` 和 `xhigh / max` 质量档，`size` 任意宽高
- 所有请求自动带浏览器 User-Agent（不带会被网关的 Cloudflare 拦成 403/1010）
- 返回固定按 `url` 取图，下载失败自动重试

## 注意

- `seed` 变了才会重新请求，否则命中 ComfyUI 缓存 —— 想省钱就别乱动 seed
- 一次请求出一张图，单张 20–45 秒，编辑更久
- `size` 只决定比例；`auto` 让模型按提示词决定
- `background` 默认 `auto`（不传）；2.6 下不要选 `opaque`
