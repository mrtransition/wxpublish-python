"""插件化架构：加载 plugins/ 目录下的 Python 插件，提供发布前后钩子与自定义主题注册。

插件约定（见 docs/插件开发指南.md）：
- 每个插件为 plugins/ 下的一个 .py 文件或同名目录（含 __init__.py）
- 可选实现：
    def register(registry): ...   # 插件入口，接收 PluginRegistry
    def publish_before(task: dict) -> dict | None: ...  # 发布前钩子，返回 dict 可阻止发布（含 reason）
    def publish_after(result: dict) -> None: ...         # 发布后钩子
- 自定义排版主题通过 registry.register_theme(key, spec) 注册
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from typing import Callable

from formatter import STYLE_KEYS

if getattr(sys, "frozen", False):
    _BASE = os.path.dirname(sys.executable)
else:
    _BASE = os.path.dirname(os.path.abspath(__file__))
PLUGINS_DIR = os.path.join(_BASE, "plugins")


class PluginRegistry:
    """插件注册中心：收集发布钩子与自定义主题。"""

    def __init__(self):
        self.before_hooks: list[Callable] = []
        self.after_hooks: list[Callable] = []
        self.custom_themes: dict[str, dict] = {}

    def register_publish_before(self, fn: Callable):
        if callable(fn):
            self.before_hooks.append(fn)

    def register_publish_after(self, fn: Callable):
        if callable(fn):
            self.after_hooks.append(fn)

    def register_theme(self, key: str, spec: dict):
        """注册自定义排版主题：spec 需含 name，样式键同 formatter.STYLE_KEYS。"""
        if not key or not isinstance(spec, dict) or "name" not in spec:
            return
        styles = {k: v for k, v in spec.get("styles", {}).items() if k in STYLE_KEYS and v}
        spec = dict(spec)
        spec["styles"] = styles
        self.custom_themes[key] = spec


_registry = PluginRegistry()


def load_plugins() -> PluginRegistry:
    """加载 plugins/ 目录下所有插件（幂等）。"""
    if not os.path.isdir(PLUGINS_DIR):
        return _registry
    for name in sorted(os.listdir(PLUGINS_DIR)):
        path = os.path.join(PLUGINS_DIR, name)
        mod_name = None
        if name.endswith(".py") and not name.startswith("_"):
            mod_name = f"wxplugin_{name[:-3]}"
            spec = importlib.util.spec_from_file_location(mod_name, path)
        elif os.path.isdir(path) and os.path.isfile(os.path.join(path, "__init__.py")):
            mod_name = f"wxplugin_{name}"
            spec = importlib.util.spec_from_file_location(mod_name, os.path.join(path, "__init__.py"))
        if mod_name is None or spec is None:
            continue
        try:
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            if hasattr(module, "register"):
                module.register(_registry)
            if hasattr(module, "publish_before"):
                _registry.register_publish_before(module.publish_before)
            if hasattr(module, "publish_after"):
                _registry.register_publish_after(module.publish_after)
        except Exception as exc:  # 单个插件失败不影响主程序
            print(f"[plugin] 加载 {name} 失败: {exc}")
    return _registry


def get_registry() -> PluginRegistry:
    return _registry
