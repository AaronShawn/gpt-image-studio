# GPT Image Studio

**本地生图工作台 · 自带 API Key · 以 GPT Image 2.6 为主，多把 Key 各管各的模型**

一个单文件就能跑起来的本地 Web 工作台：左边写提示词，右边出图，图自动落盘。
支持文生图和参考图编辑，前端零构建、后端零依赖，附带 ComfyUI 节点。

![界面截图](docs/screenshot.png)

---

## 特性

- **零依赖**：只用 Python 标准库。不需要 `pip install`，官方 CPython / Windows 嵌入式版 / ComfyUI 内置 Python 都能直接跑
- **2.6 优先适配**：默认模型 `gpt-image-2.6`，参数按 2.6 家族严格白名单校验（`quality` 只有 `low/high`、`size` 只有 5 个预设、`background` 只有透明或不传、`response_format` 固定 `url`），请求自动带浏览器 UA 绕过 Cloudflare 1010；2.5 / `gpt-image-2` 与通用网关保留兼容
- **多把 Key，各管各的模型**：每把 Key 是一个「配置档」（名称 + 地址 + Key + 可用模型列表）。选模型时按模型名自动用对应配置档的 Key —— 一把 Key 专门跑 `gpt-image-2.6`，另一把 Key 跑真实版 `gpt-image-2.6-flare` / `gpt-image-2.6-sunburst`，互不干扰。顶栏会显示当前用的是哪一把
- **两套接口，一键切换**：左上角在 **GPT Image**（`/images/generations` + `/images/edits`）和 **Nano Banana**（Gemini 图像模型的 `/chat/completions`）之间切，模型列表、参数面板、价格显示一起换
- **模型带价格，价格能自己改**：下拉里直接标出每个模型每次多少钱；模型不用了、换了新模型，都在「模型价格…」里自己填，拉取列表时已下架的模型价格会自动清掉
- **拖到哪儿都行**：图片拖进窗口任意位置即可当参考图，不用瞄准那个小方框；文生图模式下会自动切到「参考图编辑」。Ctrl+V 粘贴同理
- **右侧最近 10 张**：图片显示区右边竖排两列最近结果，来回切换对比不用往下翻；`←` `→` 也能翻
- **历史默认折叠**：最近 60 张还在，只是不再占满页面，需要时点开
- **批量与队列**：默认 **3 路并发**、一次最多排 3 张；勾选「允许 5 张并发」才放开到 5 路。生成期间可以继续改参数提交，新任务进队列不打断前面的
- **本地留存**：图片存 `outputs/`，同名 `.json` 记录提示词、模型、配置档、参数和耗时
- **密钥不出机器**：Key 只写进本机 `config.json`，仅服务端读取，不会出现在页面、前端源码或日志里
- **可打包成便携版**：内置 Python 运行时，拷到 U 盘双击即用，目标机不需要装任何东西

## 快速开始

### 方式一：源码运行（需要 Python 3.9+）

```bash
git clone https://github.com/AaronShawn/gpt-image-studio.git
cd gpt-image-studio
python studio/server.py --open
```

浏览器会打开 `http://127.0.0.1:8756`。首次运行点右上角「设置」，会看到三个预置配置档：

![设置面板](docs/settings.png)

| 预置配置档 | 默认声明的模型 | 用途 |
|---|---|---|
| 2.6 标准 `std` | `gpt-image-2.6` | 适配版聚合入口，一把 Key |
| 2.6 真实版 `real` | `gpt-image-2.6-flare`、`gpt-image-2.6-sunburst` | 真实版两个型号，另一把 Key |
| Nano Banana `nano` | （留空，自动拉取） | Gemini 图像模型 |

每个配置档填三样东西：**名称**（随便起，方便区分）、**接口地址 `base_url`**（到 `/v1` 为止，默认 `https://api.apinebula.org/v1`）、**API Key**。
**不确定模型名怎么写？** 填好地址和 Key 后点「拉取该 Key 的模型列表」，程序会请求该网关的 `/v1/models`，把返回的模型自动写进这个配置档。

没有对应 Key 的配置档留空即可；同一个接口至少保留一个配置档，可以随时「＋ 新增配置档」。
端口被占用会自动往后顺延，控制台会打印真实地址和各配置档摘要。

### 方式二：Windows 便携版

到 [Releases](../../releases) 下载 `gpt-image-studio-win64.zip`，解压后双击 `launch.bat`。
包内自带 Python 3.12 运行时，不需要安装任何东西。

### 方式三：ComfyUI 节点

