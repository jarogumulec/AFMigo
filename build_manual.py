"""Build manual_standalone.html: manual.html with the images embedded (one file to send or copy).

Run after editing manual.html or the screenshots: ``uv run python afm_gui/build_manual.py``.
"""

import base64
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(source=HERE / "manual.html", target=HERE / "manual_standalone.html"):
    html = source.read_text(encoding="utf-8")

    def embed(match):
        path = HERE / match.group(1)
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return f'src="data:image/png;base64,{data}"'

    html, count = re.subn(r'src="(manual_images/[^"]+\.png)"', embed, html)
    target.write_text(html, encoding="utf-8")
    return target, count


if __name__ == "__main__":
    path, count = build()
    print(f"{path.name}: {count} images embedded, {path.stat().st_size / 1e6:.1f} MB")
