"""Generate a standalone static report and inspect its controls in guest Chromium."""

import base64
import io
import json
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from lab.__main__ import require_guest


def send(name: str, data: bytes) -> None:
    print("OUTPUT", name, base64.b64encode(data).decode())


def render() -> str:
    data = json.loads(Path("evidence/results.json").read_text())
    frames = {}
    for stage in ("Records", "Sections", "Editor", "Draft", "Review"):
        img = Path(f"evidence/fault-08-{stage}.png").read_bytes()
        frames[stage] = "data:image/png;base64," + base64.b64encode(img).decode()
    data["frames"] = frames
    body = json.dumps(data).replace("<", "\\u003c")
    return Path("report.html").read_text().replace("__DATA__", body)


def main() -> None:
    require_guest()
    html = render()
    path = Path("/tmp/readback.html")
    path.write_text(html)
    with sync_playwright() as pw:
        chrome = pw.chromium.launch(executable_path="/usr/bin/chromium")
        page = chrome.new_page(viewport={"width": 1232, "height": 960}, device_scale_factor=1.5)
        page.set_default_timeout(4000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(path.as_uri())
        page.locator("#done").get_by_text("31 / 41").wait_for()
        print(page.locator("#scores").inner_text(), file=sys.stderr)
        assert page.locator(".strip button").count() == 205
        assert page.locator("#errors").inner_text() == "0"
        poster = page.locator("#poster").screenshot()
        page.locator(".strip button").first.click()
        assert page.locator("#scenario").input_value() == "literal-01"
        page.locator("#policy").select_option("reuse")
        page.locator("#scenario").select_option("fault-09")
        assert "Database unchanged" in page.locator("#write").inner_text()
        page.locator("#scenario").select_option("new-01")
        assert "Opened Rates" in page.locator("#trace").inner_text()
        for button in page.locator("#steps button").all():
            button.click()
            page.locator("#shot").evaluate("img => img.decode()")
            assert page.locator("#shot").evaluate("img => img.naturalWidth") == 760
        page.set_viewport_size({"width": 390, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth <= 390")
        assert not errors, errors
        page.set_viewport_size({"width": 1040, "height": 538})
        page.goto(Path("evidence/positions.svg").resolve().as_uri())
        assert page.locator("svg text").count() > 60
        for node in page.locator("svg text").all():
            bounds = node.bounding_box()
            assert bounds
            assert bounds["x"] >= 0
            assert bounds["x"] + bounds["width"] <= 1040
        chrome.close()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("Readback.html"), html, compress_type=zipfile.ZIP_DEFLATED)
    send("readback.zip", buffer.getvalue())
    send("overview.png", poster)


if __name__ == "__main__":
    main()