把 `comfyui/ComfyUI-GPTImageStudio` 整个文件夹复制到 `ComfyUI/custom_nodes/`，重启 ComfyUI，
节点库搜索 `GPT Image`，出现「文生图」和「参考图编辑」两个节点。节点也能直接复用工作台的多配置档 `config.json`。

## 界面速览

| 位置 | 作用 |
|---|---|
| 左上「GPT Image / Nano Banana」 | 切换接口。模型列表、参数面板、配色一起换 |
| 模型下拉 | 列出当前接口所有配置档声明的模型并集；同一个模型只列一次，标注属于哪个配置档；有价格的显示 `¥x.xx/次`。底部「价格…」可以自己改 |
| 顶栏 `Key xxx` 标签 | 当前模型用的是哪个配置档的 Key，鼠标悬停看它声明的可用模型 |
| 右上「设置」 | 配置档列表 → 新增 / 编辑 / 删除；编辑时可「拉取该 Key 的模型列表」，每个配置档独立保存 |
| 中间画布 | 显示当前图，打开时是空的 |
| 画布右侧两列 | 最近 10 张，点一下就在画布上切换；`←` `→` 翻 |
| 底部「历史（最近 60 张）」 | 默认折叠，点标题展开，缩略图可删 |
| 左下「允许 5 张并发」 | 关 = 3 路，开 = 5 路，即时生效不用重启 |

## 多把 Key 是怎么路由的

发任务时前端带上 `provider`、`model` 和当前选中的 `profile`，服务端 `resolve_route()` 决定用哪把 Key：

1. 传了 `profile`：用这个配置档；如果它声明了模型列表且里面没有这个模型，直接报错（防止拿错 Key 触发 403）
2. 没传 `profile`：找第一个把该模型写进「可用模型」的配置档
3. 都没有声明，但存在「可用模型留空 = 不限制」的配置档：用它
4. 仍找不到：报错并列出各配置档实际声明了哪些模型，提示去设置里拉取或手填

模型列表下拉是各配置档模型的并集，选中归属配置档后自动把该档设为当前配置档。
旧配置里「不限制模型」的配置档行为不变，老脚本只传 `model` 也能继续用。

## 模型与参数（重要）

**2.6、2.5、Nano 的规则各不相同，详见 [docs/models.md](docs/models.md)。** 摘要：

- **GPT Image 2.6 家族**有三个 ID：`gpt-image-2.6`（标准聚合入口）、`gpt-image-2.6-flare`（快档）、`gpt-image-2.6-sunburst`（质档）。
  切换靠改 `model` 字段本身，没有 `variant` / `tier` 之类的开关。公共参数走严格白名单：
  - `size`：`auto` / `1024x1024` / `1920x1080` / `1536x1024` / `1024x1536`
  - `quality`：`low` / `high`
  - `background`：不传 或 `transparent`
  - `response_format`：固定 `url`（`b64_json` 实测慢 3 倍以上）
  - `input_fidelity`（仅编辑）：`low` / `high`
  非白名单的值由服务端 / 客户端直接报错，不会静默改参数或发出去吃网关 400
- **GPT Image 2.5 / `gpt-image-2` 兼容**：`quality` 支持 `low/medium/high/auto/xhigh/max`，`size` 任意宽高，`background` 支持 `opaque`，`response_format` 可选 `url` / `b64_json`
- 其他未知模型走通用宽松规则
- **Nano Banana 是对话式接口**：没有独立的「编辑」端点，参考图是多模态输入的一部分；没有质量/背景参数；**画幅比例只能靠提示词**（网关通常不透传 `image_config`），界面上的比例选择器会把「画面比例 9:16」追加到提示词后面
- 模型后面的价格来自内置表或你自己填的值，**仅展示，不影响计费**；在模型下拉的「价格…」或设置里「模型价格…」随时改，拉取模型列表时会自动清理已下架模型的价格

### GPT Image 参数

| 界面控件 | 接口字段 | 2.6 家族 | 2.5 / 2 / 通用 | 作用 |
|---|---|---|---|---|
| 提示词 | `prompt` | ✓ | ✓ | 唯一决定画面内容的输入 |
| 参考图 | `image`（重复字段，文件上传） | ≤16 张 | ≤16 张 | 第一张是主体，顺序有意义 |
| 编辑模式 | — | `/images/edits` | `/images/edits` | 仅编辑模式有参考图和保真度 |
| 保真度 | `input_fidelity` | `high` / `low` | `high` / `low` | 高则尽量不动原图，低则允许重画 |
| 尺寸 | `size` | 5 个预设 | `auto` 或任意 `宽x高` | 只决定比例，实际像素由模型决定 |
| 质量 | `quality` | `low` / `high` | `low` / `medium` / `high` / `auto`（2.5 另有 `xhigh` / `max`） | 细节与耗时 |
| 背景 | `background` | 不传 / `transparent` | 不传 / `opaque` / `transparent` | 透明背景输出带 alpha 的 PNG |
| 返回格式 | `response_format` | 固定 `url` | `url` / `b64_json` | 2.6 强制 `url`；2.5 及以下优先 `url` |

