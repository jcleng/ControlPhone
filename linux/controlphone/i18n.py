"""i18n: reads the shared translation files public/js/lang/*.js from the web build."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .store import REPO_ROOT

LANGS = [
    ("vi", "Tiếng Việt"),
    ("en", "English"),
    ("zh-CN", "简体中文"),
    ("zh-TW", "繁體中文"),
    ("de", "Deutsch"),
    ("fr", "Français"),
]

_VI_RE = re.compile(
    r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]",
    re.IGNORECASE,
)
_VAR_RE = re.compile(r"\{(\d+)\}")


def parse_lang_js(text: str) -> dict[str, str]:
    """Parses `export default { "key": "value", ... }` files."""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    body = text[start : end + 1]
    body = re.sub(r",\s*}$", "}", body)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {}
    return {str(k): str(v) for k, v in data.items()}


class I18n:
    def __init__(self, lang_dir: Path | None = None):
        self.lang_dir = Path(lang_dir) if lang_dir else REPO_ROOT / "public" / "js" / "lang"
        self.lang = "en"
        self.dict: dict[str, str] = {}
        self.patterns: list[tuple[re.Pattern, list[str], str]] = []

    @staticmethod
    def detect(locale: str) -> str:
        c = (locale or "en").lower()
        if c.startswith("vi"):
            return "vi"
        if c.startswith("zh"):
            return "zh-TW" if re.search(r"tw|hk|mo|hant", c) else "zh-CN"
        if c.startswith("de"):
            return "de"
        if c.startswith("fr"):
            return "fr"
        return "en"

    def set_lang(self, code: str) -> None:
        valid = {c for c, _ in LANGS}
        self.lang = code if code in valid else "en"
        self.dict = {}
        self.patterns = []
        if self.lang == "vi":
            return
        file = self.lang_dir / f"{self.lang}.js"
        try:
            src = parse_lang_js(file.read_text(encoding="utf-8"))
        except OSError:
            src = {}
        self.dict = {k: v for k, v in src.items() if v}
        for k, v in src.items():
            if v and _VAR_RE.search(k):
                order: list[str] = []
                parts = re.split(r"(\{\d+\})", k)
                rx = ""
                for part in parts:
                    m = _VAR_RE.fullmatch(part)
                    if m:
                        order.append(m.group(1))
                        rx += r"([\s\S]*?)"
                    else:
                        rx += re.escape(part)
                try:
                    self.patterns.append((re.compile("^" + rx + "$"), order, v))
                except re.error:
                    pass
        self.patterns.sort(key=lambda p: -len(p[0].pattern))

    def t(self, text: str, *args) -> str:
        if not text:
            return text
        out = text
        if self.lang != "vi":
            hit = self.dict.get(text)
            if hit:
                out = hit
            elif text.strip() != text and self.dict.get(text.strip()):
                out = text.replace(text.strip(), self.dict[text.strip()])
            elif not args:
                dyn = self._dynamic(text)
                if dyn is not None:
                    out = dyn
        if args:
            def sub(m):
                i = int(m.group(1))
                return str(args[i]) if i < len(args) else m.group(0)

            out = _VAR_RE.sub(sub, out)
        return out

    def _dynamic(self, text: str) -> str | None:
        for rx, order, out in self.patterns:
            m = rx.match(text)
            if not m:
                continue
            vals = {order[i]: m.group(i + 1) for i in range(len(order)) if i + 1 <= m.lastindex or 0}
            vals = {order[i]: m.group(i + 1) for i in range(len(order))}

            def sub(mm):
                v = vals.get(mm.group(1))
                return self._value(v) if v is not None else mm.group(0)

            return _VAR_RE.sub(sub, out)
        return None

    def _value(self, v: str) -> str:
        if not _VI_RE.search(v):
            return v
        core = v.strip()
        hit = self.dict.get(core)
        if hit:
            return v.replace(core, hit)
        dyn = self._dynamic(core)
        return v.replace(core, dyn) if dyn is not None else v


# Global singleton used by the UI (configured at startup).
i18n = I18n()
T = i18n.t


def init_i18n(lang_code: str, lang_dir: Path | None = None) -> None:
    if lang_dir:
        i18n.lang_dir = Path(lang_dir)
    i18n.set_lang(lang_code)
