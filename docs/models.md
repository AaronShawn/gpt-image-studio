# 模型与参数说明

这份文档解释**每个模型选项到底是什么**、**哪些参数真的会生效**、**同一族模型之间靠什么切换**，以及**多把 Key 是怎么分流的**。
界面左上角有两套接口，规则完全不同，先看这一张表：

| | GPT Image | Nano Banana |
|---|---|---|
| 接口 | OpenAI Images API：`/images/generations`、`/images/edits` | OpenAI 兼容的 Chat 接口：`/chat/completions`（`modalities: ["text","image"]`） |
| 模式 | 文生图 / 参考图编辑 两个页签 | 只有一个面板，参考图可选 |
| 参考图 | 编辑模式必填，走 `multipart` 的 `image` 字段 | 作为多模态消息一起发，可有可无 |
| 出图数量 | 一次请求一张（`n` 不传） | 一次请求一张，多张 = 多路并发 |
| 画幅 | `size` 参数 | 只能写进提示词 |
| 质量 / 背景 / 返回格式 | 有（按模型家族校验） | 没有这些参数 |
| 计费 | 按 token（网关折算成按次价） | 按次 |

---

## 一、GPT Image 2.6（主角）

### 1. 三个模型 ID，靠 `model` 字段切换

2.6 在 API 层面是三个独立的模型 ID，不是同一个模型的三档开关：

| 模型 ID | 定位 | 适合 | 参考价 | 常见归属 |
|---|---|---|---|---|
| `gpt-image-2.6` | 适配版标准入口（聚合） | 日常出图、试稿、批量 | ¥0.05/次 | 「2.6 标准」配置档的那把 Key |
| `gpt-image-2.6-flare` | 真实版 · 快档 | 快速出图、批量构图 | ¥0.03/次 | 「2.6 真实版」配置档的另一把 Key |
| `gpt-image-2.6-sunburst` | 真实版 · 质档，更慢 | 成品图、精修、多轮编辑 | ¥0.03/次 | 同上 |

**切换方式只有一个：改请求里的 `model` 字段。** 没有 `variant`、`tier` 之类的参数，
三个 ID 共用同一套参数白名单（见下）。

