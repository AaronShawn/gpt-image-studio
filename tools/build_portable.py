"""Build a self-contained Windows portable package.

    python tools/build_portable.py --python-zip python-3.12.8-embed-amd64.zip
    python tools/build_portable.py --python-zip py.zip --out dist --name MyStudio

Produces:
    <out>/<name>/runtime/       embedded CPython (extracted from the zip)
    <out>/<name>/app/           studio + core + config template + outputs/
    <out>/<name>/launch.bat     double-click launcher
    <out>/<name>/README.txt     quick start in Chinese
    <out>/<name>-win64.zip      the whole thing, ready to ship

The Windows embeddable distribution can be fetched from python.org or a mirror:
    https://mirrors.aliyun.com/python-release/windows/
"""

import argparse
import os
import shutil
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LAUNCHER = r"""@echo off
setlocal
cd /d "%~dp0"
title {title} - keep this window open

if not exist "runtime\python.exe" (
  echo [ERROR] runtime\python.exe not found. Unzip the whole package again.
  pause
  exit /b 1
)
if not exist "app\studio\server.py" (
  echo [ERROR] app\studio\server.py not found. Unzip the whole package again.
  pause
  exit /b 1
)

echo.
echo  ====================================================
echo    {title}
echo    Browser will open automatically.
echo    Keep this window open while you work.
echo  ====================================================
echo.

"runtime\python.exe" -u "app\studio\server.py" --port 8756 --open

echo.
echo Service stopped.
pause
"""

README = """{title}
====================================================

【三步上手】
1. 双击 launch.bat，会弹出一个命令行窗口，用的时候别关它
2. 浏览器自动打开工作台；没自动开就手动访问窗口里显示的地址
3. 点右上角「设置」，会看到三个预置配置档：
     「2.6 标准」    模型 gpt-image-2.6（适配版标准入口）
     「2.6 真实版」  模型 gpt-image-2.6-flare / gpt-image-2.6-sunburst（真实版两个型号）
     「Nano Banana」 Gemini 图像模型
   给哪个配置档用就填它的接口地址（默认 https://api.apinebula.org/v1）和 API Key，
   点「拉取该 Key 的模型列表」会自动把该网关可用的模型写进这个配置档。
   保存后就能生图：写提示词，Ctrl+Enter。

【多把 Key / 配置档】
- 每把 Key 是一个「配置档」：名称 + 地址 + Key + 可用模型
- 选模型时按模型名自动用声明它的那个配置档的 Key，顶栏 Key 标签显示当前用的是哪一把
- 一把 Key 跑 gpt-image-2.6、另一把 Key 跑 gpt-image-2.6-flare / sunburst，互不干扰
- 每把 Key 能访问的模型由网关分组决定；拉取模型列表会把结果存进对应配置档
- 同一接口至少保留一个配置档；左上角「GPT Image / Nano Banana」切换两套接口

【2.6 参数（严格白名单）】
- 尺寸 size：auto / 1024x1024 / 1920x1080 / 1536x1024 / 1024x1536（只决定比例）
- 质量 quality：low / high
- 背景 background：不传 或 transparent
- 返回格式固定 url；编辑保真度 input_fidelity：low / high
- 2.5 / gpt-image-2 等旧模型仍兼容（quality 支持 medium / xhigh / max，size 可自定义）
- 详细的模型差异与参数说明见 app\\docs\\models.md

【说明】
- 整个文件夹可以随意移动、拷到 U 盘、换电脑用，目标机不需要装 Python
- 模型下拉是当前接口所有配置档模型的并集，有价格的会显示 ¥x.xx/次
- 图片拖进窗口任意位置即可当参考图，文生图模式下会自动切到「参考图编辑」
- 画布右边是最近 10 张，点一下来回对比；底部历史（最近 60 张）默认折叠
- 「一次出几张」默认最多 3 张；勾上左下「允许 5 张并发」才放开到 5 张（即时生效）
- 生成期间可以继续改参数提交，新任务进队列，不会打断前面的
- 提交按钮会变成「提交中…」再变成「✓ 已提交」；误点两次也只会算一单
- 图片存在 app\\outputs\\，同名 .json 记录了提示词、配置档和参数
- 密钥只写在 app\\config.json，仅本机服务端读取，页面只显示打码值
- 端口被占用会自动顺延，看窗口里打印的地址即可

【目录】
  runtime\\        内置 Python 运行时（别删）
  app\\studio\\     工作台服务与页面
  app\\core\\       接口客户端（可单独拿去用）
  app\\docs\\       模型与参数说明
  app\\outputs\\    生成结果

【许可】MIT
"""


def copy_app(dst):
    app = os.path.join(dst, "app")
    os.makedirs(os.path.join(app, "studio"))
    os.makedirs(os.path.join(app, "core"))
    os.makedirs(os.path.join(app, "outputs"))
    os.makedirs(os.path.join(app, "docs"), exist_ok=True)
    for name in ("server.py", "index.html"):
        shutil.copy(os.path.join(ROOT, "studio", name), os.path.join(app, "studio", name))
    shutil.copy(os.path.join(ROOT, "core", "image_api.py"), os.path.join(app, "core", "image_api.py"))
    models_doc = os.path.join(ROOT, "docs", "models.md")
    if os.path.isfile(models_doc):
        shutil.copy(models_doc, os.path.join(app, "docs", "models.md"))
    with open(os.path.join(app, "outputs", "README.txt"), "w", encoding="utf-8") as f:
        f.write("生成的图片保存在这里。\n")
    # 不在包里放任何 config.json：首次运行由设置面板生成
    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--python-zip", required=True, help="python-*-embed-amd64.zip")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--name", default="gpt-image-studio")
    ap.add_argument("--title", default="GPT Image Studio")
    args = ap.parse_args()

    dist = os.path.join(ROOT, args.out)
    pkg = os.path.join(dist, args.name)
    if os.path.isdir(pkg):
        shutil.rmtree(pkg)
    os.makedirs(pkg)

    with zipfile.ZipFile(args.python_zip) as z:
        z.extractall(os.path.join(pkg, "runtime"))
    print("runtime  ->", len(os.listdir(os.path.join(pkg, "runtime"))), "files")

    copy_app(pkg)
    print("app      -> ok")

    with open(os.path.join(pkg, "launch.bat"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(LAUNCHER.format(title=args.title))
    with open(os.path.join(pkg, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(README.format(title=args.title))

    zip_path = os.path.join(dist, "%s-win64.zip" % args.name)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(pkg):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.join(args.name, os.path.relpath(full, pkg)))
    print("package  ->", zip_path, round(os.path.getsize(zip_path) / 1024 / 1024, 2), "MB")


if __name__ == "__main__":
    main()
