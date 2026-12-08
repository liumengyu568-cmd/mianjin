"""把前端 Agent 交付的单文件 HTML 导入项目（每次拿到新版本都重新跑一次）。

python scripts/import_frontend.py "/path/to/mianjin-complete.html"

做三件事：
1. 拆素材：asset-data 里的图片、CSS 里的字体等 base64 内嵌资源 → web/assets/，页面里换成 /fe-assets/ 链接
   （36MB 的单文件变成约 70KB 的页面 + 可缓存的素材）。
2. 留数据占位：<script id="content-data"> 的内容换成占位符，由后端在每次请求时注入库里的真实面经；
   原文件自带的演示数据另存为 web/frontend-demo-content.json，其中的公司插图裁剪参数（artCrops）作为公司目录的展示配置。
3. 打最少的补丁（字符串精确替换，对不上就报错，不静默跳过）：
   - 素材可以是普通链接，不必是 data URI；
   - 帖子画廊和大图查看优先显示后端给的真实原帖图片（post.images）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ASSETS = WEB / "assets"
PLACEHOLDER = "__MIANJIN_CONTENT_JSON__"
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg",
       "font/ttf": "ttf", "font/woff2": "woff2", "font/woff": "woff", "font/otf": "otf"}

PATCHES = [
    ("素材支持普通链接",
     "for(const [key,uri] of Object.entries(assets)){const [head,encoded]=uri.split(',');",
     "for(const [key,uri] of Object.entries(assets)){if(!String(uri).startsWith('data:')){urls[key]=uri;continue;}"
     "const [head,encoded]=uri.split(',');"),
    ("后端原帖图片：取图函数",
     "const keyFor=(c,p)=>c.id+'/'+p.id;",
     "const keyFor=(c,p)=>c.id+'/'+p.id;"
     "const serverImages=key=>{const p=activePosts.find(p=>keyFor(activeCompany,p)===key);"
     "return (p&&Array.isArray(p.images))?p.images.map((u,i)=>({url:u,name:'原帖图 '+(i+1)})):[];};"),
    ("后端原帖图片：画廊",
     "const files=galleryFiles.get(key)||[];",
     "const files=galleryFiles.get(key)||serverImages(key);"),
    ("后端原帖图片：大图查看",
     "const files=galleryFiles.get(lightKey)||[];",
     "const files=galleryFiles.get(lightKey)||serverImages(lightKey);"),
]


def save_asset(mime: str, b64: str, name_hint: str | None = None) -> str:
    raw = base64.b64decode(b64)
    ext = EXT.get(mime, "bin")
    name = f"{name_hint}.{ext}" if name_hint else f"{hashlib.md5(raw).hexdigest()[:10]}.{ext}"
    (ASSETS / name).write_bytes(raw)
    return f"/fe-assets/{name}"


def main(src_path: str) -> None:
    html = Path(src_path).read_text(encoding="utf-8")
    ASSETS.mkdir(parents=True, exist_ok=True)
    report = []

    # 1a. asset-data：按键名保存，便于辨认
    m = re.search(r'(<script id="asset-data" type="application/json">)(.*?)(</script>)', html, re.S)
    if not m:
        sys.exit("找不到 <script id=\"asset-data\">，前端结构变了，请检查")
    assets = json.loads(m.group(2))
    for key, uri in assets.items():
        mm = re.match(r"data:([^;]+);base64,(.*)", uri, re.S)
        if mm:
            assets[key] = save_asset(mm.group(1), mm.group(2), re.sub(r"[^a-z0-9_-]", "-", key.lower()))
    (WEB / "frontend-assets.json").write_text(json.dumps(assets, ensure_ascii=False, indent=1), encoding="utf-8")
    html = html[:m.start(2)] + "__MIANJIN_ASSETS_JSON__" + html[m.end(2):]
    report.append(f"素材 {len(assets)} 个 → web/assets/（素材表 web/frontend-assets.json，由后端注入，可加入关注公司的插图）")

    # 1b. 其余内嵌资源（CSS 字体等）
    n_other = 0

    def repl(mm):
        nonlocal n_other
        n_other += 1
        return save_asset(mm.group(1), mm.group(2))
    html = re.sub(r"data:([a-z]+/[a-z0-9+.-]+);base64,([A-Za-z0-9+/=]{200,})", repl, html)
    report.append(f"其他内嵌资源 {n_other} 个（字体等）")

    # 2. 数据占位
    m = re.search(r'(<script id="content-data" type="application/json">)(.*?)(</script>)', html, re.S)
    if not m:
        sys.exit("找不到 <script id=\"content-data\">，前端结构变了，请检查")
    demo = json.loads(m.group(2))
    (WEB / "frontend-demo-content.json").write_text(json.dumps(demo, ensure_ascii=False, indent=1), encoding="utf-8")
    html = html[:m.start(2)] + PLACEHOLDER + html[m.end(2):]
    report.append(f"演示数据另存（{len(demo.get('companies', []))} 家公司的插图配置）")

    # 3. 补丁
    for name, old, new in PATCHES:
        if html.count(old) != 1:
            sys.exit(f"补丁「{name}」对不上（找到 {html.count(old)} 处），前端代码变了，请更新 scripts/import_frontend.py")
        html = html.replace(old, new)
        report.append(f"补丁：{name}")

    # 果酱页有独立桥接路由，主路由不把它重定向到首页。
    html = html.replace("function route(){", "function route(){if(location.hash==='#jam'||location.hash.startsWith('#jam/')){track=null;document.getElementById('home').hidden=true;document.getElementById('magazine').hidden=true;document.body.classList.remove('reader-mode');return;}", 1)

    # 4. 追加样式：后端给的题目原文可能含换行（OCR 多行题），保留换行显示
    extra = ("<style id=\"mianjin-bridge\">.question-list p,.prose p,.editorial-section p"
             "{white-space:pre-line}</style>")
    if "</head>" not in html:
        sys.exit("找不到 </head>，无法追加样式")
    html = html.replace("</head>", extra + "</head>", 1)
    report.append("样式：题目原文保留换行")

    # 5. 桥接脚本（我们维护，不随前端版本覆盖）：添加关注公司、烤制状态
    if "</body>" not in html:
        sys.exit("找不到 </body>，无法挂桥接脚本")
    html = html.replace("</body>", '<link rel="stylesheet" href="/bridge/follow.css">'
                        '<script src="/bridge/follow.js"></script>'
                        '<link rel="stylesheet" href="/bridge/notes.css">'
                        '<script src="/bridge/notes.js"></script>'
                        '<link rel="stylesheet" href="/bridge/remove.css">'
                        '<script src="/bridge/remove.js"></script>'
                        '<link rel="stylesheet" href="/bridge/ask.css">'
                        '<script src="/bridge/ask.js"></script>'
                        '<link rel="stylesheet" href="/bridge/jam.css">'
                        '<script src="/bridge/jam.js"></script></body>', 1)
    report.append("桥接：/bridge/follow.js（添加关注公司）、/bridge/notes.js（划线笔记与烘焙笔记本）、/bridge/remove.js（删除面经）")

    (WEB / "index.template.html").write_text(html, encoding="utf-8")
    (WEB / "SOURCE.txt").write_text(f"导入自：{Path(src_path).name}\n大小：{Path(src_path).stat().st_size} 字节\n"
                                    f"md5：{hashlib.md5(Path(src_path).read_bytes()).hexdigest()}\n", encoding="utf-8")
    print("\n".join(report))
    print(f"页面模板：web/index.template.html（{len(html) // 1024} KB）")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
