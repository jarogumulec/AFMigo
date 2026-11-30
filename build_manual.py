"""Build manual_standalone.html: one file with images and equations embedded.

manual.html renders equations with MathJax from the internet. The standalone
file must also work offline and in mail or file previews, where scripts do not
run, so every equation is rendered here to an inline SVG (matplotlib mathtext,
glyphs as paths) and the MathJax scripts are removed. Images are embedded as
base64. Run after editing manual.html or the screenshots:

    uv run python build_manual.py
"""

import base64
import io
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib.figure import Figure  # noqa: E402

HERE = Path(__file__).resolve().parent


def tex_to_mathtext(tex: str) -> str:
    """Adapt the TeX used in the manual to matplotlib mathtext."""
    tex = re.sub(r"\\text\{([^}]*)\}", r"\\mathrm{\1}", tex)
    tex = re.sub(r"\\ge(?![a-zA-Z])", r"\\geq", tex)
    tex = re.sub(r"\\le(?![a-zA-Z])", r"\\leq", tex)
    tex = tex.replace(r"\qquad", r"\quad\quad")
    return " ".join(tex.split())


def render_svg(tex: str, display: bool) -> str:
    """Equation as inline SVG markup (no fonts needed: glyphs are paths)."""
    figure = Figure()
    text = tex_to_mathtext(tex)
    if display:
        text = text.replace(r"\frac", r"\dfrac")  # full-size fractions in displayed equations
    figure.text(0, 0, f"${text}$", fontsize=15 if display else 12)
    buffer = io.StringIO()
    with matplotlib.rc_context({"svg.fonttype": "path"}):
        figure.savefig(buffer, format="svg", bbox_inches="tight", pad_inches=0.02, transparent=True)
    svg = buffer.getvalue()
    svg = svg[svg.index("<svg"):]                       # drop XML header and doctype
    svg = re.sub(r"<metadata>.*?</metadata>", "", svg, flags=re.S)
    style = ("display:block;margin:0.6em auto" if display else "vertical-align:middle")
    return svg.replace("<svg ", f'<svg role="img" aria-label="{tex_to_mathtext(tex)}" style="{style}" ', 1)


def build(source=HERE / "docs" / "manual.html", target=HERE / "docs" / "manual_standalone.html"):
    html = source.read_text(encoding="utf-8")
    html = re.sub(r"<script[^>]*>.*?</script>\s*", "", html, flags=re.S)   # MathJax not needed

    def embed_image(match):
        data = base64.b64encode((source.parent / match.group(1)).read_bytes()).decode("ascii")
        return f'src="data:image/png;base64,{data}"'

    html, images = re.subn(r'src="(manual_images/[^"]+\.png)"', embed_image, html)
    html, display = re.subn(r"\\\[(.+?)\\\]", lambda m: render_svg(m.group(1), True), html, flags=re.S)
    html, inline = re.subn(r"\\\((.+?)\\\)", lambda m: render_svg(m.group(1), False), html, flags=re.S)
    target.write_text(html, encoding="utf-8")
    return target, images, display + inline


if __name__ == "__main__":
    path, images, equations = build()
    print(f"{path.name}: {images} images and {equations} equations embedded, {path.stat().st_size / 1e6:.1f} MB")
