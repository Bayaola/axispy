from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
import json
import os
import re
import shutil
import platform
import shlex
import struct
import subprocess
import sys
import threading
import time
import zlib
from core.logger import get_logger


def _to_native_path(path: str) -> str:
    """Convert a stored portable path to native OS separators."""
    if not path:
        return path
    return os.path.normpath(path.replace("\\", "/"))


def _resolve_project_asset(stored_path: str, project_path: str) -> str:
    """Resolve an asset path that may have been saved on a different platform."""
    if not stored_path:
        return ""
    normalized = stored_path.replace("\\", "/")
    # Direct match (native absolute or already correct relative)
    if os.path.isfile(normalized):
        return normalized
    relative = os.path.join(project_path, normalized)
    if os.path.isfile(relative):
        return relative
    # Strip a Windows drive-letter prefix (e.g. "D:/") that is meaningless on Linux/macOS
    stripped = re.sub(r'^[A-Za-z]:/', '', normalized).lstrip('/')
    # Try progressively shorter suffixes against the project directory
    parts = stripped.split('/')
    for i in range(len(parts)):
        candidate = os.path.join(project_path, *parts[i:])
        if os.path.isfile(candidate):
            return candidate
    return ""


class ExportCancelled(Exception):
    """Raised when the user cancels an in-progress export."""


# Shared project-payload filtering for every exporter.  Keeps VCS/venv/cache
# dirs, editor temp scenes, and source-art files out of shipped packages.
_PAYLOAD_IGNORE_DIRS = {
    "__pycache__", ".axispy", ".git", ".github", ".gitlab", ".svn",
    ".hg", ".venv", "venv", "env",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ai_cache",
    ".vscode", ".idea", "dist", "build", ".axispy_build",
}
_PAYLOAD_IGNORE_NAMES = {
    "temp_scene", "temp_scene.scn", "temp_scene_runcheck", "temp_scene_runcheck.scn",
}
_PAYLOAD_IGNORE_EXTS = {
    ".psd", ".xcf", ".blend", ".blend1", ".aseprite", ".ase",
    ".kra", ".clip", ".piskel",
}
# Media a dedicated server never loads (headless: no renderer/audio output).
_SERVER_STRIP_EXTS = {
    ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tga", ".svg",
    ".wav", ".mp3", ".ogg", ".flac", ".aif", ".aiff",
    ".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply", ".dae",
}


def _payload_ignore(output_root: str,
                    extra_dirs=(), extra_names=(), extra_exts=(),
                    strip_exts=()):
    """Build a shutil.copytree ignore callback with the shared payload rules."""
    dirs = _PAYLOAD_IGNORE_DIRS | set(extra_dirs)
    names = _PAYLOAD_IGNORE_NAMES | set(extra_names)
    exts = _PAYLOAD_IGNORE_EXTS | set(extra_exts) | set(strip_exts)
    output_root = os.path.abspath(output_root)

    def ignore_names(current_dir: str, dir_names: list[str]):
        ignored = []
        for name in dir_names:
            child_path = os.path.abspath(os.path.join(current_dir, name))
            try:
                if os.path.commonpath([output_root, child_path]) == child_path:
                    ignored.append(name)
                    continue
            except ValueError:
                pass
            if name in dirs or name in names:
                ignored.append(name)
                continue
            if os.path.splitext(name)[1].lower() in exts:
                ignored.append(name)
        return ignored

    return ignore_names


@dataclass
class BuildContext:
    project_path: str
    output_path: str
    platform: str
    build_mode: str = "release"
    logger: any = None
    metadata: dict = field(default_factory=dict)
    cancelled: threading.Event = field(default_factory=threading.Event)


class WebTemplatePart:
    """A named contribution to the web page template from a plugin."""
    __slots__ = ("plugin_name", "section", "content", "priority")

    def __init__(self, plugin_name: str, section: str, content: str, priority: int = 100):
        self.plugin_name = plugin_name
        self.section = section      # e.g. "head_styles", "head_scripts", "body_top", "body_bottom", "config_overrides"
        self.content = content
        self.priority = priority    # lower = earlier in output


class WebTemplateRegistry:
    """
    Central registry that plugins use to contribute template customizations.
    Multiple plugins can each add parts to named sections; the final template
    is assembled by merging all contributions sorted by priority.

    Supported sections:
        head_styles      – CSS injected inside <style> in <head>
        head_scripts     – <script> blocks injected in <head>
        body_top         – HTML inserted at the top of <body>
        body_bottom      – HTML / <script> inserted at the bottom of <body>
        config_overrides – JavaScript object literals merged into the config block
        meta_tags        – extra <meta> tags in <head>
    """
    _instance: "WebTemplateRegistry | None" = None
    VALID_SECTIONS = {"head_styles", "head_scripts", "body_top", "body_bottom",
                      "config_overrides", "meta_tags"}

    def __init__(self):
        self._parts: list[WebTemplatePart] = []

    @classmethod
    def instance(cls) -> "WebTemplateRegistry":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls):
        cls._instance = None

    # ── Plugin API ───────────────────────────────────────────────────

    def register(self, plugin_name: str, section: str, content: str, priority: int = 100):
        if section not in self.VALID_SECTIONS:
            raise ValueError(f"Unknown template section '{section}'. Valid: {sorted(self.VALID_SECTIONS)}")
        self._parts.append(WebTemplatePart(plugin_name, section, content, priority))

    def unregister(self, plugin_name: str):
        self._parts = [p for p in self._parts if p.plugin_name != plugin_name]

    def clear(self):
        self._parts.clear()

    # ── Assembly ─────────────────────────────────────────────────────

    def get_section(self, section: str) -> str:
        parts = sorted(
            [p for p in self._parts if p.section == section],
            key=lambda p: p.priority
        )
        return "\n".join(p.content for p in parts if p.content.strip())

    def has_contributions(self) -> bool:
        return len(self._parts) > 0

    def build_template(self, project_config: dict, logo_url: str = None, bg_image_url: str = None) -> str:
        """
        Assemble the legacy web template HTML from a base skeleton
        plus all registered plugin contributions.
        Returns the complete HTML string.
        """
        designer = project_config.get("pygbag_designer", {})
        bg_color = designer.get("background_color", "#222222")
        text_color = designer.get("text_color", "#cccccc")
        accent_color = designer.get("accent_color", "#4fc3f7")
        loading_text = designer.get("loading_text", "Loading, please wait ...")
        show_progress = designer.get("show_progress_bar", True)
        # Use provided URLs or fall back to config values
        logo_url = logo_url if logo_url is not None else designer.get("logo_url", "")
        bg_image_url = bg_image_url if bg_image_url is not None else designer.get("background_image_url", "")
        font_family = designer.get("font_family", "Arial, Helvetica, sans-serif")
        layout = designer.get("layout", "centered")

        res_cfg = project_config.get("resolution", {})
        disp_cfg = project_config.get("display", {})
        win_cfg = disp_cfg.get("window", {})
        fb_w = int(win_cfg.get("width", res_cfg.get("width", 1280)))
        fb_h = int(win_cfg.get("height", res_cfg.get("height", 720)))
        fb_ar = round(fb_w / fb_h, 3) if fb_h > 0 else 1.77

        # Layout-dependent overlay alignment
        if layout == "top-left":
            overlay_align = "align-items: flex-start; justify-content: flex-start; padding: 40px;"
        elif layout == "bottom-center":
            overlay_align = "align-items: center; justify-content: flex-end; padding-bottom: 60px;"
        else:
            overlay_align = "align-items: center; justify-content: center;"

        bg_image_css = ""
        if bg_image_url:
            bg_image_css = f"background-image: url('{bg_image_url}'); background-size: cover; background-position: center;"

        # ── Base styles ──────────────────────────────────────────────
        base_styles = f"""
        body {{ font-family: {font_family}; margin: 0; padding: 0; background-color: {bg_color}; overflow: hidden; }}
        #status {{ display: inline-block; vertical-align: top; margin-top: 20px; margin-left: 30px; font-weight: bold; color: {text_color}; }}
        #progress {{ height: 20px; width: 300px; accent-color: {accent_color}; }}
        #infobox {{ position: fixed; background: {accent_color}; color: #fff; font-weight: bold; padding: 12px 24px; border-radius: 6px; z-index: 999999; }}
        div.emscripten {{ text-align: center; }}
        canvas.emscripten {{ border: 0px none; background-color: transparent; width: 100%; height: 100%; z-index: 5; padding: 0; margin: 0 auto; position: absolute; top: 0; bottom: 0; left: 0; right: 0; image-rendering: pixelated; image-rendering: crisp-edges; will-change: contents; }}
        #loading-overlay {{ position: fixed; top: 0; left: 0; width: 100%; height: 100%; display: flex; flex-direction: column; {overlay_align} z-index: 10; background: {bg_color}; {bg_image_css} }}
        #loading-overlay .logo {{ max-width: 200px; max-height: 200px; margin-bottom: 20px; }}
        #loading-overlay .loading-text {{ color: {text_color}; font-size: 18px; margin-bottom: 12px; }}
        #loading-overlay .progress-bar-container {{ width: 320px; height: 22px; background: rgba(255,255,255,0.1); border-radius: 11px; overflow: hidden; }}
        #loading-overlay .progress-bar-fill {{ height: 100%; width: 0%; background: {accent_color}; border-radius: 11px; transition: width 0.3s; }}
        """

        plugin_styles = self.get_section("head_styles")
        plugin_meta = self.get_section("meta_tags")
        plugin_head_scripts = self.get_section("head_scripts")
        plugin_body_top = self.get_section("body_top")
        plugin_body_bottom = self.get_section("body_bottom")
        plugin_config_overrides = self.get_section("config_overrides")

        # Build logo HTML
        logo_html = ""
        if logo_url:
            logo_html = f'<img class="logo" src="{logo_url}" alt="logo">'

        progress_html = ""
        if show_progress:
            progress_html = '<div class="progress-bar-container"><div class="progress-bar-fill" id="loading-bar"></div></div>'

        # ── Assemble template ────────────────────────────────────────
        template = (
            '<html lang="en-us">'
            '<script src="{{cookiecutter.cdn}}pythons.js" type=module id="site" '
            'data-python="python{{cookiecutter.PYBUILD}}" data-LINES=42 data-COLUMNS=132 '
            'data-os="vtx,snd,gui" async defer>#<!--\n'
            '\n'
            'print("""\n'
            'Loading {{cookiecutter.title}} from {{cookiecutter.archive}}.apk\n'
            '    Pygbag Version : {{cookiecutter.version}}\n'
            '    Template Version : 0.9.3\n'
            '    Python  : {{cookiecutter.PYBUILD}}\n'
            '    CDN URL : {{cookiecutter.cdn}}\n'
            '    Screen  : {{cookiecutter.width}}x{{cookiecutter.height}}\n'
            '    Title   : {{cookiecutter.title}}\n'
            '    Folder  : {{cookiecutter.directory}}\n'
            '    Authors : {{cookiecutter.authors}}\n'
            '    SPDX-License-Identifier: {{cookiecutter.spdx}}\n'
            '""")\n'
            '\n'
            'import sys\n'
            'import asyncio\n'
            'import platform\n'
            'import json\n'
            'from pathlib import Path\n'
            '\n'
            'async def custom_site():\n'
            '    import embed\n'
            f'    platform.document.body.style.background = "{bg_color}"\n'
            '    platform.window.transfer.hidden = True\n'
            '    platform.window.canvas.style.visibility = "visible"\n'
            '\n'
            '    import os as _os\n'
            '    _cdn_cfg = "{{cookiecutter.cdn}}"\n'
            '    if _cdn_cfg and not _cdn_cfg.startswith(("http://", "https://", "//")):\n'
            '        _href = platform.window.location.href.split("?", 1)[0].split("#", 1)[0]\n'
            '        _base_dir = _href.rsplit("/", 1)[0] + "/"\n'
            '        _cdn_rel = _cdn_cfg.rstrip("/")\n'
            '        if "/0." in _cdn_rel:\n'
            '            _pkg_rel = _cdn_rel.rsplit("/", 1)[0] + "/"\n'
            '        else:\n'
            '            _pkg_rel = _cdn_rel + "/"\n'
            '        _os.environ.setdefault("PYGPI", _base_dir + _pkg_rel)\n'
            '\n'
            '    bundle = "{{cookiecutter.archive}}"\n'
            '    appdir = Path(f"/data/data/{bundle}")\n'  # noqa — raw brace intentional
            '    appdir.mkdir()\n'
            '\n'
            "    if platform.window.location.host.find('.itch.zone')>0:\n"
            '        import zipfile\n'
            '        async with platform.fopen("{{cookiecutter.archive}}.apk", "rb") as archive:\n'
            '            with zipfile.ZipFile(archive) as zip_ref:\n'
            '                zip_ref.extractall(appdir.as_posix())\n'
            '    else:\n'
            '        import tarfile\n'
            '        async with platform.fopen("{{cookiecutter.archive}}.tar.gz", "rb") as archive:\n'
            '            tar = tarfile.open(fileobj=archive, mode="r:gz")\n'
            "            tar.extractall(path=appdir.as_posix(), filter='tar')\n"
            '            tar.close()\n'
            '\n'
            '    platform.run_main(PyConfig, loaderhome= appdir / "assets", loadermain=None)\n'
            '\n'
            '    while embed.counter()<0:\n'
            '        await asyncio.sleep(.1)\n'
            '\n'
            '    main = appdir / "assets" / "main.py"\n'
            '\n'
            '    if not platform.window.MM.UME:\n'
            '        __import__(__name__).__file__ = main\n'
            '        msg  = "Ready to start ! Please click/touch page"\n'
            '        platform.window.infobox.innerText = msg\n'
            '        platform.window.show_infobox()\n'
            '        while not platform.window.MM.UME:\n'
            '            await asyncio.sleep(.1)\n'
            '\n'
            '    await TopLevel_async_handler.start_toplevel(platform.shell, console=window.python.config.debug)\n'
            '\n'
            '    __import__(__name__).__file__ = main\n'
            '\n'
            '    def ui_callback(pkg):\n'
            '        platform.window.infobox.innerText = f"installing {pkg}"\n'
            '        platform.window.show_infobox()\n'
            '\n'
            '    await shell.source(main, callback=ui_callback)\n'
            '\n'
            '    # Hide loading overlay once game starts\n'
            '    try:\n'
            '        overlay = platform.document.getElementById("loading-overlay")\n'
            '        if overlay:\n'
            '            overlay.style.display = "none"\n'
            '    except Exception:\n'
            '        pass\n'
            '\n'
            '    platform.window.infobox.style.display = "none"\n'
            '    platform.window.config.gui_divider = 1\n'
            '    platform.window.window_resize()\n'
            '\n'
            '    shell.interactive()\n'
            '\n'
            'asyncio.run( custom_site() )\n'
            '\n'
            '# --></script><head><!--\n'
            '//=============================================================================\n'
            '\n'
            '--><script type="application/javascript">\n'
            '// END BLOCK\n'
            '\n'
            '(function() {\n'
            '    var _cdnUrl = new URL("{{cookiecutter.cdn}}", window.location.href).href;\n'
            '    var _pkgBase = _cdnUrl.replace(/0\\.[^/]+\\/?$/, "");\n'
            '    var _prefixes = ["https://pygame-web.github.io/cdn/", "http://pygame-web.github.io/cdn/"];\n'
            '    var _origFetch = window.fetch.bind(window);\n'
            '    function _rewriteCdnUrl(u) {\n'
            '        for (var i = 0; i < _prefixes.length; i++) {\n'
            '            if (u.indexOf(_prefixes[i]) === 0) {\n'
            '                return _pkgBase + u.slice(_prefixes[i].length);\n'
            '            }\n'
            '        }\n'
            '        return u;\n'
            '    }\n'
            '    window.fetch = function(input, init) {\n'
            '        if (typeof input === "string") {\n'
            '            input = _rewriteCdnUrl(input);\n'
            '        } else if (typeof Request !== "undefined" && input instanceof Request) {\n'
            '            var rewritten = _rewriteCdnUrl(input.url);\n'
            '            if (rewritten !== input.url) {\n'
            '                input = new Request(rewritten, input);\n'
            '            }\n'
            '        }\n'
            '        return _origFetch(input, init);\n'
            '    };\n'
            '})();\n'
            '\n'
            'config = {\n'
            '    xtermjs : "{{cookiecutter.xtermjs}}" ,\n'
            '    _sdl2 : "canvas",\n'
            '    user_canvas : 0,\n'
            '    user_canvas_managed : 0,\n'
            '    gui_divider : 2,\n'
            '    ume_block : {{cookiecutter.ume_block}},\n'
            '    can_close : {{cookiecutter.can_close}},\n'
            '    archive : "{{cookiecutter.archive}}",\n'
            '    gui_debug : 2,\n'
            '    cdn : new URL("{{cookiecutter.cdn}}", window.location.href).href,\n'
            '    autorun : {{cookiecutter.autorun}},\n'
            '    PYBUILD : "{{cookiecutter.PYBUILD}}",\n'
            f'    fb_ar   : {fb_ar},\n'
            f'    fb_width : "{fb_w}",\n'
            f'    fb_height : "{fb_h}"\n'
        )

        if plugin_config_overrides:
            template += '    ,' + plugin_config_overrides + '\n'

        template += (
            '}\n'
            '\n'
            'function show_infobox() {\n'
            '    infobox.style.display = "block";\n'
            '    const w = infobox.offsetWidth;\n'
            '    const h = infobox.offsetHeight;\n'
            '    const left = (window.innerWidth - w) / 2;\n'
            '    const top = (window.innerHeight - h) / 2;\n'
            '    infobox.style.left = left + "px";\n'
            '    infobox.style.top = top + "px";\n'
            '}\n'
            '</script>\n'
            '\n'
            '    <title>{{cookiecutter.title}}</title>\n'
            '    <meta charset="UTF-8">\n'
            '    <meta http-equiv="X-UA-Compatible" content="IE=edge">\n'
            '    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">\n'
            '    <meta name="mobile-web-app-capable" content="yes">\n'
            '    <meta name="apple-mobile-web-app-capable" content="yes"/>\n'
            '    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"/>\n'
        )

        if plugin_meta:
            template += plugin_meta + '\n'

        if plugin_head_scripts:
            template += plugin_head_scripts + '\n'

        template += (
            '    <link rel="icon" type="image/png" href="favicon.png" sizes="16x16">\n'
            '    <style>\n'
            + base_styles + '\n'
        )
        if plugin_styles:
            template += plugin_styles + '\n'

        template += (
            '    </style>\n'
            '</head>\n'
            '\n'
            '<body>\n'
        )

        # Loading overlay
        template += (
            '    <div id="loading-overlay">\n'
        )
        if logo_html:
            template += f'        {logo_html}\n'
        template += (
            f'        <div class="loading-text">{loading_text}</div>\n'
        )
        if progress_html:
            template += f'        {progress_html}\n'
        template += '    </div>\n\n'

        if plugin_body_top:
            template += plugin_body_top + '\n'

        template += (
            '    <div id="transfer" align=center>\n'
            '        <div class="emscripten" id="status">Downloading...</div>\n'
            '        <div class="emscripten"><progress value="0" max="100" id="progress"></progress></div>\n'
            '    </div>\n'
            '\n'
            f'    <canvas class="emscripten" id="canvas" width="{fb_w}px" height="{fb_h}px" oncontextmenu="event.preventDefault()" tabindex=1></canvas>\n'
            f'    <canvas class="emscripten" id="canvas3d" width="{fb_w}px" height="{fb_h}px" oncontextmenu="event.preventDefault()" tabindex=1 hidden></canvas>\n'
            '\n'
            '    <div id="infobox" style="display: none;"></div>\n'
            '\n'
            '    <div id="pyconsole">\n'
            '        <div id="terminal" tabIndex=1 align="left"></div>\n'
            '    </div>\n'
            '\n'
            '    <script type="application/javascript">\n'
            '    const ogProg = document.getElementById("progress");\n'
            '    const custBar = document.getElementById("loading-bar");\n'
            '    if (ogProg && custBar) {\n'
            '        new MutationObserver(() => {\n'
            '            let val = ogProg.value || 0;\n'
            '            let max = ogProg.max || 100;\n'
            '            custBar.style.width = ((val / max) * 100) + "%";\n'
            '        }).observe(ogProg, { attributes: true, attributeFilter: ["value", "max"] });\n'
            '    }\n'
            '\n'
            '    async function custom_onload(debug_hidden) {\n'
            '        pyconsole.hidden = debug_hidden;\n'
            '        transfer.hidden = debug_hidden;\n'
            '        // infobox will be shown when needed during loading\n'
            '    }\n'
            '    function custom_prerun(){}\n'
            '    function custom_postrun(){}\n'
            '    </script>\n'
        )

        if plugin_body_bottom:
            template += plugin_body_bottom + '\n'

        template += (
            '</body>\n'
            '</html>\n'
        )

        return template