**默认值**：尺寸 `auto`、质量 `high`、保真度 `high`、背景不传、返回 `url`。

### Nano Banana 参数

| 界面控件 | 实际作用 |
|---|---|
| 提示词 | 唯一决定画面的输入；编辑时写「改什么 + 保留什么」 |
| 参考图（可选） | 作为多模态内容一起发，≤14 张，第一张是主体 |
| 画幅比例 | 往提示词末尾追加一句「画面比例 9:16，竖版构图」 |
| 一次出几张 | 并行发 N 次请求，每张单独计费 |

### 关于速度

出图慢先看两件事，都跟软件没关系：

1. **`response_format`**：`b64_json` 会让网关把整张图 base64 内联进响应。实测同一个模型同一时刻，
   `url` 模式 30 秒返回、再花 30 秒从 CDN 下载；`b64_json` 要 **172 秒**。2.6 家族已直接固定 `url`，
   客户端拿到链接后自己下载（带重试）。
2. **时段**：同一把 Key 在凌晨 20–45 秒，晚高峰能到 180–240 秒，属于上游排队，不是客户端问题。

批量时程序默认 **3 路并发**（实测 3 张并行约等于 1 张的时间；串行则是 3 倍）。
5 路并发更吃上游额度、也更容易撞上网关限流，所以做成了左下角的勾选项。

### 关于手滑连点

- 提交按钮点下去会立刻变成「提交中…」并禁用，成功后再亮成绿色的「✓ 已提交 N 张」
- 就算真点了两次，服务端也会在 1.5 秒内把同一批（接口 + 配置档 + 模型 + 提示词 + 张数 + 尺寸 + 质量一样）合并成一单

### 关于分辨率

`size` 只影响**画面比例**，不是精确像素。多数图像模型会把输出量化到固定像素档位
（2.6 家族常见约 1.57 MP），不同服务商、不同计费档的档位不一样。填 `3840x2160` 不一定真给你 4K，
有些网关按分组限死 1K（选 2048 也回 1254×1254）。判断真实尺寸请看图片文件本身，而不是响应里的 `size` 字段。

小技巧：
- 竖版用标准值（如 `1024x1536`），短边太小的尺寸可能被服务端丢弃并回退到默认横版
- 先 `quality=low` 试构图，定了再 `high` 重跑同一段提示词
- flare / sunburst 对比时，只改模型、别改提示词，不然比不出来

## 目录结构

```
gpt-image-studio/
├─ studio/
│  ├─ server.py          # 本地 HTTP 服务（标准库）：配置档路由 / 队列 / 并发闸门
│  └─ index.html         # 单页界面（无框架、无构建）
├─ core/
│  └─ image_api.py       # 接口客户端：generate / edit / nano_chat / resolve_options / save
├─ comfyui/
│  └─ ComfyUI-GPTImageStudio/   # ComfyUI 自定义节点
├─ tools/
│  └─ build_portable.py  # 打包免安装 Windows 便携版
└─ docs/
   ├─ models.md          # 模型与参数说明（必读）
   ├─ screenshot.png
   └─ settings.png
```

## HTTP 接口

浏览器和本地服务之间就这几个端点，想接自己的脚本直接调：

| 端点 | 作用 |
|---|---|
| `GET /api/config` | 当前配置。`profiles` 只回 `{id,label,api,base_url,has_key,key_masked,models}`，**不返回明文 Key** |
| `POST /api/config` | 改配置，见下方动作表 |
| `POST /api/models` | 拉模型列表：`{profile}` 或 `{provider}`，可临时带 `base_url` / `api_key`（不落盘）；返回 `{ok, profile, saved, models:[{id,image}], dropped_prices, prices, prices_custom}` |
| `POST /api/prices` | 改价格：`{provider, prices:{"模型名": 0.05 或 ""}}` |
| `POST /api/jobs` | 提交任务：`{provider?, profile?, mode, prompt, count, model, images[], size, quality, background, response_format, input_fidelity}`（Nano 用 `aspect`） |
| `GET /api/jobs` | 队列与进度（含每个任务的 `profile` / `profile_label` / `model`） |
| `GET /api/history` | 最近 60 张（含同名 `.json` 里的参数） |
| `POST /api/delete` | 删一张结果：`{name}` |
| `POST /api/open-folder` | 打开输出目录 |
| `POST /api/generate`、`/api/edit` | 旧版同步接口（仅 GPT，脚本兼容用；新代码请用 `/api/jobs`） |

