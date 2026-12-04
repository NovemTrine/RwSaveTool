"""RwSaveTool · 雨世界存档分析器（桌面版）入口。"""

from __future__ import annotations

import argparse
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from core import __version__, uiload  # type: ignore
    from core.bridge import Api  # type: ignore
else:  # pragma: no cover
    from .core import __version__, uiload
    from .core.bridge import Api

APP_TITLE = "雨世界存档分析器 · RwSaveTool v%s" % __version__

# 窗口外观参数：桌面壳与浏览器兜底共用，改一处即可
WINDOW_KW = {
    "width": 1480,
    "height": 1040,
    "min_size": (1120, 720),
    "text_select": True,
    "confirm_close": False,
}


def run_desktop(debug: bool = False, url: str = "") -> int:
    try:
        import webview  # noqa: F401
    except Exception as exc:  # pywebview 缺失 → 退化为浏览器窗口模式
        print(f"[提示] 桌面壳不可用（{exc}），改用浏览器应用窗口模式。")
        return run_browser_fallback(url=url)

    import webview

    api = Api()
    server = None
    if url:
        # --url：直接连外部页面（例如 Vite dev server，用于前端热更新调试）
        window = webview.create_window(APP_TITLE, url=url, js_api=api, **WINDOW_KW)
    else:
        window, server = uiload.open_ui(APP_TITLE, js_api=api, **WINDOW_KW)
    api.attach(window)
    try:
        webview.start(debug=debug, private_mode=False)
    finally:
        if server is not None:
            server.stop()
    return 0


def _find_edge() -> str | None:
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    return next((p for p in candidates if p and os.path.isfile(p)), None)


def run_browser_fallback(url: str = "") -> int:
    """没有 WebView2 / pywebview 时，用 Edge 的 --app 窗口打开（无地址栏）。

    注意：静态服务必须活到 Edge 退出，否则窗口一打开服务就断了。
    """
    import subprocess

    server = None
    target = url
    if not target:
        server = uiload.UiServer(uiload.ui_dir(), uiload.ui_entry())
        target = server.url

    try:
        edge = _find_edge()
        if not edge:
            print(f"[错误] 未找到 Microsoft Edge，请手动打开：{target}")
            return 2
        print("[提示] 浏览器窗口模式：模组导入等原生能力不可用。")
        print(f"[提示] 界面地址：{target}")
        proc = subprocess.Popen([edge, f"--app={target}", "--window-size=1480,1040"])  # noqa: S603
        try:
            proc.wait()
        except KeyboardInterrupt:
            pass
    finally:
        if server is not None:
            server.stop()
    return 0


def run_static_server() -> int:
    """调试用：把界面目录挂在固定端口上，方便浏览器/别的工具打开。"""
    server = uiload.UiServer(uiload.ui_dir(), uiload.ui_entry(), port=8777)
    print(f"界面地址：{server.url}  （Ctrl+C 结束）")
    try:
        server.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="雨世界存档分析器（桌面版）")
    parser.add_argument("--debug", action="store_true", help="打开开发者工具")
    parser.add_argument("--browser", action="store_true", help="强制使用浏览器应用窗口模式")
    parser.add_argument("--serve", action="store_true", help="只启动本地静态服务（调试用）")
    parser.add_argument("--url", default="", help="直接加载指定地址（开发用，如 Vite dev server）")
    args = parser.parse_args(argv)

    if args.serve:
        return run_static_server()
    if args.browser:
        return run_browser_fallback(url=args.url)
    return run_desktop(debug=args.debug, url=args.url)


if __name__ == "__main__":
    raise SystemExit(main())