class BuildNode:
    def __init__(self, name: str, action):
        self.name = name
        self.action = action
        self.dependencies: list[str] = []

    def depends_on(self, *node_names: str):
        for node_name in node_names:
            if node_name not in self.dependencies:
                self.dependencies.append(node_name)
        return self


class BuildGraph:
    def __init__(self):
        self.nodes: dict[str, BuildNode] = {}

    def add(self, node: BuildNode):
        self.nodes[node.name] = node
        return node

    def run(self, context: BuildContext):
        executed = set()
        for name in list(self.nodes.keys()):
            self._run_node(name, context, executed)

    def _run_node(self, node_name: str, context: BuildContext, executed: set[str]):
        if node_name in executed:
            return
        if context.cancelled.is_set():
            raise ExportCancelled("Export cancelled by user")
        node = self.nodes[node_name]
        for dependency in node.dependencies:
            self._run_node(dependency, context, executed)
        if context.cancelled.is_set():
            raise ExportCancelled("Export cancelled by user")
        if context.logger:
            context.logger.info("Build step start", platform=context.platform, step=node.name)
        node.action(context)
        if context.logger:
            context.logger.info("Build step done", platform=context.platform, step=node.name)
        executed.add(node_name)


class Exporter:
    platform = "generic"

    def __init__(self, build_mode: str = "release"):
        self.build_mode = build_mode
        self.logger = get_logger(f"export.{self.platform}")
        self.graph = self._build_graph()
        self.cancelled = threading.Event()
        self.progress_message = ""
        self.progress_value = 0

    def _set_progress(self, message: str):
        self.progress_message = message
        if self.logger:
            try:
                self.logger.info(message)
            except Exception:
                pass

    # Ordered (keyword, fraction) markers used to estimate build progress.
    # Matched case-insensitively against live output lines; fraction is the
    # high-water mark within the current activity phase.
    _ACTIVITY_MARKERS = [
        ("check requirements", 0.05),
        ("install platform", 0.08),
        ("update platform", 0.10),
        ("building android", 0.15),
        ("python-for-android", 0.20),
        ("p4a", 0.22),
        ("download", 0.30),
        ("processing module", 0.35),
        ("ndk", 0.45),
        ("compile", 0.50),
        ("cython", 0.55),
        ("gradle", 0.58),
        ("task :", 0.62),
        ("assemble", 0.68),
        ("bundle", 0.74),
        ("package", 0.80),
        ("building pkg", 0.60),
        ("building onedir", 0.75),
        ("building exe", 0.70),
        ("apk", 0.85),
        ("aab", 0.85),
        ("sign", 0.90),
        ("build successful", 0.97),
        ("completed successfully", 0.97),
    ]

    def _note_activity(self, message: str):
        """Record a live output line and update estimated progress."""
        self.progress_message = message[:140]
        start, end = getattr(self, "_activity_range", (0.0, 0.0))
        if end <= start:
            return
        state = getattr(self, "_activity_state", None)
        if state is None:
            state = self._activity_state = {"max": 0.0}
        lowered = message.lower()
        frac = state["max"]
        for keyword, value in self._ACTIVITY_MARKERS:
            if keyword in lowered and value > frac:
                frac = value
        state["max"] = frac
        self.progress_value = int(start + (end - start) * min(frac, 0.99))

    def _begin_activity_phase(self, start: float, end: float):
        self._activity_range = (start, end)
        self._activity_state = {"max": 0.0}

    def _build_context(self, project_path: str, output_path: str):
        normalized_output = os.path.abspath(os.path.normpath(output_path))
        platform_output = normalized_output
        if os.path.basename(normalized_output).lower() != self.platform.lower():
            platform_output = os.path.join(normalized_output, self.platform)
        return BuildContext(
            project_path=os.path.abspath(os.path.normpath(project_path)),
            output_path=os.path.abspath(os.path.normpath(platform_output)),
            platform=self.platform,
            build_mode=self.build_mode,
            logger=self.logger,
            cancelled=self.cancelled
        )

    def _build_graph(self):
        graph = BuildGraph()
        graph.add(BuildNode("prepare_output", self._prepare_output))
        graph.add(BuildNode("capture_manifest", self._capture_manifest)).depends_on("prepare_output")
        graph.add(BuildNode("cook_assets", self._cook_assets)).depends_on("capture_manifest")
        graph.add(BuildNode("copy_runtime", self._copy_runtime)).depends_on("cook_assets")
        graph.add(BuildNode("write_template", self._write_platform_template)).depends_on("copy_runtime")
        graph.add(BuildNode("finalize", self._finalize)).depends_on("write_template")
        return graph

    def export(self, project_path: str, output_path: str):
        context = self._build_context(project_path, output_path)
        self.graph.run(context)
        return context

    def _prepare_output(self, context: BuildContext):
        os.makedirs(context.output_path, exist_ok=True)

    def _capture_manifest(self, context: BuildContext):
        manifest = self._collect_file_manifest(
            context.project_path,
            excluded_paths={context.output_path},
        )
        manifest_path = os.path.join(context.output_path, "build_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as file:
            json.dump(manifest, file, indent=2)
        context.metadata["manifest"] = manifest
        context.metadata["manifest_path"] = manifest_path

    def _cook_assets(self, context: BuildContext):
        source_assets = os.path.join(context.project_path, "assets")
        cooked_assets = os.path.join(context.output_path, "assets")
        if os.path.exists(cooked_assets):
            shutil.rmtree(cooked_assets)
        if os.path.exists(source_assets):
            shutil.copytree(source_assets, cooked_assets)
        context.metadata["cooked_assets"] = cooked_assets

    _RUNTIME_EXCLUDED_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache"})
    _CORE_EXCLUDED_DIRS = frozenset({"ai", "testing", "__pycache__", ".pytest_cache", ".mypy_cache"})
    _RUNTIME_EXCLUDED_EXTS = (".pyc", ".pyo")

    def _copy_runtime(self, context: BuildContext):
        engine_root = os.path.abspath(self._engine_root())
        core_source = os.path.join(context.project_path, "core")
        if not os.path.exists(core_source):
            core_source = os.path.join(engine_root, "core")
        if os.path.exists(core_source):
            core_dest = os.path.join(context.output_path, "core")
            if os.path.exists(core_dest):
                shutil.rmtree(core_dest)
            core_source_abs = os.path.abspath(core_source)

            def _ignore_core(current_dir: str, names: list[str]):
                ignored = []
                is_core_root = os.path.abspath(current_dir) == core_source_abs
                for name in names:
                    if name in self._RUNTIME_EXCLUDED_DIRS or name.endswith(self._RUNTIME_EXCLUDED_EXTS):
                        ignored.append(name)
                    elif is_core_root and name in self._CORE_EXCLUDED_DIRS:
                        ignored.append(name)
                    elif is_core_root and context.platform != "server" and name == "headless_server.py":
                        ignored.append(name)
                return ignored

            shutil.copytree(core_source, core_dest, ignore=_ignore_core)

        # Skip engine-level editor/distribution plugins; copy only project-local plugins if present.
        project_plugins = os.path.join(context.project_path, "plugins")
        plugins_dest = os.path.join(context.output_path, "plugins")
        if os.path.exists(plugins_dest):
            shutil.rmtree(plugins_dest)
        if os.path.isdir(project_plugins):
            def _ignore_plugins(_current_dir: str, names: list[str]):
                return [
                    n for n in names
                    if n in self._RUNTIME_EXCLUDED_DIRS or n.endswith(self._RUNTIME_EXCLUDED_EXTS)
                ]

            shutil.copytree(project_plugins, plugins_dest, ignore=_ignore_plugins)

    def _read_game_icon_path(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            icon_value = str(data.get("game_icon", "")).strip()
            if not icon_value:
                return ""
            return _resolve_project_asset(icon_value, project_path)
        except Exception:
            return ""

    def _prepare_web_icon(self, icon_path: str, output_path: str):
        if not icon_path or not os.path.isfile(icon_path):
            return ""
        converted_icon = os.path.join(output_path, "favicon.png")
        if importlib.util.find_spec("PIL") is None:
            if icon_path.lower().endswith(".png"):
                try:
                    shutil.copy2(icon_path, converted_icon)
                    if os.path.exists(converted_icon):
                        return converted_icon
                except Exception as error:
                    self.logger.warning(
                        "Failed to copy PNG game icon for web",
                        icon_path=icon_path,
                        error=str(error)
                    )
            else:
                self.logger.warning(
                    "Game icon skipped for web because Pillow is not installed",
                    icon_path=icon_path
                )
            return ""
        try:
            from PIL import Image
            with Image.open(icon_path) as image:
                resized_image = image.resize((32, 32), Image.Resampling.LANCZOS)
                resized_image.save(converted_icon, format="PNG")
            if os.path.exists(converted_icon):
                return converted_icon
        except Exception as error:
            self.logger.warning(
                "Failed to convert game icon for web, using default icon",
                icon_path=icon_path,
                error=str(error)
            )
        return ""

    @staticmethod
    def _write_fallback_web_icon(dest_path: str, size: int = 16):
        """Write a minimal valid solid-color RGBA PNG without external dependencies."""
        def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
            chunk = chunk_type + data
            return struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
        row = b"\x00" + (b"\x40\x9e\xc7\xff" * size)
        idat = zlib.compress(row * size, level=6)
        png_bytes = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", idat)
            + _png_chunk(b"IEND", b"")
        )
        with open(dest_path, "wb") as f:
            f.write(png_bytes)
        return dest_path

    def _ensure_web_icon(self, icon_path: str, output_path: str) -> str:
        web_icon = self._prepare_web_icon(icon_path, output_path)
        if web_icon and os.path.isfile(web_icon):
            return web_icon
        fallback_path = os.path.join(output_path, "favicon.png")
        if os.path.isfile(fallback_path):
            return fallback_path
        return self._write_fallback_web_icon(fallback_path)

    def _write_platform_template(self, context: BuildContext):
        template = {
            "platform": context.platform,
            "mode": context.build_mode,
            "entrypoint": "core.player"
        }
        template_path = os.path.join(context.output_path, f"{context.platform}_template.json")
        with open(template_path, "w", encoding="utf-8") as file:
            json.dump(template, file, indent=2)
        context.metadata["template_path"] = template_path

    def _finalize(self, context: BuildContext):
        stamp_path = os.path.join(context.output_path, ".build_complete")
        with open(stamp_path, "w", encoding="utf-8") as file:
            file.write("ok")
        context.metadata["build_stamp"] = stamp_path

    _MANIFEST_EXCLUDED_DIRS = frozenset({
        ".git", ".github", ".axispy", ".venv", "venv",
        "__pycache__", ".pytest_cache", ".mypy_cache", ".ai_cache",
        "build", "dist",
    })

    def _collect_file_manifest(self, root_path: str, excluded_paths: set[str] | None = None):
        manifest = {"project_root": root_path, "files": []}
        excluded_abs = [os.path.abspath(p) for p in (excluded_paths or ()) if p]
        for current_root, dirnames, files in os.walk(root_path):
            kept_dirs = []
            for dirname in sorted(dirnames):
                if dirname in self._MANIFEST_EXCLUDED_DIRS:
                    continue
                child_abs = os.path.abspath(os.path.join(current_root, dirname))
                if any(self._is_same_or_inside(child_abs, ex) for ex in excluded_abs):
                    continue
                kept_dirs.append(dirname)
            dirnames[:] = kept_dirs
            for filename in sorted(files):
                full_path = os.path.join(current_root, filename)
                rel_path = os.path.relpath(full_path, root_path)
                if rel_path.startswith(".git"):
                    continue
                stat = os.stat(full_path)
                manifest["files"].append(
                    {
                        "path": rel_path.replace("\\", "/"),
                        "size": stat.st_size,
                        "sha256": self._hash_file(full_path)
                    }
                )
        manifest["files"].sort(key=lambda item: item["path"])
        return manifest

    @staticmethod
    def _is_same_or_inside(path: str, target: str) -> bool:
        try:
            return os.path.commonpath([path, target]) == target
        except ValueError:
            return False

    def _prune_images_if_atlas_ready(self, project_payload: str):
        atlas_manifest = os.path.join(project_payload, "assets", ".atlas", "sprites_atlas.json")
        images_root = os.path.join(project_payload, "assets", "images")
        if not os.path.exists(atlas_manifest) or not os.path.isdir(images_root):
            return 0
        try:
            with open(atlas_manifest, "r", encoding="utf-8") as file:
                manifest_data = json.load(file)
        except Exception:
            return 0
        page_rels = manifest_data.get("pages")
        if not isinstance(page_rels, list) or not page_rels:
            atlas_rel = manifest_data.get("atlas_image")
            page_rels = [atlas_rel] if atlas_rel else []
        if not page_rels or not all(
            os.path.exists(os.path.normpath(os.path.join(project_payload, rel)))
            for rel in page_rels
            if rel
        ):
            return 0
        source_signature = manifest_data.get("source_signature", {})
        if not isinstance(source_signature, dict):
            return 0
        source_files = self._collect_image_source_files(images_root)
        actual_signature = self._compute_image_signature(project_payload, source_files)
        if source_signature.get("count") != actual_signature.get("count"):
            return 0
        if source_signature.get("hash") != actual_signature.get("hash"):
            return 0
        packed_sprites = manifest_data.get("sprites", {})
        if not isinstance(packed_sprites, dict):
            return 0
        packed_keys = {k.replace("\\", "/") for k in packed_sprites}
        pruned = 0
        for abs_path in source_files:
            rel_path = os.path.relpath(os.path.normpath(abs_path), os.path.normpath(project_payload)).replace("\\", "/")
            if rel_path not in packed_keys:
                continue
            try:
                os.remove(abs_path)
                pruned += 1
            except Exception:
                continue
        return pruned

    def _collect_image_source_files(self, images_root: str):
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
        files = []
        for root, _, names in os.walk(images_root):
            for name in names:
                if os.path.splitext(name)[1].lower() in valid_exts:
                    files.append(os.path.join(root, name))
        files.sort()
        return files

    def _compute_image_signature(self, project_payload: str, source_files: list[str]):
        hasher = hashlib.sha1()
        normalized_project = os.path.normpath(project_payload)
        for abs_path in source_files:
            normalized_abs = os.path.normpath(abs_path)
            rel_path = os.path.relpath(normalized_abs, normalized_project).replace("\\", "/")
            try:
                stat_info = os.stat(normalized_abs)
            except OSError:
                continue
            hasher.update(rel_path.encode("utf-8"))
            hasher.update(b"|")
            hasher.update(str(int(stat_info.st_size)).encode("utf-8"))
            hasher.update(b"|")
            hasher.update(str(int(stat_info.st_mtime_ns)).encode("utf-8"))
            hasher.update(b"\n")
        return {
            "count": len(source_files),
            "hash": hasher.hexdigest()
        }

    def _run_cancellable_subprocess(
        self,
        args: list[str],
        cwd: str,
        env: dict,
        context: BuildContext,
        timeout: float | None = None,
    ) -> tuple[int, str]:
        """Run a subprocess while honoring context.cancelled and optional timeout."""
        proc = subprocess.Popen(
            args,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        def _drain(stream, bucket: list[str]):
            if stream is None:
                return
            try:
                for line in stream:
                    bucket.append(line)
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_lines), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_lines), daemon=True)
        t_out.start()
        t_err.start()

        start_time = time.monotonic()

        def _terminate():
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
            t_out.join(timeout=2)
            t_err.join(timeout=2)

        def _combine() -> str:
            out = "".join(stdout_lines)
            err = "".join(stderr_lines)
            if out and err:
                return out + "\n" + err
            return out or err

        while proc.poll() is None:
            if context.cancelled.is_set():
                _terminate()
                raise ExportCancelled("Export cancelled by user")
            if timeout is not None and (time.monotonic() - start_time) > timeout:
                _terminate()
                raise subprocess.TimeoutExpired(args, timeout, output=_combine())
            time.sleep(0.1)

        t_out.join(timeout=5)
        t_err.join(timeout=5)
        if context.cancelled.is_set():
            raise ExportCancelled("Export cancelled by user")
        return proc.returncode, _combine()

    def _hash_file(self, file_path: str):
        digest = hashlib.sha256()
        with open(file_path, "rb") as file:
            while True:
                chunk = file.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def _engine_root(self):
        return os.path.abspath(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

    def _resolve_module_command(self, module_name: str):
        if not getattr(sys, "frozen", False):
            if importlib.util.find_spec(module_name) is None:
                return None
            return [sys.executable, "-m", module_name]

        candidate_prefixes = self._candidate_python_prefixes()
        probe_env = self._tool_env()
        seen = set()
        for prefix in candidate_prefixes:
            key = tuple(prefix)
            if key in seen:
                continue
            seen.add(key)
            if self._probe_module_on_prefix(prefix, module_name, probe_env):
                return [*prefix, "-m", module_name]
            packages = self._required_packages_for_module(module_name)
            if packages and self._install_host_packages(prefix, packages):
                if self._probe_module_on_prefix(prefix, module_name, probe_env):
                    return [*prefix, "-m", module_name]
        venv_prefix = self._create_tool_venv()
        if venv_prefix and tuple(venv_prefix) not in seen:
            if self._probe_module_on_prefix(venv_prefix, module_name, probe_env):
                return [*venv_prefix, "-m", module_name]
            packages = self._required_packages_for_module(module_name)
            if packages and self._install_host_packages(venv_prefix, packages):
                if self._probe_module_on_prefix(venv_prefix, module_name, probe_env):
                    return [*venv_prefix, "-m", module_name]
        return None

    def _tool_env(self):
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            for key in (
                "PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE",
                "PYTHONNOUSERSITE", "PYTHONUSERBASE",
                "_MEIPASS2", "_PYI_SPLASH_IPC",
            ):
                env.pop(key, None)
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                for key in ("TCL_LIBRARY", "TK_LIBRARY", "SSL_CERT_FILE", "SSL_CERT_DIR"):
                    val = env.get(key, "")
                    if val.startswith(meipass):
                        env.pop(key, None)
            if platform.system() != "Windows":
                original_ld = env.get("LD_LIBRARY_PATH_ORIG")
                if original_ld is not None:
                    env["LD_LIBRARY_PATH"] = original_ld
                else:
                    env.pop("LD_LIBRARY_PATH", None)
        return env

    def _tool_venv_dir(self):
        if platform.system() == "Windows":
            base = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
        else:
            base = os.environ.get("XDG_DATA_HOME", os.path.join(os.path.expanduser("~"), ".local", "share"))
        return os.path.join(base, "axispy", "tool-venv")

    def _tool_venv_prefix(self):
        venv_dir = self._tool_venv_dir()
        if platform.system() == "Windows":
            py = os.path.join(venv_dir, "Scripts", "python.exe")
        else:
            py = os.path.join(venv_dir, "bin", "python3")
        if os.path.isfile(py):
            return [py]
        return None

    def _create_tool_venv(self):
        venv_dir = self._tool_venv_dir()
        if os.path.isdir(venv_dir):
            return self._tool_venv_prefix()
        env = self._tool_env()
        for bin_name in ("python3", "python"):
            py = shutil.which(bin_name)
            if py is None:
                continue
            try:
                result = subprocess.run(
                    [py, "-m", "venv", venv_dir],
                    check=False, capture_output=True, text=True,
                    timeout=30, env=env,
                )
                if result.returncode == 0:
                    return self._tool_venv_prefix()
            except Exception:
                continue
        return None

    def _candidate_python_prefixes(self):
        candidate_prefixes: list[list[str]] = []
        host_python = os.environ.get("AXISPY_HOST_PYTHON", "").strip()
        if host_python:
            candidate_prefixes.append([host_python])
        venv_prefix = self._tool_venv_prefix()
        if venv_prefix:
            candidate_prefixes.append(venv_prefix)
        if platform.system() == "Windows":
            candidate_prefixes.append(["py", "-3"])
        python_bin = shutil.which("python")
        if python_bin:
            candidate_prefixes.append([python_bin])
        python3_bin = shutil.which("python3")
        if python3_bin:
            candidate_prefixes.append([python3_bin])
        return candidate_prefixes

    def _probe_module_on_prefix(self, prefix: list[str], module_name: str, env: dict):
        try:
            probe = subprocess.run(
                [*prefix, "-c", f"import importlib.util,sys;sys.exit(0 if importlib.util.find_spec('{module_name}') else 1)"],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
                env=env
            )
            return probe.returncode == 0
        except Exception:
            return False

    def _required_packages_for_module(self, module_name: str):
        mapping = {
            "PyInstaller": ["pyinstaller", "pyinstaller-hooks-contrib", "cryptography"],
            "pygodide": ["pygodide"],
            "buildozer": ["buildozer", "cython"],
        }
        return mapping.get(module_name, [])

    def _install_host_packages(self, prefix: list[str], packages: list[str]):
        env = self._tool_env()
        base = [*prefix, "-m", "pip", "install", "--upgrade"]
        any_installed = False
        for pkg in packages:
            for cmd in ([*base, pkg], [*base, "--user", pkg]):
                result = subprocess.run(cmd, check=False, capture_output=True, text=True, env=env)
                if result.returncode == 0:
                    any_installed = True
                    break
        return any_installed

    def _python_prefix_from_module_command(self, module_cmd: list[str]):
        if "-m" in module_cmd:
            return module_cmd[:module_cmd.index("-m")]
        return module_cmd[:1]

    def _has_cryptography_hook_failure(self, output: str):
        text = str(output or "")
        return "hook-cryptography.py" in text and "NoneType" in text

    def _repair_pyinstaller_cryptography_host(self, pyinstaller_cmd: list[str]):
        prefix = self._python_prefix_from_module_command(pyinstaller_cmd)
        if not prefix:
            return False
        repair_cmd = [
            *prefix,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--force-reinstall",
            "cryptography",
            "pyinstaller-hooks-contrib",
        ]
        repair = subprocess.run(
            repair_cmd,
            check=False,
            capture_output=True,
            text=True,
            env=self._tool_env()
        )
        return repair.returncode == 0


class WebExporter(Exporter):
    platform = "web"

    def _cook_assets(self, context: BuildContext):
        # Web runtime loads assets from <output>/project/assets via AXISPY_PROJECT_PATH.
        # Skip duplicating project/assets into <output>/assets so the web packager does not pack them twice.
        stale_assets = os.path.join(context.output_path, "assets")
        if os.path.exists(stale_assets):
            shutil.rmtree(stale_assets)
        context.metadata["cooked_assets"] = os.path.join(context.output_path, "project", "assets")

    def _copy_runtime(self, context: BuildContext):
        super()._copy_runtime(context)
        self._copy_project_payload(context)

    def _write_platform_template(self, context: BuildContext):
        super()._write_platform_template(context)
        entry_scene = self._resolve_entry_scene(context)
        launcher_path = os.path.join(context.output_path, "main.py")
        with open(launcher_path, "w", encoding="utf-8") as file:
            file.write("import asyncio\n")
            file.write("import importlib\n")
            file.write("import os\n")
            file.write("import sys\n")
            file.write("base_dir = os.path.dirname(os.path.abspath(__file__))\n")
            file.write("if base_dir not in sys.path:\n")
            file.write("    sys.path.insert(0, base_dir)\n")
            file.write("try:\n")
            file.write("    import pygame\n")
            file.write("except ImportError:\n")
            file.write("    pygame = None\n")
            file.write("if pygame is None or not hasattr(pygame, 'init'):\n")
            file.write("    try:\n")
            file.write("        pygame_alt = importlib.import_module('pygame_ce')\n")
            file.write("        sys.modules['pygame'] = pygame_alt\n")
            file.write("        pygame = pygame_alt\n")
            file.write("    except Exception:\n")
            file.write("        pass\n")
            file.write("project_root = os.path.join(base_dir, 'project')\n")
            file.write("os.environ['AXISPY_PROJECT_PATH'] = project_root\n")
            file.write("from core.player import run\n")
            if entry_scene:
                file.write(f"scene_path = os.path.join(project_root, {repr(entry_scene)})\n")
            else:
                file.write("scene_path = None\n")
            file.write("async def main():\n")
            file.write("    try:\n")
            file.write("        run_result = run(scene_path)\n")
            file.write("        if hasattr(run_result, '__await__'):\n")
            file.write("            await run_result\n")
            file.write("    except SystemExit:\n")
            file.write("        pass\n")
            file.write("    await asyncio.sleep(0)\n")
            file.write("if __name__ == '__main__':\n")
            file.write("    asyncio.run(main())\n")
        context.metadata["web_launcher_path"] = launcher_path
        context.metadata["web_entry_scene"] = entry_scene

        # Always ensure a local favicon.png exists so the web build never blocks trying to fetch one online.
        game_icon = self._read_game_icon_path(context.project_path)
        context.metadata["web_icon_path"] = self._ensure_web_icon(game_icon, context.output_path)

    # ── pygodide packaging ───────────────────────────────────────────
    # The web exporter delegates bundling to the `pygodide` tool
    # (https://github.com/Elan456/pygodide), which packs the project into
    # build/app.zip and generates index.html/boot.js that boot Pyodide in
    # the browser.  Browser-side Python deps are declared in a generated
    # pyproject.toml: pygame-ce maps to pyodide.loadPackage, everything
    # else is installed through micropip.

    def _resolve_pygodide_command(self):
        """Resolve a runnable `pygodide build` invocation.

        The pygodide package ships a `pygodide` console script but no
        ``__main__`` module, so ``python -m pygodide`` fails; the typer
        app is invoked through ``-c`` instead.
        """
        cmd = self._resolve_module_command("pygodide")
        if cmd is None:
            return None
        if len(cmd) >= 2 and cmd[-2] == "-m" and cmd[-1] == "pygodide":
            return [*cmd[:-2], "-c", "from pygodide.cli.main import app; app()"]
        return cmd

    def _write_pygodide_pyproject(self, context: BuildContext, project_config: dict):
        """Write pyproject.toml consumed by `pygodide build`.

        include is an allowlist so exporter bookkeeping files
        (build_manifest.json, logs, designer assets) stay out of app.zip.
        Each pattern must match at least one file, so plugins/** is only
        added when the directory exists.
        """
        include = ["main.py", "core/**", "project/**"]
        if os.path.isdir(os.path.join(context.output_path, "plugins")):
            include.append("plugins/**")
        game_name = str(project_config.get("game_name", "")).strip()
        game_name = "".join(ch for ch in game_name if ch.isalnum() or ch in ("_", "-"))
        game_name = game_name or os.path.basename(context.output_path)
        lines = [
            "[project]",
            'name = "axispy-export"',
            'version = "0.1.0"',
            "dependencies = [",
            '    "pygame-ce",',
            '    "numpy",',
            "]",
            "",
            "[tool.pygodide]",
            'app = "main:main"',
            f"title = {json.dumps(game_name)}",
            "include = [",
            *[f"    {json.dumps(pattern)}," for pattern in include],
            "]",
            "",
        ]
        pyproject_path = os.path.join(context.output_path, "pyproject.toml")
        with open(pyproject_path, "w", encoding="utf-8") as file:
            file.write("\n".join(lines))
        context.metadata["pygodide_pyproject_path"] = pyproject_path

    def _inject_pygodide_page_extras(self, web_build_path: str, project_config: dict):
        """Merge axispy template contributions into pygodide's index.html.

        pygodide generates its own loading chrome; this post-processes the
        built index.html to apply the project designer settings (colors,
        font, logo, loading text, progress bar, layout) and any plugin
        contributions registered in WebTemplateRegistry.
        """
        index_path = os.path.join(web_build_path, "index.html")
        try:
            with open(index_path, "r", encoding="utf-8") as file:
                html_doc = file.read()
        except OSError:
            return

        designer = project_config.get("pygbag_designer", {})
        bg_color = designer.get("background_color", "#222222")
        text_color = designer.get("text_color", "#cccccc")
        accent_color = designer.get("accent_color", "#4fc3f7")
        loading_text = designer.get("loading_text", "Loading, please wait ...")
        show_progress = designer.get("show_progress_bar", True)
        font_family = designer.get("font_family", "Arial, Helvetica, sans-serif")
        layout = designer.get("layout", "centered")
        logo_url = designer.get("logo_url", "")
        bg_image_url = designer.get("background_image_url", "")

        designer_css = [
            f"html, body {{ background-color: {bg_color}; }}",
            f"#status {{ color: {text_color}; font-family: {font_family}; }}",
            f".pygodide-progress {{ --snake-gold: {accent_color}; --snake-gold-deep: {accent_color}; --snake-gold-shine: {accent_color}; }}",
        ]
        if bg_image_url:
            safe_bg = bg_image_url.replace("'", "%27")
            designer_css.append(
                f"html, body {{ background: {bg_color} url('{safe_bg}') center / cover no-repeat; }}"
            )
        if not show_progress:
            designer_css.append("#pygodide-progress { display: none !important; }")
        if layout == "top-left":
            designer_css.append(
                "#pygodide-loader { align-items: flex-start; justify-content: flex-start; padding: 40px; }"
            )
        elif layout == "bottom-center":
            designer_css.append(
                "#pygodide-loader { align-items: center; justify-content: flex-end; padding-bottom: 60px; }"
            )
        if logo_url:
            designer_css.append(
                "#pygodide-brand img { width: auto; max-width: 420px; max-height: 200px; height: auto; }"
                "#pygodide-version { display: none !important; }"
            )

        registry = WebTemplateRegistry.instance()
        head_parts = []
        meta_tags = registry.get_section("meta_tags")
        head_scripts = registry.get_section("head_scripts")
        config_overrides = registry.get_section("config_overrides")
        head_styles = registry.get_section("head_styles")
        if meta_tags:
            head_parts.append(meta_tags)
        if head_scripts:
            head_parts.append(head_scripts)
        if config_overrides:
            head_parts.append("<script>\n" + config_overrides + "\n</script>")
        head_parts.append(
            "<style>\n/* axispy web designer overrides */\n"
            + "\n".join(designer_css)
            + "\n</style>"
        )
        if head_styles:
            head_parts.append("<style>\n" + head_styles + "\n</style>")
        head_block = "\n".join(head_parts)
        if "</head>" in html_doc:
            html_doc = html_doc.replace("</head>", head_block + "\n  </head>", 1)

        body_top = registry.get_section("body_top")
        body_bottom = registry.get_section("body_bottom")
        if body_top and "<body>" in html_doc:
            html_doc = html_doc.replace("<body>", "<body>\n" + body_top, 1)
        if body_bottom and "</body>" in html_doc:
            html_doc = html_doc.replace("</body>", body_bottom + "\n  </body>", 1)

        if loading_text:
            html_doc = re.sub(
                r'(<div id="status"[^>]*>).*?(</div>)',
                lambda match: match.group(1) + html.escape(loading_text) + match.group(2),
                html_doc,
                count=1,
                flags=re.DOTALL,
            )
        if logo_url:
            safe_logo = logo_url.replace('"', "%22")
            html_doc = html_doc.replace(
                'src="./pygodide-logo.svg"', f'src="{safe_logo}"'
            )
            html_doc = html_doc.replace(
                'href="https://github.com/Elan456/pygodide"', 'href="./"'
            )
            # The brand anchor is pygodide's "visit GitHub" link; with a custom
            # logo it should just be an in-page image, not a new-tab link.
            html_doc = html_doc.replace('target="_blank"', "")
            html_doc = html_doc.replace('rel="noopener noreferrer"', "")
            html_doc = html_doc.replace(
                'aria-label="pygodide on GitHub"', 'aria-label="logo"'
            )

        with open(index_path, "w", encoding="utf-8") as file:
            file.write(html_doc)

        self._patch_pygodide_boot_js(web_build_path, loading_text)

    @staticmethod
    def _patch_pygodide_boot_js(web_build_path: str, loading_text: str):
        """Rewrite pygodide's hardcoded loading-stage strings in boot.js.

        render_boot_js exposes no config for status texts, so the rendered
        file is patched post-build. The designer's single loading_text covers
        the mid-boot stages; "Starting Pyodide..." and "Running" stay as-is.
        """
        if not loading_text:
            return
        boot_path = os.path.join(web_build_path, "boot.js")
        try:
            with open(boot_path, "r", encoding="utf-8") as file:
                boot_js = file.read()
        except OSError:
            return
        for default in (
            "Loading Python packages...",
            "Downloading game...",
            "Loading Python app...",
        ):
            boot_js = boot_js.replace(
                json.dumps(default), json.dumps(loading_text)
            )
        try:
            with open(boot_path, "w", encoding="utf-8") as file:
                file.write(boot_js)
        except OSError:
            pass


    @staticmethod
    def _project_uses_3d(project_path: str, project_config: dict) -> bool:
        """Detect whether a project uses the 3D stack (mode flag or 3D scene tokens)."""
        if str(project_config.get("mode", "")).lower() == "3d":
            return True
        scene_rel = project_config.get("entry_scene") or project_config.get("scene")
        candidates = []
        if scene_rel:
            candidates.append(os.path.join(project_path, _to_native_path(str(scene_rel))))
        scenes_dir = os.path.join(project_path, "scenes")
        if os.path.isdir(scenes_dir):
            for name in os.listdir(scenes_dir):
                if name.lower().endswith(".scn"):
                    candidates.append(os.path.join(scenes_dir, name))
        tokens = (
            '"Transform3D"', '"Camera3D"', '"MeshRenderer"',
            '"SkinnedMeshRenderer"', '"Animator3D"', '"ParticleEmitter3D"',
            '"DirectionalLight3D"', '"PointLight3D"', '"SpotLight3D"',
            '"Rigidbody3D"',
        )
        for path in candidates:
            try:
                if not os.path.isfile(path):
                    continue
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    raw = f.read()
                if any(tok in raw for tok in tokens):
                    return True
            except OSError:
                continue
        return False

    def export_with_pygodide(self, project_path: str, output_path: str):
        context = self.export(project_path, output_path)
        pygodide_cmd = self._resolve_pygodide_command()
        if pygodide_cmd is None:
            if getattr(sys, "frozen", False):
                raise RuntimeError(
                    "pygodide export from the packaged editor requires an external Python with pygodide.\n"
                    "Install Python + pygodide and ensure 'pygodide --help' works,\n"
                    "or set AXISPY_HOST_PYTHON to that interpreter path."
                )
            raise RuntimeError(
                f"pygodide is not installed for interpreter '{sys.executable}'. "
                "Install it with: pip install pygodide"
            )

        # Read project config for canvas sizing and designer settings
        project_config = {}
        config_path = os.path.join(context.project_path, "project.config")
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    project_config = json.load(f)
            except Exception:
                pass

        if self._project_uses_3d(context.project_path, project_config):
            raise RuntimeError(
                "Web (pygodide) export is not supported for 3D projects yet.\n"
                "moderngl/OpenGL and the 3D physics stack require native desktop APIs "
                "that are unavailable inside Pyodide's Emscripten/SDL2 environment.\n"
                "Use the Desktop (PyInstaller) export target instead, or keep the "
                "project in 2D mode for web builds."
            )

        # Copy designer assets (logo, bg image) into export dir if they are local files
        designer = project_config.get("pygbag_designer", {})
        for key in ("logo_url", "background_image_url"):
            asset_path = designer.get(key, "").strip()
            if asset_path and not asset_path.startswith(("http://", "https://", "//")):
                asset_path = _resolve_project_asset(asset_path, context.project_path)
                if asset_path:
                    dest_name = os.path.basename(asset_path)
                    try:
                        shutil.copy2(asset_path, os.path.join(context.output_path, dest_name))
                        designer[key] = dest_name
                        if self.logger:
                            self.logger.info(f"Copied designer asset: {key} -> {dest_name}", src=asset_path, dest=dest_name)
                    except Exception as e:
                        if self.logger:
                            self.logger.error(f"Failed to copy designer asset: {key}", error=str(e), path=asset_path)
                else:
                    if self.logger:
                        self.logger.warning(f"Designer asset file not found: {key}", path=asset_path)
            else:
                if asset_path and self.logger:
                    self.logger.info(f"Using remote URL for {key}: {asset_path}")
            project_config["pygbag_designer"] = designer

        # Trigger plugin template hooks (game_distribution refreshes its
        # contributions inside build_template) and harvest the registered
        # sections for injection into pygodide's generated index.html.
        registry = WebTemplateRegistry.instance()
        registry.build_template(
            project_config,
            logo_url=designer.get("logo_url", ""),
            bg_image_url=designer.get("background_image_url", ""),
        )

        res_cfg = project_config.get("resolution", {})
        disp_cfg = project_config.get("display", {})
        win_cfg = disp_cfg.get("window", {})
        try:
            fb_w = int(win_cfg.get("width", res_cfg.get("width", 1280)))
            fb_h = int(win_cfg.get("height", res_cfg.get("height", 720)))
        except (TypeError, ValueError):
            fb_w, fb_h = 1280, 720

        self._write_pygodide_pyproject(context, project_config)

        # Remove old build logs so previous logs are not left behind.
        for name in os.listdir(context.output_path):
            if name.startswith("pygodide_build_") and name.endswith(".log"):
                try:
                    os.remove(os.path.join(context.output_path, name))
                except OSError:
                    pass

        web_icon_path = context.metadata.get("web_icon_path") or ""
        if not web_icon_path or not os.path.isfile(web_icon_path):
            web_icon_path = self._ensure_web_icon(
                self._read_game_icon_path(context.project_path),
                context.output_path,
            )
            context.metadata["web_icon_path"] = web_icon_path

        build_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        log_path = os.path.join(context.output_path, f"pygodide_build_{build_stamp}.log")
        pygodide_args = [
            *pygodide_cmd,
            "build",
            context.output_path,
            "--clean",
            "--canvas-width", str(fb_w),
            "--canvas-height", str(fb_h),
            "--canvas-fit",
        ]
        timeout_seconds = 300.0
        env_timeout = os.environ.get("AXISPY_PYGODIDE_TIMEOUT", "").strip()
        if env_timeout:
            try:
                parsed = float(env_timeout)
                if parsed > 0:
                    timeout_seconds = parsed
            except ValueError:
                pass

        try:
            returncode, combined_output = self._run_cancellable_subprocess(
                pygodide_args,
                cwd=context.output_path,
                env=self._tool_env(),
                context=context,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            partial = exc.output or ""
            with open(log_path, "w", encoding="utf-8") as log_file:
                log_file.write(partial)
            tail_lines = [line for line in partial.splitlines() if line.strip()][-20:]
            tail_text = "\n".join(tail_lines)
            raise RuntimeError(
                f"pygodide build timed out after {int(timeout_seconds)}s.\n"
                f"Log: {log_path}\n"
                f"Last output lines:\n{tail_text}"
            ) from exc

        with open(log_path, "w", encoding="utf-8") as log_file:
            log_file.write(combined_output)
        if returncode != 0:
            tail_lines = [line for line in combined_output.splitlines() if line.strip()][-20:]
            tail_text = "\n".join(tail_lines)
            raise RuntimeError(
                "pygodide build failed.\n"
                f"Interpreter: {sys.executable}\n"
                f"Log: {log_path}\n"
                f"Last output lines:\n{tail_text}"
            )

        web_build_path = os.path.join(context.output_path, "build")
        if not (
            os.path.isfile(os.path.join(web_build_path, "index.html"))
            and os.path.isfile(os.path.join(web_build_path, "app.zip"))
        ):
            raise RuntimeError(
                "pygodide build did not produce build/index.html and build/app.zip.\n"
                f"Log: {log_path}"
            )

        # Copy designer assets next to index.html so injected references resolve.
        for key in ("logo_url", "background_image_url"):
            filename = designer.get(key, "").strip()
            if filename and not filename.startswith(("http://", "https://", "//")):
                src_path = os.path.join(context.output_path, filename)
                if os.path.isfile(src_path):
                    dst_path = os.path.join(web_build_path, filename)
                    try:
                        shutil.copy2(src_path, dst_path)
                        if self.logger:
                            self.logger.info(f"Copied designer asset to web build: {key}", dst=dst_path)
                    except Exception as e:
                        if self.logger:
                            self.logger.warning(f"Failed to copy designer asset to web build: {key}", error=str(e))

        self._inject_pygodide_page_extras(web_build_path, project_config)

        if web_icon_path and os.path.exists(web_icon_path):
            dest_icon = os.path.join(web_build_path, "favicon.png")
            if os.path.abspath(web_icon_path) != os.path.abspath(dest_icon):
                try:
                    shutil.copy2(web_icon_path, dest_icon)
                except Exception as e:
                    self.logger.warning("Failed to copy web favicon", error=str(e))

        context.metadata["web_dist_path"] = web_build_path
        context.metadata["pygodide_log_path"] = log_path
        return context

    def _copy_project_payload(self, context: BuildContext):
        project_payload = os.path.join(context.output_path, "project")
        if os.path.exists(project_payload):
            shutil.rmtree(project_payload)
        project_root = os.path.abspath(context.project_path)

        shutil.copytree(
            project_root,
            project_payload,
            ignore=_payload_ignore(context.output_path),
        )
        pruned_count = self._prune_images_if_atlas_ready(project_payload)
        context.metadata["pruned_source_images_count"] = pruned_count

    def _resolve_entry_scene(self, context: BuildContext):
        configured = self._read_entry_scene(context.project_path)
        if configured:
            configured_path = os.path.join(context.project_path, configured)
            if os.path.exists(configured_path):
                return configured.replace("\\", "/")
        for root, _, files in os.walk(context.project_path):
            for filename in sorted(files):
                if filename.lower().endswith(".scn"):
                    scene_full = os.path.join(root, filename)
                    return os.path.relpath(scene_full, context.project_path).replace("\\", "/")
        return ""

    def _read_entry_scene(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            entry_scene = str(data.get("entry_scene", "")).strip()
            if not entry_scene:
                return ""
            return _to_native_path(entry_scene).replace("\\", "/")
        except Exception:
            return ""


HTML5Exporter = WebExporter


class DesktopExporter(Exporter):
    platform = "desktop"

    def __init__(self, build_mode: str = "release", target_os: str = ""):
        self.target_os = target_os.lower() if target_os else platform.system().lower()
        # Normalize common names
        if self.target_os in ("macos", "darwin", "osx", "mac"):
            self.target_os = "macos"
        elif self.target_os in ("win", "windows", "win32"):
            self.target_os = "windows"
        elif self.target_os in ("linux", "linux2"):
            self.target_os = "linux"
        super().__init__(build_mode=build_mode)

    def _build_context(self, project_path: str, output_path: str):
        context = super()._build_context(project_path, output_path)
        # Append target OS subfolder: build/desktop/windows, build/desktop/linux, build/desktop/macos
        context.output_path = os.path.join(context.output_path, self.target_os)
        return context

    def _copy_runtime(self, context: BuildContext):
        super()._copy_runtime(context)
        self._copy_project_payload(context)

    def _write_platform_template(self, context: BuildContext):
        super()._write_platform_template(context)
        entry_scene = self._resolve_entry_scene(context)
        launcher_path = os.path.join(context.output_path, "desktop_launcher.py")
        with open(launcher_path, "w", encoding="utf-8") as file:
            file.write("import os\n")
            file.write("import sys\n")
            file.write("base_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))\n")
            file.write("search_paths = [base_dir, os.path.join(base_dir, '_internal')]\n")
            file.write("meipass = getattr(sys, '_MEIPASS', '')\n")
            file.write("if meipass:\n")
            file.write("    search_paths.append(meipass)\n")
            file.write("for candidate in search_paths:\n")
            file.write("    if candidate and os.path.exists(candidate) and candidate not in sys.path:\n")
            file.write("        sys.path.insert(0, candidate)\n")
            file.write("project_root = os.path.join(base_dir, 'project')\n")
            file.write("if not os.path.exists(project_root) and meipass:\n")
            file.write("    project_root = os.path.join(meipass, 'project')\n")
            file.write("os.environ['AXISPY_PROJECT_PATH'] = project_root\n")
            file.write("from core.player import run\n")
            if entry_scene:
                file.write(f"scene_path = os.path.join(project_root, {repr(entry_scene)})\n")
                file.write("run(scene_path)\n")
            else:
                file.write("run(None)\n")
        context.metadata["desktop_launcher_path"] = launcher_path
        context.metadata["desktop_entry_scene"] = entry_scene
        context.metadata["desktop_target_os"] = self.target_os

        # Write convenience run scripts for non-PyInstaller usage
        self._write_run_scripts(context, entry_scene)

    def _write_run_scripts(self, context: BuildContext, entry_scene: str):
        """Generate platform-specific run scripts."""
        # Bash script (Linux/macOS)
        bash_path = os.path.join(context.output_path, "run_game.sh")
        with open(bash_path, "w", encoding="utf-8", newline="\n") as file:
            file.write("#!/bin/bash\n")
            file.write("SCRIPT_DIR=\"$(cd \"$(dirname \"${BASH_SOURCE[0]}\")\" && pwd)\"\n")
            file.write("cd \"$SCRIPT_DIR\"\n")
            file.write("python3 desktop_launcher.py \"$@\"\n")
        context.metadata["desktop_bash_script"] = bash_path

        # Batch script (Windows)
        bat_path = os.path.join(context.output_path, "run_game.bat")
        with open(bat_path, "w", encoding="utf-8") as file:
            file.write("@echo off\n")
            file.write("cd /d \"%~dp0\"\n")
            file.write("python desktop_launcher.py %*\n")
        context.metadata["desktop_bat_script"] = bat_path

    def export_with_pyinstaller(self, project_path: str, output_path: str):
        context = self.export(project_path, output_path)
        pyinstaller_cmd = self._resolve_module_command("PyInstaller")
        if pyinstaller_cmd is None:
            if getattr(sys, "frozen", False):
                raise RuntimeError(
                    "PyInstaller export from the packaged editor requires an external Python with PyInstaller.\n"
                    "Install Python + PyInstaller and ensure 'python -m PyInstaller --version' works,\n"
                    "or set AXISPY_HOST_PYTHON to that interpreter path."
                )
            raise RuntimeError(
                f"PyInstaller is not installed for interpreter '{sys.executable}'. "
                "Install it with: pip install pyinstaller"
            )
        # Ensure pygame is available in the host Python so --collect-all can find it
        prefix = self._python_prefix_from_module_command(pyinstaller_cmd)
        probe_env = self._tool_env()
        if not self._probe_module_on_prefix(prefix, "pygame", probe_env):
            self.logger.info("pygame not found in host Python, attempting install", prefix=prefix)
            self._install_host_packages(prefix, ["pygame"])
            if not self._probe_module_on_prefix(prefix, "pygame", probe_env):
                self.logger.warning(
                    "pygame could not be installed in the host Python. "
                    "The built executable may fail to run. "
                    "Install pygame manually: pip install pygame"
                )

        launcher_path = context.metadata.get("desktop_launcher_path")
        if not launcher_path or not os.path.exists(launcher_path):
            raise RuntimeError("Desktop launcher was not generated.")
        build_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dist_path = os.path.join(context.output_path, "dist", build_stamp)
        work_path = os.path.join(context.output_path, "build_pyinstaller", build_stamp)
        spec_path = os.path.join(context.output_path, "spec", build_stamp)
        os.makedirs(dist_path, exist_ok=True)
        os.makedirs(work_path, exist_ok=True)
        os.makedirs(spec_path, exist_ok=True)
        game_name = self._read_game_name(context.project_path) or "AxisPyGame"
        game_icon = self._read_game_icon_path(context.project_path)
        pyinstaller_icon = self._prepare_platform_icon(game_icon, context.output_path, build_stamp)
        pyinstaller_args = [
            *pyinstaller_cmd,
            "--noconfirm",
            "--clean",
            "--name",
            game_name,
            "--distpath",
            dist_path,
            "--workpath",
            work_path,
            "--specpath",
            spec_path,
            "--windowed",
            "--paths",
            context.output_path,
            "--paths",
            self._engine_root(),
            "--hidden-import",
            "pygame",
            "--hidden-import",
            "pygame.base",
            "--hidden-import",
            "pygame.constants",
            "--hidden-import",
            "pygame.rect",
            "--hidden-import",
            "pygame.rwobject",
            "--hidden-import",
            "pygame.surflock",
            "--hidden-import",
            "pygame.color",
            "--hidden-import",
            "pygame.bufferproxy",
            "--hidden-import",
            "pygame.math",
            "--hidden-import",
            "pygame.pixelcopy",
            "--collect-all",
            "pygame",
            # 3D stack: moderngl + glcontext (native GL), numpy, pygltflib
            *(
                arg
                for mod in ("moderngl", "glcontext", "numpy", "pygltflib")
                if importlib.util.find_spec(mod) is not None
                for arg in ("--hidden-import", mod)
            ),
            *(
                ["--collect-all", "glcontext"]
                if importlib.util.find_spec("glcontext") is not None else []
            ),
            *(
                ["--collect-submodules", "moderngl"]
                if importlib.util.find_spec("moderngl") is not None else []
            ),
            "--exclude-module",
            "PyQt5",
            "--exclude-module",
            "PySide2",
            "--exclude-module",
            "PySide6",
        ]
        # Platform-specific PyInstaller args
        if self.target_os == "macos":
            bundle_id = f"com.axispy.{game_name.lower()}"
            pyinstaller_args.extend(["--osx-bundle-identifier", bundle_id])
        if pyinstaller_icon:
            pyinstaller_args.extend(["--icon", pyinstaller_icon])
        for data_path in ("project", "core", "plugins"):
            absolute_data_path = os.path.join(context.output_path, data_path)
            if os.path.exists(absolute_data_path):
                pyinstaller_args.extend(["--add-data", f"{absolute_data_path}{os.pathsep}{data_path}"])
        pyinstaller_args.append(launcher_path)
        log_path = os.path.join(context.output_path, f"pyinstaller_build_{build_stamp}.log")
        result = subprocess.run(
            pyinstaller_args,
            cwd=context.output_path,
            check=False,
            capture_output=True,
            text=True,
            env=self._tool_env()
        )
        retried_after_repair = False
        if result.returncode != 0:
            combined_probe = (result.stdout or "") + "\n" + (result.stderr or "")
            if self._has_cryptography_hook_failure(combined_probe):
                if self._repair_pyinstaller_cryptography_host(pyinstaller_cmd):
                    retried_after_repair = True
                    result = subprocess.run(
                        pyinstaller_args,
                        cwd=context.output_path,
                        check=False,
                        capture_output=True,
                        text=True,
                        env=self._tool_env()
                    )
        combined_output = ""
        if result.stdout:
            combined_output += result.stdout
        if result.stderr:
            if combined_output:
                combined_output += "\n"
            combined_output += result.stderr
        with open(log_path, "w", encoding="utf-8") as log_file:
            log_file.write(combined_output)
        if result.returncode != 0:
            tail_lines = [line for line in combined_output.splitlines() if line.strip()][-20:]
            tail_text = "\n".join(tail_lines)
            hint = ""
            if self._has_cryptography_hook_failure(combined_output):
                hint = (
                    "\n\nDetected cryptography hook failure in the external Python environment.\n"
                    "Run on the host Python:\n"
                    "  python -m pip install --upgrade --force-reinstall cryptography pyinstaller-hooks-contrib"
                )
                if retried_after_repair:
                    hint += "\nAutomatic repair was attempted once but the host environment is still failing."
            raise RuntimeError(
                "PyInstaller build failed.\n"
                f"Target OS: {self.target_os}\n"
                f"Interpreter: {sys.executable}\n"
                f"Log: {log_path}\n"
                f"Last output lines:\n{tail_text}{hint}"
            )
        context.metadata["desktop_dist_path"] = dist_path
        context.metadata["desktop_executable_name"] = game_name
        context.metadata["desktop_icon_path"] = game_icon
        context.metadata["desktop_pyinstaller_icon_path"] = pyinstaller_icon
        context.metadata["desktop_target_os"] = self.target_os
        context.metadata["pyinstaller_log_path"] = log_path
        return context

    def export_with_pyinstaller_wsl(self, project_path: str, output_path: str):
        """Build a Linux desktop binary inside WSL (Windows hosts only)."""
        if self.target_os != "linux":
            raise RuntimeError("WSL PyInstaller export only supports the Linux target.")
        if platform.system() != "Windows":
            raise RuntimeError("WSL PyInstaller export requires a Windows host.")

        self.progress_value = 2
        self.progress_message = "Preparing desktop export..."
        context = self.export(project_path, output_path)
        self.progress_value = 10
        self.progress_message = "Preparing Linux build..."

        from export.mobile_wsl import (
            WslAndroidEnvironment,
            WslCancelled,
            WSL_DESKTOP_VENV_DIR,
            ensure_distro,
            windows_path_to_wsl,
        )
        try:
            wsl_env = WslAndroidEnvironment(
                logger=self.logger,
                progress_cb=self._set_progress,
                activity_cb=self._note_activity,
            )
            distro = ensure_distro(
                wsl_env, context.project_path, self.cancelled, context.output_path
            )
            self.progress_value = max(self.progress_value, 15)
            self._set_progress("Checking WSL desktop build environment...")
            self._begin_activity_phase(15, 30)
            wsl_env.ensure_desktop_ready(
                self.cancelled, distro, context.output_path
            )
        except WslCancelled as exc:
            raise ExportCancelled(str(exc)) from exc

        launcher_path = context.metadata.get("desktop_launcher_path")
        if not launcher_path or not os.path.exists(launcher_path):
            raise RuntimeError("Desktop launcher was not generated.")

        build_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dist_path = os.path.join(context.output_path, "dist", build_stamp)
        work_path = os.path.join(context.output_path, "build_pyinstaller", build_stamp)
        spec_path = os.path.join(context.output_path, "spec", build_stamp)
        for path in (dist_path, work_path, spec_path):
            os.makedirs(path, exist_ok=True)

        game_name = self._read_game_name(context.project_path) or "AxisPyGame"
        game_icon = self._read_game_icon_path(context.project_path)
        pyinstaller_icon = self._prepare_platform_icon(
            game_icon, context.output_path, build_stamp
        )

        wsl_out = windows_path_to_wsl(context.output_path)
        pyinstaller_args = [
            "pyinstaller",
            "--noconfirm",
            "--clean",
            "--name", game_name,
            "--distpath", windows_path_to_wsl(dist_path),
            "--workpath", windows_path_to_wsl(work_path),
            "--specpath", windows_path_to_wsl(spec_path),
            "--windowed",
            "--paths", wsl_out,
            "--paths", windows_path_to_wsl(self._engine_root()),
            "--hidden-import", "pygame",
            "--hidden-import", "pygame.base",
            "--hidden-import", "pygame.constants",
            "--hidden-import", "pygame.rect",
            "--hidden-import", "pygame.rwobject",
            "--hidden-import", "pygame.surflock",
            "--hidden-import", "pygame.color",
            "--hidden-import", "pygame.bufferproxy",
            "--hidden-import", "pygame.math",
            "--hidden-import", "pygame.pixelcopy",
            "--collect-all", "pygame",
            # 3D stack — all installed in the WSL desktop venv
            "--hidden-import", "moderngl",
            "--hidden-import", "glcontext",
            "--hidden-import", "numpy",
            "--hidden-import", "pygltflib",
            "--collect-all", "glcontext",
            "--collect-submodules", "moderngl",
            "--exclude-module", "PyQt5",
            "--exclude-module", "PySide2",
            "--exclude-module", "PySide6",
        ]
        if pyinstaller_icon:
            pyinstaller_args.extend(["--icon", windows_path_to_wsl(pyinstaller_icon)])
        for data_path in ("project", "core", "plugins"):
            absolute_data_path = os.path.join(context.output_path, data_path)
            if os.path.exists(absolute_data_path):
                pyinstaller_args.extend([
                    "--add-data",
                    f"{windows_path_to_wsl(absolute_data_path)}:{data_path}",
                ])
        pyinstaller_args.append(windows_path_to_wsl(launcher_path))

        script_lines = [
            "#!/bin/bash",
            "set -e",
            "git config --global --add safe.directory '*' 2>/dev/null || true",
            f"cd {shlex.quote(wsl_out)}",
            f'source "{WSL_DESKTOP_VENV_DIR}/bin/activate"',
            " ".join(shlex.quote(arg) for arg in pyinstaller_args),
            "",
        ]
        script_text = "\n".join(script_lines)
        script_path = os.path.join(
            context.output_path, f"pyinstaller_wsl_{build_stamp}.sh"
        )
        with open(script_path, "w", encoding="utf-8", newline="\n") as file:
            file.write(script_text)

        self._begin_activity_phase(32, 95)
        log_path = os.path.join(
            context.output_path, f"pyinstaller_wsl_{build_stamp}.log"
        )
        self._set_progress("PyInstaller building Linux binary inside WSL...")
        try:
            result = wsl_env.run(
                self.cancelled, distro, script_text, log_path,
                kill_match="pyinstaller",
            )
        except WslCancelled as exc:
            raise ExportCancelled(str(exc)) from exc

        if result["returncode"] != 0:
            tail_text = ""
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as log_file:
                    tail_lines = [
                        l for l in log_file.read().splitlines() if l.strip()
                    ][-20:]
                    tail_text = "\n".join(tail_lines)
            except OSError:
                pass
            raise RuntimeError(
                "PyInstaller Linux build failed inside WSL.\n"
                f"WSL distro: {distro}\n"
                f"Script: {script_path}\n"
                f"Log: {log_path}\n"
                f"Last output:\n{tail_text}"
            )

        context.metadata["desktop_dist_path"] = dist_path
        context.metadata["desktop_executable_name"] = game_name
        context.metadata["desktop_icon_path"] = game_icon
        context.metadata["desktop_pyinstaller_icon_path"] = pyinstaller_icon
        context.metadata["desktop_target_os"] = self.target_os
        context.metadata["pyinstaller_log_path"] = log_path
        context.metadata["pyinstaller_wsl_script"] = script_path
        context.metadata["desktop_wsl_distro"] = distro
        self.logger.info(
            "PyInstaller WSL build complete",
            dist_path=dist_path,
            distro=distro,
        )
        return context

    def _copy_project_payload(self, context: BuildContext):
        project_payload = os.path.join(context.output_path, "project")
        if os.path.exists(project_payload):
            shutil.rmtree(project_payload)
        project_root = os.path.abspath(context.project_path)

        shutil.copytree(
            project_root,
            project_payload,
            ignore=_payload_ignore(context.output_path),
        )
        pruned_count = self._prune_images_if_atlas_ready(project_payload)
        context.metadata["pruned_source_images_count"] = pruned_count

    def _resolve_entry_scene(self, context: BuildContext):
        configured = self._read_entry_scene(context.project_path)
        if configured:
            configured_path = os.path.join(context.project_path, configured)
            if os.path.exists(configured_path):
                return configured
        for root, _, files in os.walk(context.project_path):
            for filename in sorted(files):
                if filename.lower().endswith(".scn"):
                    scene_full = os.path.join(root, filename)
                    return os.path.relpath(scene_full, context.project_path).replace("\\", "/")
        return ""

    def _read_entry_scene(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            entry_scene = str(data.get("entry_scene", "")).strip()
            if not entry_scene:
                return ""
            return _to_native_path(entry_scene)
        except Exception:
            return ""

    def _read_game_name(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            name = str(data.get("game_name", "")).strip()
            if not name:
                return ""
            sanitized = "".join(ch for ch in name if ch.isalnum() or ch in ("_", "-"))
            return sanitized or ""
        except Exception:
            return ""

    def _prepare_platform_icon(self, icon_path: str, output_path: str, build_stamp: str):
        """Convert game icon to the correct format for the target OS.
        Windows: .ico, macOS: .icns, Linux: .png (PyInstaller accepts .png).
        """
        if not icon_path:
            return ""
        extension = os.path.splitext(icon_path)[1].lower()

        # Windows — needs .ico
        if self.target_os == "windows":
            if extension == ".ico":
                return icon_path
            if importlib.util.find_spec("PIL") is None:
                self.logger.warning("Game icon skipped (Pillow not installed)", icon_path=icon_path)
                return ""
            try:
                from PIL import Image
                converted = os.path.join(output_path, f"icon_{build_stamp}.ico")
                with Image.open(icon_path) as img:
                    img.save(
                        converted,
                        format="ICO",
                        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
                    )
                if os.path.exists(converted):
                    return converted
            except Exception as error:
                self.logger.warning("Failed to convert icon to .ico", icon_path=icon_path, error=str(error))
            return ""

        # macOS — needs .icns
        if self.target_os == "macos":
            if extension == ".icns":
                return icon_path
            if importlib.util.find_spec("PIL") is None:
                self.logger.warning("Game icon skipped (Pillow not installed)", icon_path=icon_path)
                return ""
            try:
                from PIL import Image
                converted = os.path.join(output_path, f"icon_{build_stamp}.icns")
                with Image.open(icon_path) as img:
                    # macOS .icns needs specific sizes; Pillow saves the largest
                    resized = img.resize((1024, 1024), Image.Resampling.LANCZOS)
                    resized.save(converted, format="ICNS")
                if os.path.exists(converted):
                    return converted
            except Exception as error:
                self.logger.warning("Failed to convert icon to .icns", icon_path=icon_path, error=str(error))
            return ""

        # Linux — .png works directly with PyInstaller
        if self.target_os == "linux":
            if extension == ".png":
                return icon_path
            if importlib.util.find_spec("PIL") is None:
                self.logger.warning("Game icon skipped (Pillow not installed)", icon_path=icon_path)
                return ""
            try:
                from PIL import Image
                converted = os.path.join(output_path, f"icon_{build_stamp}.png")
                with Image.open(icon_path) as img:
                    resized = img.resize((256, 256), Image.Resampling.LANCZOS)
                    resized.save(converted, format="PNG")
                if os.path.exists(converted):
                    return converted
            except Exception as error:
                self.logger.warning("Failed to convert icon to .png", icon_path=icon_path, error=str(error))
            return ""

        return ""


class MobileExporter(Exporter):
    platform = "mobile"

    def __init__(self, build_mode: str = "release", output_format: str = "apk"):
        self.output_format = output_format.lower()  # "apk" or "aab"
        super().__init__(build_mode=build_mode)

    def _build_context(self, project_path: str, output_path: str):
        context = super()._build_context(project_path, output_path)
        context.output_path = os.path.join(context.output_path, "android")
        return context

    def _copy_runtime(self, context: BuildContext):
        super()._copy_runtime(context)
        self._copy_project_payload(context)

    def _copy_project_payload(self, context: BuildContext):
        project_payload = os.path.join(context.output_path, "project")
        if os.path.exists(project_payload):
            shutil.rmtree(project_payload)
        project_root = os.path.abspath(context.project_path)

        shutil.copytree(
            project_root,
            project_payload,
            ignore=_payload_ignore(context.output_path),
        )
        pruned_count = self._prune_images_if_atlas_ready(project_payload)
        context.metadata["pruned_source_images_count"] = pruned_count

    def _read_android_config(self, project_path: str) -> dict:
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return {}
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("android", {})
        except Exception:
            return {}

    def _write_platform_template(self, context: BuildContext):
        super()._write_platform_template(context)
        android_cfg = self._read_android_config(context.project_path)
        game_name = self._read_game_name(context.project_path) or "AxisPyGame"
        game_version = self._read_game_version(context.project_path) or "1.0.0"
        entry_scene = self._resolve_entry_scene(context)
        game_icon = self._read_game_icon_path(context.project_path)

        package_name = android_cfg.get("package_name", "com.axispy.mygame")
        version_code = int(android_cfg.get("version_code", 1))
        min_sdk = int(android_cfg.get("min_sdk", 21))
        target_sdk = int(android_cfg.get("target_sdk", 33))
        ndk_api = int(android_cfg.get("ndk_api", 21))
        orientation = android_cfg.get("orientation", "landscape")
        fullscreen = bool(android_cfg.get("fullscreen", True))
        permissions_list = android_cfg.get("permissions", ["INTERNET"])
        if isinstance(permissions_list, list):
            permissions_str = ",".join(permissions_list)
        else:
            permissions_str = "INTERNET"
        python_deps = android_cfg.get("python_dependencies", "").strip()
        sdk_path = android_cfg.get("sdk_path", "")
        ndk_path = android_cfg.get("ndk_path", "")

        # Build requirements (default engine dependencies always included)
        requirements = "python3,kivy,pygame==2.5.2,websockets,pywebview,aiortc"
        if python_deps:
            requirements += "," + python_deps

        # Write mobile launcher (main.py for Buildozer)
        launcher_path = os.path.join(context.output_path, "main.py")
        with open(launcher_path, "w", encoding="utf-8") as f:
            f.write("import os\n")
            f.write("import sys\n")
            f.write("base_dir = os.path.dirname(os.path.abspath(__file__))\n")
            f.write("sys.path.insert(0, base_dir)\n")
            f.write("project_root = os.path.join(base_dir, 'project')\n")
            f.write("os.environ['AXISPY_PROJECT_PATH'] = project_root\n")
            f.write("from core.player import run\n")
            if entry_scene:
                f.write(f"scene_path = os.path.join(project_root, {repr(entry_scene)})\n")
                f.write("run(scene_path)\n")
            else:
                f.write("run(None)\n")
        context.metadata["mobile_launcher_path"] = launcher_path

        # Write buildozer.spec
        spec_path = os.path.join(context.output_path, "buildozer.spec")
        spec_lines = [
            "[app]",
            f"title = {game_name}",
            f"package.name = {package_name.rsplit('.', 1)[-1]}",
            f"package.domain = {'.'.join(package_name.rsplit('.', 1)[:-1]) or 'com.axispy'}",
            "source.dir = .",
            "source.include_exts = py,png,jpg,jpeg,bmp,gif,webp,wav,ogg,mp3,json,scn,cfg,config,txt,ttf,otf,fnt",
            "source.exclude_dirs = build,dist,.buildozer,__pycache__,.git",
            f"version = {game_version}",
            f"requirements = {requirements}",
            f"android.minapi = {min_sdk}",
            f"android.api = {target_sdk}",
            f"android.ndk_api = {ndk_api}",
            f"orientation = {orientation}",
            f"fullscreen = {'1' if fullscreen else '0'}",
            f"android.permissions = {permissions_str}",
            f"android.archs = arm64-v8a,armeabi-v7a",
            f"android.numeric_version = {version_code}",
        ]

        if game_icon:
            # Copy icon into export dir
            icon_dest = os.path.join(context.output_path, "icon.png")
            try:
                if os.path.exists(game_icon):
                    shutil.copy2(game_icon, icon_dest)
                    spec_lines.append(f"icon.filename = icon.png")
            except Exception:
                pass

        if sdk_path:
            spec_lines.append(f"android.sdk_path = {sdk_path}")
        if ndk_path:
            spec_lines.append(f"android.ndk_path = {ndk_path}")

        # Signing configuration
        keystore_path = android_cfg.get("keystore_path", "")
        keystore_alias = android_cfg.get("keystore_alias", "")
        keystore_password = android_cfg.get("keystore_password", "")

        if keystore_path and keystore_alias:
            spec_lines.append(f"android.keystore = {keystore_path}")
            spec_lines.append(f"android.keyalias = {keystore_alias}")
            if keystore_password:
                spec_lines.append(f"android.keystore_password = {keystore_password}")
                spec_lines.append(f"android.keyalias_password = {keystore_password}")

        # AAB support
        if self.output_format == "aab":
            spec_lines.append("android.aab = True")

        spec_lines.append("")  # trailing newline
        spec_lines.append("[buildozer]")
        spec_lines.append("log_level = 2")
        spec_lines.append("warn_on_root = 1")
        spec_lines.append("")

        with open(spec_path, "w", encoding="utf-8") as f:
            f.write("\n".join(spec_lines))

        context.metadata["buildozer_spec"] = spec_path
        context.metadata["mobile_output_format"] = self.output_format
        context.metadata["mobile_package_name"] = package_name
        context.metadata["mobile_entry_scene"] = entry_scene

        # Write build manifest
        manifest = {
            "game_name": game_name,
            "package_name": package_name,
            "version": game_version,
            "version_code": version_code,
            "output_format": self.output_format,
            "min_sdk": min_sdk,
            "target_sdk": target_sdk,
            "orientation": orientation,
            "build_mode": context.build_mode,
            "permissions": permissions_list,
            "has_keystore": bool(keystore_path and keystore_alias)
        }
        manifest_path = os.path.join(context.output_path, "build_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        context.metadata["mobile_manifest_path"] = manifest_path

    def _resolve_entry_scene(self, context: BuildContext):
        configured = self._read_entry_scene(context.project_path)
        if configured:
            configured_path = os.path.join(context.project_path, configured)
            if os.path.exists(configured_path):
                return configured
        for root, _, files in os.walk(context.project_path):
            for filename in sorted(files):
                if filename.lower().endswith(".scn"):
                    scene_full = os.path.join(root, filename)
                    return os.path.relpath(scene_full, context.project_path).replace("\\", "/")
        return ""

    def _read_entry_scene(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return _to_native_path(str(data.get("entry_scene", "")).strip()) if data.get("entry_scene") else ""
        except Exception:
            return ""

    def _read_game_name(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            name = str(data.get("game_name", "")).strip()
            return name or ""
        except Exception:
            return ""

    def _read_game_version(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return str(data.get("version", "1.0.0")).strip()
        except Exception:
            return "1.0.0"

    def _read_game_icon_path(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            icon = str(data.get("game_icon", "")).strip()
            if not icon:
                return ""
            return _resolve_project_asset(icon, project_path)
        except Exception:
            return ""

    def export_with_buildozer(self, project_path: str, output_path: str):
        self.progress_value = 2
        self.progress_message = "Preparing mobile export..."
        context = self.export(project_path, output_path)
        self.progress_value = 10
        self.progress_message = "Preparing Android build..."

        build_action = "release" if self.build_mode == "release" else "debug"

        # ── Windows: buildozer runs inside auto-provisioned WSL ──
        if platform.system() == "Windows":
            from export.mobile_wsl import (
                WslAndroidEnvironment,
                WslCancelled,
                WslNotAvailableError,
            )

            try:
                wsl_env = WslAndroidEnvironment(
                    logger=self.logger,
                    progress_cb=self._set_progress,
                    activity_cb=self._note_activity,
                )
                installed, distros = wsl_env.detect()
                self.progress_value = max(self.progress_value, 12)
                if not installed or not distros:
                    self._begin_activity_phase(12, 22)
                    distros = wsl_env.install(self.cancelled, context.output_path) or distros
                distro = wsl_env.resolve_distro(context.project_path, self.cancelled)
                if not distro and distros:
                    distro = distros[0]
                if not distro:
                    raise WslNotAvailableError(
                        "WSL is installed but no usable distribution was found.\n"
                        "Install one with 'wsl --install -d Ubuntu', then run the export again."
                    )

                self.progress_value = max(self.progress_value, 24)
                self._set_progress("Checking WSL Android build environment...")
                self._begin_activity_phase(24, 32)
                wsl_env.ensure_ready(self.cancelled, distro, context.output_path)

                spec_path = context.metadata.get("buildozer_spec", "")
                formats = self._mobile_build_formats()
                artifacts: dict[str, str] = {}
                log_paths: dict[str, str] = {}
                span = 95.0 - 32.0
                for i, fmt in enumerate(formats):
                    phase_start = 32.0 + span * i / len(formats)
                    phase_end = 32.0 + span * (i + 1) / len(formats)
                    self._begin_activity_phase(phase_start, phase_end)
                    self._apply_mobile_output_format(spec_path, fmt)
                    log_path = os.path.join(
                        context.output_path, f"buildozer_{build_action}_{fmt}.log"
                    )
                    self._set_progress(
                        f"Buildozer android {build_action} ({fmt.upper()}) inside WSL..."
                    )
                    result = wsl_env.build(
                        self.cancelled, context.output_path, build_action, distro, log_path
                    )
                    rc = result["returncode"]
                    log_path = result["log_path"]
                    if rc != 0:
                        tail_text = ""
                        try:
                            with open(log_path, "r", encoding="utf-8", errors="replace") as log_file:
                                tail_lines = [l for l in log_file.read().splitlines() if l.strip()][-20:]
                                tail_text = "\n".join(tail_lines)
                        except OSError:
                            pass
                        raise RuntimeError(
                            f"Buildozer {build_action} ({fmt.upper()}) build failed inside WSL.\n"
                            f"WSL distro: {distro}\n"
                            f"Log: {log_path}\n"
                            f"Last output:\n{tail_text}"
                        )
                    artifacts[fmt] = self._find_mobile_artifact(context, fmt)
                    log_paths[fmt] = log_path
            except WslCancelled as exc:
                raise ExportCancelled(str(exc)) from exc

            primary_fmt = "aab" if "aab" in artifacts and self.build_mode == "release" else "apk"
            context.metadata["buildozer_log_path"] = log_paths.get(primary_fmt, "")
            context.metadata["mobile_build_logs"] = log_paths
            context.metadata["mobile_artifact_path"] = artifacts.get(primary_fmt, "")
            context.metadata["mobile_artifacts"] = artifacts
            context.metadata["mobile_build_action"] = build_action
            context.metadata["mobile_wsl_distro"] = distro
            self.logger.info(
                "Buildozer build complete (WSL)",
                artifacts=artifacts,
                distro=distro,
            )
            return context

        # ── Linux / macOS: run buildozer directly ──
        self._check_linux_build_deps()
        buildozer_cmd = self._resolve_module_command("buildozer")
        if buildozer_cmd is None:
            if getattr(sys, "frozen", False):
                raise RuntimeError(
                    "Buildozer export from the packaged editor requires an external Python with buildozer.\n"
                    "Install Python + buildozer and ensure 'python -m buildozer --version' works,\n"
                    "or set AXISPY_HOST_PYTHON to that interpreter path."
                )
            raise RuntimeError(
                "Buildozer is not installed or not found.\n"
                "Install it with: pip install buildozer cython\n"
                "You also need: sudo apt install build-essential git zip unzip "
                "openjdk-17-jdk autoconf libtool pkg-config zlib1g-dev libncurses5-dev "
                "libncursesw5-dev cmake libffi-dev libssl-dev"
            )

        # Ensure cython is installed in the same environment as buildozer
        self._ensure_buildozer_companions(buildozer_cmd)
        self.progress_value = 25

        build_env = self._tool_env()
        # Ensure the Python prefix's bin dir and user scripts dir are on
        # PATH so buildozer can find pip-installed CLI tools like cython.
        extra_dirs = []
        prefix = self._python_prefix_from_module_command(buildozer_cmd)
        if prefix:
            extra_dirs.append(os.path.dirname(os.path.abspath(prefix[0])))
        user_bin = os.path.join(os.path.expanduser("~"), ".local", "bin")
        if os.path.isdir(user_bin):
            extra_dirs.append(user_bin)
        current_path = build_env.get("PATH", "")
        path_parts = current_path.split(os.pathsep)
        for d in extra_dirs:
            if d not in path_parts:
                current_path = d + os.pathsep + current_path
        build_env["PATH"] = current_path

        self.logger.info(
            "Starting Buildozer",
            action=build_action,
            formats=self._mobile_build_formats(),
            cwd=context.output_path
        )

        spec_path = context.metadata.get("buildozer_spec", "")
        formats = self._mobile_build_formats()
        artifacts: dict[str, str] = {}
        log_paths: dict[str, str] = {}
        span = 95.0 - 25.0
        for i, fmt in enumerate(formats):
            phase_start = 25.0 + span * i / len(formats)
            phase_end = 25.0 + span * (i + 1) / len(formats)
            self._begin_activity_phase(phase_start, phase_end)
            self._apply_mobile_output_format(spec_path, fmt)
            log_path = os.path.join(
                context.output_path, f"buildozer_{build_action}_{fmt}.log"
            )
            self._set_progress(f"Buildozer android {build_action} ({fmt.upper()})...")
            rc, combined = self._run_buildozer_native(
                context, buildozer_cmd, build_env, build_action, log_path
            )
            if rc != 0:
                tail_lines = [l for l in combined.splitlines() if l.strip()][-20:]
                tail_text = "\n".join(tail_lines)
                raise RuntimeError(
                    f"Buildozer {build_action} ({fmt.upper()}) build failed.\n"
                    f"Log: {log_path}\n"
                    f"Last output:\n{tail_text}"
                )
            artifacts[fmt] = self._find_mobile_artifact(context, fmt)
            log_paths[fmt] = log_path

        primary_fmt = "aab" if "aab" in artifacts and self.build_mode == "release" else "apk"
        context.metadata["buildozer_log_path"] = log_paths.get(primary_fmt, "")
        context.metadata["mobile_build_logs"] = log_paths
        context.metadata["mobile_artifact_path"] = artifacts.get(primary_fmt, "")
        context.metadata["mobile_artifacts"] = artifacts
        context.metadata["mobile_build_action"] = build_action
        self.logger.info(
            "Buildozer build complete",
            artifacts=artifacts,
        )
        return context

    def _run_buildozer_native(self, context, buildozer_cmd, build_env,
                              build_action, log_path):
        """Run ``buildozer android <action>`` natively; returns (rc, output)."""
        _ansi_re = re.compile(r'\x1b\[[0-9;]*m')

        proc = subprocess.Popen(
            [*buildozer_cmd, "android", build_action],
            cwd=context.output_path,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=build_env,
        )

        # Feed automatic "yes" responses to accept Android SDK licenses,
        # then close stdin so the process never blocks waiting for input.
        try:
            assert proc.stdin is not None
            proc.stdin.write(("y\n") * 50)
            proc.stdin.flush()
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        def _drain_stderr():
            assert proc.stderr is not None
            for line in proc.stderr:
                stderr_lines.append(line)
                stripped = _ansi_re.sub('', line).strip()
                if stripped:
                    self.logger.info(stripped)
                    self._note_activity(stripped)

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        assert proc.stdout is not None
        for line in proc.stdout:
            stdout_lines.append(line)
            stripped = _ansi_re.sub('', line).strip()
            if stripped:
                self.logger.info(stripped)
                self._note_activity(stripped)

        proc.wait()
        stderr_thread.join(timeout=5)

        combined = "".join(stdout_lines)
        if stderr_lines:
            if combined:
                combined += "\n"
            combined += "".join(stderr_lines)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(combined)
        return proc.returncode, combined


    def _mobile_build_formats(self):
        """Artifact formats to build: debug -> APK; release -> AAB + APK."""
        if self.build_mode == "debug" or self.output_format == "apk":
            return ["apk"]
        if self.output_format == "aab":
            return ["aab"]
        return ["aab", "apk"]

    def _apply_mobile_output_format(self, spec_path: str, output_format: str):
        """Toggle ``android.aab`` inside the generated buildozer.spec."""
        if not spec_path or not os.path.exists(spec_path):
            return
        with open(spec_path, "r", encoding="utf-8") as file:
            lines = file.read().splitlines()
        lines = [l for l in lines if l.strip() != "android.aab = True"]
        if output_format == "aab":
            idx = next(
                (i for i, l in enumerate(lines) if l.strip() == "[buildozer]"),
                len(lines),
            )
            lines.insert(idx, "android.aab = True")
        with open(spec_path, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")

    def _find_mobile_artifact(self, context: BuildContext, output_format: str = ""):
        bin_dir = os.path.join(context.output_path, "bin")
        if not os.path.isdir(bin_dir):
            return ""
        fmt = output_format or self.output_format
        ext = ".aab" if fmt == "aab" else ".apk"
        for fname in sorted(os.listdir(bin_dir), reverse=True):
            if fname.endswith(ext):
                return os.path.join(bin_dir, fname)
        for fname in sorted(os.listdir(bin_dir), reverse=True):
            if fname.endswith(".apk") or fname.endswith(".aab"):
                return os.path.join(bin_dir, fname)
        return ""

    def _ensure_buildozer_companions(self, buildozer_cmd: list[str]):
        prefix = self._python_prefix_from_module_command(buildozer_cmd)
        if not prefix:
            return
        # Check if cython CLI is already reachable
        env = self._tool_env()
        bin_dir = os.path.dirname(os.path.abspath(prefix[0]))
        user_bin = os.path.join(os.path.expanduser("~"), ".local", "bin")
        check_path = env.get("PATH", "")
        for d in (bin_dir, user_bin):
            if d not in check_path.split(os.pathsep):
                check_path = d + os.pathsep + check_path
        env["PATH"] = check_path
        try:
            probe = subprocess.run(
                ["cython", "--version"],
                check=False, capture_output=True, text=True, timeout=10, env=env,
            )
            if probe.returncode == 0:
                return
        except Exception:
            pass
        # Install cython into the same prefix
        self._install_host_packages(prefix, ["cython"])

    def _check_linux_build_deps(self):
        if platform.system() != "Linux":
            return
        required_pkgs = [
            "zlib1g-dev", "libffi-dev", "libssl-dev", "autoconf", "libtool",
            "pkg-config", "libncurses5-dev", "libncursesw5-dev", "cmake",
            "build-essential", "zip", "unzip", "git",
        ]
        missing = []
        for pkg in required_pkgs:
            try:
                result = subprocess.run(
                    ["dpkg", "-s", pkg],
                    check=False, capture_output=True, text=True, timeout=5,
                )
                if result.returncode != 0:
                    missing.append(pkg)
            except Exception:
                missing.append(pkg)
        if missing:
            raise RuntimeError(
                "Missing system packages required by Buildozer:\n"
                f"  {' '.join(missing)}\n\n"
                "Install them with:\n"
                f"  sudo apt-get install -y {' '.join(missing)}"
            )


class ServerExporter(Exporter):
    platform = "server"

    def __init__(self, build_mode: str = "release", target_os: str = ""):
        self.target_os = target_os.lower() if target_os else platform.system().lower()
        super().__init__(build_mode=build_mode)

    def _build_context(self, project_path: str, output_path: str):
        context = super()._build_context(project_path, output_path)
        # Append target OS subfolder: build/server/windows, build/server/linux
        context.output_path = os.path.join(context.output_path, self.target_os)
        return context

    def _copy_runtime(self, context: BuildContext):
        super()._copy_runtime(context)
        self._copy_project_payload(context)

    def _write_platform_template(self, context: BuildContext):
        super()._write_platform_template(context)
        entry_scene = self._resolve_entry_scene(context)
        tick_rate = self._read_server_tick_rate(context.project_path)

        # Write headless launcher
        launcher_path = os.path.join(context.output_path, "server_launcher.py")
        with open(launcher_path, "w", encoding="utf-8") as file:
            file.write("#!/usr/bin/env python3\n")
            file.write("import os\n")
            file.write("import sys\n")
            file.write("base_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))\n")
            file.write("search_paths = [base_dir, os.path.join(base_dir, '_internal')]\n")
            file.write("meipass = getattr(sys, '_MEIPASS', '')\n")
            file.write("if meipass:\n")
            file.write("    search_paths.append(meipass)\n")
            file.write("for candidate in search_paths:\n")
            file.write("    if candidate and os.path.exists(candidate) and candidate not in sys.path:\n")
            file.write("        sys.path.insert(0, candidate)\n")
            file.write("project_root = os.path.join(base_dir, 'project')\n")
            file.write("if not os.path.exists(project_root) and meipass:\n")
            file.write("    project_root = os.path.join(meipass, 'project')\n")
            file.write("os.environ['AXISPY_PROJECT_PATH'] = project_root\n")
            file.write("from core.headless_server import run_headless\n")
            if entry_scene:
                file.write(f"scene_path = os.path.join(project_root, {repr(entry_scene)})\n")
            else:
                file.write("scene_path = None\n")
            file.write(f"tick_rate = {tick_rate}\n")
            file.write("run_headless(scene_path, tick_rate=tick_rate, verbose=True)\n")

        context.metadata["server_launcher_path"] = launcher_path
        context.metadata["server_entry_scene"] = entry_scene
        context.metadata["server_tick_rate"] = tick_rate

        # Write server manifest
        server_manifest_path = os.path.join(context.output_path, "server_manifest.json")
        server_manifest = {
            "platform": context.platform,
            "target_os": self.target_os,
            "mode": context.build_mode,
            "entrypoint": "core.headless_server",
            "launcher": "server_launcher.py",
            "tick_rate": tick_rate,
            "entry_scene": entry_scene,
            "network_profile": "headless"
        }
        with open(server_manifest_path, "w", encoding="utf-8") as file:
            json.dump(server_manifest, file, indent=2)
        context.metadata["server_manifest_path"] = server_manifest_path

        # Write convenience run scripts
        self._write_run_scripts(context)

    def _write_run_scripts(self, context: BuildContext):
        """Generate platform-specific run scripts."""
        # Bash script (Linux/macOS)
        bash_path = os.path.join(context.output_path, "start_server.sh")
        with open(bash_path, "w", encoding="utf-8", newline="\n") as file:
            file.write("#!/bin/bash\n")
            file.write("SCRIPT_DIR=\"$(cd \"$(dirname \"${BASH_SOURCE[0]}\")\" && pwd)\"\n")
            file.write("cd \"$SCRIPT_DIR\"\n")
            file.write("echo \"Starting AxisPy Headless Server...\"\n")
            file.write("python3 server_launcher.py \"$@\"\n")
        context.metadata["server_bash_script"] = bash_path

        # Batch script (Windows)
        bat_path = os.path.join(context.output_path, "start_server.bat")
        with open(bat_path, "w", encoding="utf-8") as file:
            file.write("@echo off\n")
            file.write("cd /d \"%~dp0\"\n")
            file.write("echo Starting AxisPy Headless Server...\n")
            file.write("python server_launcher.py %*\n")
            file.write("pause\n")
        context.metadata["server_bat_script"] = bat_path

    def export_with_pyinstaller(self, project_path: str, output_path: str):
        """Build a standalone headless server executable using PyInstaller."""
        context = self.export(project_path, output_path)
        pyinstaller_cmd = self._resolve_module_command("PyInstaller")
        if pyinstaller_cmd is None:
            if getattr(sys, "frozen", False):
                raise RuntimeError(
                    "PyInstaller export from the packaged editor requires an external Python with PyInstaller.\n"
                    "Install Python + PyInstaller and ensure 'python -m PyInstaller --version' works,\n"
                    "or set AXISPY_HOST_PYTHON to that interpreter path."
                )
            raise RuntimeError(
                f"PyInstaller is not installed for interpreter '{sys.executable}'. "
                "Install it with: pip install pyinstaller"
            )
        # Ensure pygame is available in the host Python so --collect-all can find it
        prefix = self._python_prefix_from_module_command(pyinstaller_cmd)
        probe_env = self._tool_env()
        if not self._probe_module_on_prefix(prefix, "pygame", probe_env):
            self.logger.info("pygame not found in host Python, attempting install", prefix=prefix)
            self._install_host_packages(prefix, ["pygame"])

        launcher_path = context.metadata.get("server_launcher_path")
        if not launcher_path or not os.path.exists(launcher_path):
            raise RuntimeError("Server launcher was not generated.")

        build_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dist_path = os.path.join(context.output_path, "dist", build_stamp)
        work_path = os.path.join(context.output_path, "build_pyinstaller", build_stamp)
        spec_path = os.path.join(context.output_path, "spec", build_stamp)
        os.makedirs(dist_path, exist_ok=True)
        os.makedirs(work_path, exist_ok=True)
        os.makedirs(spec_path, exist_ok=True)

        game_name = self._read_game_name(context.project_path) or "AxisPyServer"
        server_name = game_name + "Server"

        pyinstaller_args = [
            *pyinstaller_cmd,
            "--noconfirm",
            "--clean",
            "--name",
            server_name,
            "--distpath",
            dist_path,
            "--workpath",
            work_path,
            "--specpath",
            spec_path,
            "--console",
            "--paths",
            context.output_path,
            "--paths",
            self._engine_root(),
            "--hidden-import",
            "pygame",
            "--hidden-import",
            "pygame.base",
            "--hidden-import",
            "pygame.constants",
            "--hidden-import",
            "pygame.rect",
            "--hidden-import",
            "pygame.rwobject",
            "--hidden-import",
            "pygame.surflock",
            "--hidden-import",
            "pygame.color",
            "--hidden-import",
            "pygame.bufferproxy",
            "--hidden-import",
            "pygame.math",
            "--hidden-import",
            "pygame.pixelcopy",
            "--hidden-import",
            "websockets",
        ]
        # Add data paths
        for data_dir in ("project", "core", "plugins"):
            abs_data = os.path.join(context.output_path, data_dir)
            if os.path.exists(abs_data):
                pyinstaller_args.extend(["--add-data", f"{abs_data}{os.pathsep}{data_dir}"])
        pyinstaller_args.append(launcher_path)

        log_path = os.path.join(context.output_path, f"pyinstaller_server_{build_stamp}.log")
        result = subprocess.run(
            pyinstaller_args,
            cwd=context.output_path,
            check=False,
            capture_output=True,
            text=True,
            env=self._tool_env()
        )
        if result.returncode != 0:
            combined_probe = (result.stdout or "") + "\n" + (result.stderr or "")
            if self._has_cryptography_hook_failure(combined_probe):
                if self._repair_pyinstaller_cryptography_host(pyinstaller_cmd):
                    result = subprocess.run(
                        pyinstaller_args,
                        cwd=context.output_path,
                        check=False,
                        capture_output=True,
                        text=True,
                        env=self._tool_env()
                    )
        combined_output = ""
        if result.stdout:
            combined_output += result.stdout
        if result.stderr:
            if combined_output:
                combined_output += "\n"
            combined_output += result.stderr

        if self.logger:
            self.logger.info(
                "PyInstaller build completed",
                returncode=result.returncode,
                output_lines=len(combined_output.splitlines()) if combined_output else 0,
            )

        with open(log_path, "w", encoding="utf-8") as log_f:
            log_f.write(combined_output)

        if result.returncode != 0:
            tail_lines = [line for line in combined_output.splitlines() if line.strip()][-20:]
            tail_text = "\n".join(tail_lines)
            raise RuntimeError(
                "PyInstaller server build failed.\n"
                f"Target OS: {self.target_os}\n"
                f"Interpreter: {sys.executable}\n"
                f"Log: {log_path}\n"
                f"Last output lines:\n{tail_text}"
            )

        context.metadata["server_dist_path"] = dist_path
        context.metadata["server_executable_name"] = server_name
        context.metadata["server_pyinstaller_log"] = log_path
        context.metadata["server_target_os"] = self.target_os
        return context

    def _copy_project_payload(self, context: BuildContext):
        project_payload = os.path.join(context.output_path, "project")
        if os.path.exists(project_payload):
            shutil.rmtree(project_payload)
        project_root = os.path.abspath(context.project_path)

        # Dedicated server: shared ignores plus media and 3D model assets the
        # headless runtime never loads.
        shutil.copytree(
            project_root,
            project_payload,
            ignore=_payload_ignore(context.output_path, strip_exts=_SERVER_STRIP_EXTS),
        )
        context.metadata["server_project_payload"] = project_payload

    def _resolve_entry_scene(self, context: BuildContext):
        configured = self._read_entry_scene(context.project_path)
        if configured:
            configured_path = os.path.join(context.project_path, configured)
            if os.path.exists(configured_path):
                return configured
        for root, _, files in os.walk(context.project_path):
            for filename in sorted(files):
                if filename.lower().endswith(".scn"):
                    scene_full = os.path.join(root, filename)
                    return os.path.relpath(scene_full, context.project_path).replace("\\", "/")
        return ""

    def _read_entry_scene(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            entry_scene = str(data.get("entry_scene", "")).strip()
            if not entry_scene:
                return ""
            return _to_native_path(entry_scene)
        except Exception:
            return ""

    def _read_game_name(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return ""
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            name = str(data.get("game_name", "")).strip()
            if not name:
                return ""
            sanitized = "".join(ch for ch in name if ch.isalnum() or ch in ("_", "-"))
            return sanitized or ""
        except Exception:
            return ""

    def _read_server_tick_rate(self, project_path: str):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return 60.0
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                data = json.load(file)
            server_cfg = data.get("server", {})
            if isinstance(server_cfg, dict):
                return max(1.0, float(server_cfg.get("tick_rate", 60.0)))
            return 60.0
        except Exception:
            return 60.0