`POST /api/config` 的动作：

| 请求体 | 效果 |
|---|---|
| `{profile_add:{api,label,base_url,api_key,models}}` | 新增配置档 |
| `{profile:"id", label/base_url/api_key/models}` | 修改指定配置档（`api_key` 留空不改；`clear_key:true` 清除） |
| `{profile:"id", delete:true}` | 删除配置档（每个接口至少保留一个） |
| `{profile:"id", make_active:true}` | 设为该接口的当前配置档 |
| `{provider, model, profile?}` | 选模型；自动把声明它的配置档设为当前（`activate:true` 同时切接口） |
| `{max_parallel}` | 3 或 5，即时生效 |
| `{provider, activate:true}` | 只切接口 |

## 配置迁移

`config.json` 现在（v3）是「多个配置档」结构：

```json
{
  "version": 3,
  "provider": "gpt",
  "max_parallel": 3,
  "active_profile": { "gpt": "std", "nano": "nano" },
  "model": { "gpt": "gpt-image-2.6", "nano": "gemini-3.1-flash-image" },
  "profiles": [
    { "id": "std", "label": "2.6 标准", "api": "gpt",
      "base_url": "https://api.apinebula.org/v1", "api_key": "sk-...", "models": ["gpt-image-2.6"] },
    { "id": "real", "label": "2.6 真实版", "api": "gpt",
      "base_url": "https://api.apinebula.org/v1", "api_key": "sk-...", "models": ["gpt-image-2.6-flare", "gpt-image-2.6-sunburst"] },
    { "id": "nano", "label": "Nano Banana", "api": "nano",
      "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": "", "models": [] }
  ],
  "prices": { "gpt": {}, "nano": {} }
}
```

- 旧版 `{base_url, api_key, model}` 平铺配置（v1）→ 迁移为一个不限制模型的 `gpt` 配置档，模型名沿用原值
- 旧版 `{provider, gpt:{...}, nano:{...}}`（v2）→ 迁移为 `gpt` / `nano` 两个不限制模型的配置档，行为完全不变
- 迁移在内存中完成，新版首次启动时把结果写回磁盘
- `config.json` 在 `.gitignore` 里，不会进仓库

## 自己打包便携版

```bash
python tools/build_portable.py \
  --python-zip /path/to/python-3.12.8-embed-amd64.zip \
  --out dist
```

`python-*-embed-amd64.zip` 可从 python.org 或国内镜像（如
`https://mirrors.aliyun.com/python-release/windows/`）获取。脚本会组装 `runtime/ + app/ + 启动器` 并压成 zip。

## 常见问题

| 现象 | 原因 |
|---|---|
| 页面提示没有 API Key | 点右上角「设置」给对应配置档填 Key；看顶栏 `Key` 标签确认当前模型属于哪个配置档 |
| 提示「没有哪把 Key 声明了模型 X」 | 这个模型没写进任何配置档的可用模型。去「设置」编辑目标配置档，点「拉取该 Key 的模型列表」或手填模型名 |
| 提示「配置档「X」的可用模型里没有 Y」 | 当前选中的配置档不负责这个模型，在下拉里重新选一次模型即可 |
| 403 配置档「X」无权访问模型 Y | 网关没给这把 Key 开这个模型。换对应配置档，或重新拉取该 Key 的模型列表确认它到底开了哪些 |
| 400 参数不合法 | 2.6 只接受 `quality=low/high`、5 个预设尺寸、`background` 透明或不传；2.5 才认 `medium/xhigh/max` |
| 图片一直转圈 | 单张通常 20–45 秒，编辑更久；超 3 分钟检查网络能否访问网关 |
| 返回的 `url` 打不开 | 2.6 固定走 `url` 且已带浏览器 UA 下载；仍失败检查网络或换网关。2.5 及以下可改 `b64_json` |
| Nano 比例不对 | 网关不透传 `image_config`，用提示词写比例 |
| 想让 ComfyUI 用官方积分节点 | 那个节点走 Comfy 账号计费，不支持自带 Key，与本项目无关 |

## 许可

[MIT](LICENSE)
