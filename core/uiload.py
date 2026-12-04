"""界面加载层：把「页面从哪来」收拢到一处。

P0（2026-12-04）起，界面不再用 `html=<字符串>` 塞进窗口，而是由本进程起一个
**只监听 127.0.0.1** 的静态文件服务，窗口用 `url=` 打开。

为什么不用 `html=`：
- `CoreWebView2.NavigateToString` 有 1,572,864 字节（1.5 MiB）的硬上限，
  超限不报错、直接白屏，且 `evaluate_js` 会永久挂起；
- 该模式下 origin 是 `null`，`localStorage` 必然抛 SecurityError。

为什么不用 pywebview 自带的 `http_server=True`：
- 它的 `DEFAULT_HTTP_PORT = 42001` 是写死的，多开会撞端口；
- 它会额外注册 `POST /js_api/<uid>` 并带 `Access-Control-Allow-Origin: *`，
  等于把 RPC 暴露到 HTTP 上。这里只要静态文件。

设计约定（见架构文档 v1.1 §6）：
- 端口用 `bind(port=0)` 由内核分配，既无冲突也无竞态；
- 服务线程 daemon，随进程退出回收，不做「优雅关闭」；
- 环境变量 `RW_UI_DIR` / `RW_UI_ENTRY` 可覆盖界面来源，用于新旧界面对拍。
"""

from __future__ import annotations

import functools
import http.server
import os
import socketserver
import threading

from . import paths

HOST = "127.0.0.1"
DEFAULT_ENTRY = "index.html"


class _Handler(http.server.SimpleHTTPRequestHandler):
    """只发静态文件：禁目录列表、禁写方法、禁缓存、静默日志。"""

    def log_message(self, *args, **kwargs) -> None:  # noqa: D102 - 压掉访问日志
        pass

    def list_directory(self, path):  # noqa: D102 - 禁目录列表
        self.send_error(403, "Directory listing disabled")
        return None

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _reject(self) -> None:
        self.send_error(405, "Method Not Allowed")

    do_POST = do_PUT = do_DELETE = do_PATCH = _reject


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class UiServer:
    """一个只服务单个目录的静态文件服务。"""

    def __init__(self, root: str, entry: str = DEFAULT_ENTRY, port: int = 0) -> None:
        root = os.path.abspath(root)
        index = os.path.join(root, entry)
        if not os.path.isfile(index):
            raise FileNotFoundError(
                "界面文件不存在：%s\n"
                "  请在 web/ 下执行 `npm run build` 生成 ui/dist/，\n"
                "  或用环境变量 RW_UI_DIR / RW_UI_ENTRY 指向别的界面目录与入口。" % index
            )

        self.root = root
        self.entry = entry
        handler = functools.partial(_Handler, directory=root)
        # port=0 → 由内核原子分配，避免「随机→试绑→关掉→再绑」的竞态
        self._httpd = _Server((HOST, port), handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="rw-ui-server", daemon=True
        )
        self._thread.start()

    @property
    def url(self) -> str:
        return "http://%s:%d/%s" % (HOST, self.port, self.entry)

    def wait(self) -> None:
        """阻塞到服务停止（给 --serve 这类前台调试入口用）。"""
        self._thread.join()

    def stop(self) -> None:
        try:
            self._httpd.shutdown()
        finally:
            self._httpd.server_close()


def ui_dir() -> str:
    """界面根目录：默认构建产物 ui/dist，可用 RW_UI_DIR 覆盖。"""
    override = os.environ.get("RW_UI_DIR")
    return os.path.abspath(override) if override else paths.ui_dist()


def ui_entry() -> str:
    """界面入口文件名：默认 index.html，可用 RW_UI_ENTRY 覆盖。"""
    return os.environ.get("RW_UI_ENTRY") or DEFAULT_ENTRY


def entry_path() -> str:
    """入口文件的绝对路径（给只做静态分析、不开窗口的脚本用）。"""
    return os.path.join(ui_dir(), ui_entry())


def open_ui(title: str, *, root: str | None = None, entry: str | None = None, **window_kw):
    """起服务 + 开窗口。返回 (window, server)；server 由调用方按需 stop。

    调用方仍自己调 `webview.start()`。`js_api=` 等参数原样透传。
    """
    import webview

    server = UiServer(root or ui_dir(), entry or ui_entry())
    window = webview.create_window(title, url=server.url, **window_kw)
    return window, server
