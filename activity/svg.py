"""Tiny SVG builder. Colors are CSS variables/classes defined in report_html.py, so dark mode works."""
from html import escape


def esc(s):
    return escape(str(s), quote=True)


class Svg:
    def __init__(self, width, height, label="", cls="chart"):
        self.w, self.h, self.label, self.cls = width, height, label, cls
        self.parts = []

    def el(self, tag, text=None, **attrs):
        a = " ".join(f'{k.rstrip("_").replace("_", "-")}="{esc(v)}"' for k, v in attrs.items() if v is not None)
        self.parts.append(f"<{tag} {a}>{esc(text)}</{tag}>" if text is not None else f"<{tag} {a}/>")

    def rect(self, x, y, w, h, **kw):
        self.el("rect", x=f"{x:.1f}", y=f"{y:.1f}", width=f"{max(w, 0):.1f}", height=f"{max(h, 0):.1f}", **kw)

    def line(self, x1, y1, x2, y2, **kw):
        self.el("line", x1=f"{x1:.1f}", y1=f"{y1:.1f}", x2=f"{x2:.1f}", y2=f"{y2:.1f}", **kw)

    def text(self, x, y, s, **kw):
        self.el("text", text=s, x=f"{x:.1f}", y=f"{y:.1f}", **kw)

    def raw(self, s):
        self.parts.append(s)

    def bar(self, x, y, w, h, r=4, **kw):
        """Column growing up from the baseline y + h: rounded top (data end), square bottom."""
        if h <= 0 or w <= 0:
            return
        r = min(r, w / 2, h)
        d = (f"M{x:.1f},{y + h:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} H{x + w - r:.1f} "
             f"Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} V{y + h:.1f} Z")
        self.el("path", d=d, **kw)

    def render(self):
        return (f'<svg class="{self.cls}" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}" '
                f'role="img" aria-label="{esc(self.label)}">' + "".join(self.parts) + "</svg>")