> **为什么我配了两把 Key？**
> 网关按 Key 的「分组」决定能访问哪些模型。一把 Key 可能只开了 `gpt-image-2.6`，
> 另一把只开了 `gpt-image-2.6-flare` / `gpt-image-2.6-sunburst`（反过来调会 403）。
> 工作台的做法是每把 Key 建一个「配置档」并声明它的可用模型，选模型时自动用对应那把 Key，
> 详见 [四、多把 Key：配置档与路由](#四多把-key配置档与路由)。

### 2. 严格白名单：只发真实存在的参数

2.6 家族对参数做**严格校验**：传白名单之外的值，客户端 / 服务端直接报错，不会静默改参数，
也不会把非法值发给网关吃一个看不懂的 400。

| 参数 | 可选值 | 默认 | 说明 |
|---|---|---|---|
| `size` | `auto`、`1024x1024`、`1920x1080`、`1536x1024`、`1024x1536` | `auto` | 只决定比例；界面下拉只列这 5 项，2.6 没有「自定义宽高」 |
| `quality` | `low`、`high` | `high` | 2.6 没有 `medium` / `auto` / `xhigh` / `max` |
| `background` | 不传（`null`）、`transparent` | 不传 | **2.6 没有 `opaque`**，要不透明就别选背景 |
| `response_format` | 只允许 `url` | `url` | 传别的值会被强制改回 `url`，`b64_json` 在 2.6 上不可用 |
| `input_fidelity` | `low`、`high` | `high` | 仅编辑模式发送；高 = 尽量不动原图，低 = 允许重画 |

其他固定行为：

- 所有请求自动带 **Chrome 浏览器 User-Agent**。网关前面的 Cloudflare 会用 `403 / error code 1010`
  拦掉 Python urllib 的默认 UA，不带就必挂
- 只发真实用到的字段：`moderation`、`user` 只有在调用方显式传入时才发送
- 返回的 `url` 由客户端自己下载（同样带浏览器 UA，失败自动重试），所以 CDN 校验 UA 也能拿到图

### 3. 质量档 `low` / `high` 差在哪

| `quality` | 行为 |
|---|---|
| `low` | 更少输出 token、更快更便宜，构图和文字容易崩，适合试比例、试构图 |
| `high` | 细节、小字、材质更稳（默认），定稿用 |

### 4. 尺寸：`size` 只决定比例

`size` 不是精确像素，2.6 的输出会量化到固定像素档位（约占 1.57 MP），不同计费分组上限不同。
判断真实尺寸请看图片文件本身，不要相信响应里的 `size` 回显。

### 5. 参考图编辑

- 最多 16 张，**顺序有意义**：第一张是主体，后面的是风格 / 服装 / 背景参考
- 走 `/images/edits`，`multipart/form-data`，字段名 `image`（重复出现）
- 每张参考图按输入 token 计费，图越多越贵
- `input_fidelity=high` 会尽量保留原图结构；想让它自由重画用 `low`

---

## 二、GPT Image 2.5 / 2 与通用网关（兼容保留）

旧模型没有被删掉，仍然走同一套界面与客户端，只是参数规则更宽松：

| 模型家族 | `quality` | `size` | `background` | `response_format` |
|---|---|---|---|---|
| `gpt-image-2.5*`、`gpt-image-2` | `low` / `medium` / `high` / `auto` / `xhigh` / `max` | `auto` 或任意 `宽x高`（界面可填自定义） | 不传 / `opaque` / `transparent` | `url` / `b64_json` |
| 其他未知模型 | `low` / `medium` / `high` / `auto` | `auto` 或任意 `宽x高` | 不传 / `opaque` / `transparent` | `url` / `b64_json` |

- 2.5 同样是**改 `model` 字段切换**：`gpt-image-2.5-flare`（快档）、`gpt-image-2.5-sunburst`（质档）。
  有些中转会把两个 2.5 合成一个 `gpt-image-2.5`，那列表里就只有一项（网关行为，不是软件没做）
- 界面只有 2.5 才出现 `xhigh` / `max`（且需真 2.5：模型名带 `-flare` / `-sunburst`，或网关列表里确实有这两个 ID；聚合版网关一般最高到 `high`）；2.6 传 `medium` / `xhigh` / `max` 会直接报「只支持 quality = …」
- 界面会按当前选中的模型自动切换参数面板：2.6 只显示 5 个尺寸预设和 `low/high`，2.5 及以下显示完整下拉（含自定义宽高、`opaque`、`b64_json`）
- 2.5 及以下的 `response_format` 默认也是 `url`（实测更快），需要时可在「返回格式」里切 `b64_json`

---

## 三、Nano Banana（Gemini 图像模型）

### 1. 它不是 Images API

Gemini 图像模型在这类网关上走的是 **Chat 接口**：

```
POST /v1/chat/completions
{ "model": "gemini-3.1-flash-image",
  "messages": [{"role":"user","content":[{"type":"text","text":"..."},
                                         {"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}]}],
  "modalities": ["text","image"] }
```

返回的图片藏在 `choices[0].message.content` 里，是一段 markdown：
`![image](data:image/jpeg;base64,...)`。工作台会自动把它抠出来、存成文件。

因为是对话式接口，**「文生图」和「参考图编辑」在这里是同一件事**：给不给参考图而已。
所以切到 Nano Banana 后没有两个页签，参考图区域一直可见（可选）。

### 2. 模型怎么选

Nano 的模型同样由对应配置档（默认 `nano`）声明的模型列表决定；首次填好 Key 后会自动拉取。
界面里每个模型名后面的 `¥x.xx/次` 是参考价（**仅展示**）。

| 模型 | 定位 | 内置参考价 | 什么时候用 |
|---|---|---|---|
| `gemini-nano-banana-2.1` | 均衡，第一代命名 | ¥0.18/次 | 日常文生图、风格图 |
| `gemini-3.1-flash-image` | 快、便宜 | ¥0.18/次 | 默认；批量、试稿 |
| `gemini-3.1-flash-image-preview` | 预览版，能力可能更新但会变 | ¥0.181/次 | 想尝鲜新特性 |
| `gemini-3-pro-image-preview` | 画质最高、最慢最贵 | ¥0.288/次 | 成品图、复杂编辑、文字排版 |

预览版（`-preview`）稳定性不如正式版，线上批次别用它。

### 3. 只有这几个参数是真的

| 界面控件 | 实际作用 |
|---|---|
| 提示词 | 唯一决定画面的输入；编辑时写清「改什么 + 保留什么」 |
| 参考图（可选） | 作为多模态内容一起发；第一张是主体，最多 14 张 |
| 画幅比例 | **不是参数**，见下 |
| 一次出几张 | 并行发 N 次请求，每张都单独计费 |

没有 `quality`、`background`、`response_format`、`input_fidelity` —— 传了也会被忽略。

### 4. 画幅比例靠提示词

Gemini 官方 API 有 `imageConfig.aspectRatio`，但**很多中转不透传**（实测某个网关里
`image_config`、`aspect_ratio`、`size` 三种写法都被丢掉了，输出恒为 1408×768）。
能稳定生效的只有提示词，所以工作台的做法是：

> 你选 `9:16`，提交时会在提示词末尾追加一句「画面比例 9:16，竖版构图，按此比例出图。」

实测同样一句「橘猫」：加「1:1 正方形」→ 输出 1024×1024；加「9:16 竖版」→ 输出 768×1376。
你在提示词里自己写清楚比例，效果一样，界面上的选择器只是省事。

### 5. 一次一张

Chat 接口一次只回一张图。想同时出 3 张，就是把同一个请求发 3 次（工作台的「一次出几张」），
按 3 次计费。并发上限 3 / 5 见左下角开关。

---

## 四、多把 Key：配置档与路由

### 1. 配置档是什么

**一把 Key = 一个配置档（profile）**，字段如下：

| 字段 | 说明 |
|---|---|
| `id` | 内部标识（小写字母 / 数字 / `-` `_`），接口里用它引用配置档 |
| `label` | 显示名，随便起，例如「2.6 标准」「2.6 真实版」 |
| `api` | 属于哪套接口：`gpt` 或 `nano` |
| `base_url` | 该 Key 对应的网关地址（到 `/v1` 为止） |
| `api_key` | 这把 Key 的密钥，**只在服务端**，页面只拿得到 `has_key` 和打码值 `key_masked` |
| `models` | 可用模型列表；**留空 = 不限制**，匹配不到归属时它可以兜底 |

全新安装自带三个配置档：

| id | 名称 | 默认模型列表 |
|---|---|---|
| `std` | 2.6 标准 | `gpt-image-2.6` |
| `real` | 2.6 真实版 | `gpt-image-2.6-flare`、`gpt-image-2.6-sunburst` |
| `nano` | Nano Banana | 空（填 Key 后自动拉取） |

### 2. 路由规则

界面的模型下拉是**当前接口所有配置档模型的并集**（同一个模型只列一次，标注归属哪个配置档）。
提交任务时前端带上 `provider`、`model` 和选中的 `profile`，服务端这样决定用哪把 Key：

1. **传了 `profile`**：用这个配置档；如果它声明了模型列表且里面没有这个模型 → 直接报错（防止拿错 Key 去撞 403）
2. **没传 `profile`**：用第一个把该模型写进 `models` 的配置档
3. **没有配置档声明这个模型**：若存在 `models` 为空的配置档（不限制），用它兜底
4. **仍找不到**：报错，并列出每个配置档实际声明了哪些模型

选中某个模型后，该模型归属的配置档会成为当前配置档；顶栏 `Key xxx` 标签始终显示当前用的是哪一把，
鼠标悬停可以看到它声明的可用模型。网关返回 403 时，报错会翻译成
「配置档「2.6 真实版」无权访问模型 gpt-image-2.6（HTTP 403）…」，直接点出是哪把 Key 没权限。

### 3. `config.json`（v3）

```json
{
  "version": 3,
  "provider": "gpt",
  "max_parallel": 3,
  "active_profile": { "gpt": "std", "nano": "nano" },
  "model": { "gpt": "gpt-image-2.6", "nano": "gemini-3.1-flash-image" },
  "profiles": [
    { "id": "std",  "label": "2.6 标准",  "api": "gpt",
      "base_url": "https://api.apinebula.org/v1", "api_key": "sk-...",
      "models": ["gpt-image-2.6"] },
    { "id": "real", "label": "2.6 真实版", "api": "gpt",
      "base_url": "https://api.apinebula.org/v1", "api_key": "sk-...",
      "models": ["gpt-image-2.6-flare", "gpt-image-2.6-sunburst"] },
    { "id": "nano", "label": "Nano Banana", "api": "nano",
      "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": "",
      "models": [] }
  ],
  "prices": {
    "gpt":  { "gpt-image-2.6": 0.05 },
    "nano": { "gemini-3.1-flash-image": 0.2 }
  }
}
```

- 这个文件在 `.gitignore` 里，不会进仓库；界面里改配置、拉模型会自动写回
- 旧版 `{base_url, api_key, model}` 平铺配置（v1）→ 迁移为 `gpt` 配置档（`models` 为空 = 不限制，模型名沿用原值）
- 旧版 `{provider, gpt:{...}, nano:{...}}`（v2）→ 迁移为 `gpt` / `nano` 两个不限制模型的配置档，行为完全不变
- 迁移在内存中完成，新版首次启动时把结果写回磁盘
- 启动时若设置了环境变量 `APINEBULA_API_KEY` 且没有任何 `gpt` 配置档有 Key，会用它填当前 `gpt` 配置档

---

## 五、价格是怎么来的、怎么改

界面上的 `¥x.xx/次` 只是**展示和估算**，不参与计费 —— 实际扣费由服务商决定。

价格有三个来源，从高到低覆盖：

1. **你自己填的**（存在 `config.json` 的 `prices.<provider>` 里）
2. 程序内置的默认表（`studio/server.py` 顶部的 `PRICES_CNY`）：
   `gpt-image-2.6` ¥0.05、`gpt-image-2.6-flare` / `gpt-image-2.6-sunburst` ¥0.03，以及几个常见 Gemini 图像模型的参考价
3. 都没有 → 显示「未设」，不显示价格

### 在界面里改

模型下拉 → 底部 **「价格…」**（或 设置 → 「模型价格…」）：

- 列表就是当前接口所有配置档能选的模型，每个模型一个输入框，单位「元/次」
- 下面小字会标 `内置 ¥0.18/次` / `已自定义`
- 留空 = 清掉自定义价格（回到内置默认，没有内置就显示未设）
- 保存后立刻生效：模型下拉、提交按钮旁的「约 ¥x」、队列和历史里的价格都用新值

### 模型下架了怎么办

**拉取模型列表时会自动对账**：当这个接口下**所有配置档都声明了模型列表**（没有「不限制」的配置档）时，
凡是既不在任何配置档可用模型里的自定义价格会被自动删除，并返回 `dropped_prices` 提示清理了哪些。

两种情况下不清理，避免误删：

- 该接口下还有任一配置档 `models` 为空（可用模型未知，无法判断哪些算下架）
- 网关抽风返回空列表（不会把你填的价格全抹掉）

### 新模型加进来了

新模型第一次出现在列表里就是「未设价格」，填一次即可。内置表里有的（比如
`gemini-3.1-flash-image`、`gpt-image-2.6*`）会先显示内置值，你觉得不对再覆盖。

---

## 六、常见报错

| 现象 | 原因 / 处理 |
|---|---|
| `配置档「X」的可用模型里没有 Y` | 当前选中的配置档不负责这个模型。在下拉里重新选模型，或编辑该配置档把 Y 加进可用模型 |
| `没有哪把 Key 声明了模型 Y` | 任何配置档都没声明 Y 且没有不限制的配置档。去「设置」给对应 Key「拉取该 Key 的模型列表」或手填模型名 |
| `403 配置档「X」无权访问模型 Y` | 网关没给这把 Key 开这个模型（常见于拿标准 Key 调 `-flare` / `-sunburst`，或反过来）。换归属正确的配置档，或重新拉取该 Key 的模型列表 |
| `gpt-image-2.6 只支持 quality = low / high` | 2.6 没有 `medium` / `xhigh` / `max`。改用 2.5 模型或换成 `low/high` |
| `gpt-image-2.6 只支持 background = 默认 / transparent` | 2.6 没有 `opaque`，不透明就不选背景 |
| `gpt-image-2.6 只支持 size = …` | 2.6 只认 5 个预设尺寸，不能自定义宽高 |
| `400 不合法的quality` | 用了 `xhigh` / `max` 但模型不是 2.5，或网关只支持到 `high` |
| 选了 2048 还是 1254×1254 | 网关是 1K 分组，换分组或换网关 |
| Nano 出来的比例不对 | 网关忽略了 `image_config`，用提示词写比例 |
| Nano 返回 200 但没有图 | 模型只回了文字。看 `outputs/*.json` 里的 `note`，或重试一次 |
| 返回的 `url` 打不开（403） | 部分 CDN 校验 UA，工作台下载时已带浏览器 UA；2.6 固定走 `url`，仍失败检查网络或换网关；2.5 及以下可改 `b64_json` |
