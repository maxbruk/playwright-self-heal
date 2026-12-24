"""Build the offline explorer, reopen its packaged page and inspect it in guest Chromium."""

import base64
import io
import json
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

import bundle
from lab.__main__ import require_guest

SAMPLES = {
    "scope": 12,
    "readiness": 10,
    "races": 6,
    "controls": 5,
    "mousepad": 9,
    "rotation": 48,
    "costs": 9,
}


def send(name: str, data: bytes) -> None:
    print("OUTPUT", name, base64.b64encode(data).decode())


def go(page: Page, key: str) -> None:
    page.locator(f'#rail a[href="#{key}"]').click()
    page.locator(f'#rail a[href="#{key}"][aria-current="page"]').wait_for()
    page.locator("img:visible").evaluate_all("imgs => Promise.all(imgs.map(img => img.decode()))")


def inspect_matrix(page: Page) -> bytes:
    page.locator("#done").get_by_text("31 / 41").wait_for()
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
    rows = page.locator(".strip button").evaluate_all("""cells => cells.map(cell=>{
        cell.click();
        const {scenario,attempt}=JSON.parse(document.querySelector('#matrixRaw').textContent);
        if(scenario.key!==attempt.case || cell.getAttribute('aria-pressed')!=='true')
            throw Error('Mismatched development selection');
        return attempt;
    })""")
    original = json.loads(Path("evidence/results.json").read_bytes())
    assert len(rows) == len(original["runs"])
    assert sorted(rows, key=trial_key) == sorted(original["runs"], key=trial_key)
    page.locator("#scenario").select_option("fault-08")
    return poster


def trial_key(row: dict) -> tuple[str, str]:
    return row["case"], row["mode"]


def inspect_studies(page: Page) -> bytes:
    go(page, "scope")
    assert "Wrong commit" in page.locator("#compare").inner_text()
    assert page.locator("#compare li.alert").count() == 2
    assert page.locator("#illustrations img").count() == 2
    preview = page.locator("main").screenshot()
    page.locator("#next").click()
    assert page.locator("#sample").input_value() == "check off"
    assert page.locator(".readout.good").count() == 2
    page.locator("#previous").click()
    page.locator("#choice").select_option("reuse")
    page.locator("#sample").select_option("hint")
    assert "false refusal" in page.locator("#explanation").inner_text()
    page.locator("#source summary").click()
    assert json.loads(page.locator("#raw").inner_text())["updated"]["mode"] == "reuse"
    page.locator("#choice").select_option("index")
    for key, count in SAMPLES.items():
        go(page, key)
        assert page.locator("#sample option").count() == count
        total = page.evaluate("""() => {
          const get = id => document.getElementById(id);
          const select = get('sample'), choice = get('choice');
          const compared = !get('choiceLabel').hidden;
          const seen = new Set();
          for(const mode of compared ? ['index','reuse'] : ['index']){
            choice.value=mode;
            for(const option of select.options){
              select.value=option.value;
              select.dispatchEvent(new Event('change'));
              const raw = get('raw').textContent;
              const pair = JSON.parse(raw);
              if(compared && (pair.updated.mode!==mode || pair.earlier.mode!==mode ||
                 pair.updated.case!==option.value || pair.earlier.case!==option.value))
                throw Error('Mismatched paired trial');
              if(!get('request').textContent || get('compare').children.length<2 ||
                 get('witness').innerText.includes('undefined')) throw Error('Missing result');
              seen.add(raw);
            }
          }
          return seen.size;
        }""")
        assert total == count * (2 if key in {"scope", "readiness"} else 1), (key, total)
        print(key, total, "selections", file=sys.stderr)
    go(page, "readiness")
    assert page.locator("#sample").input_value() == "long"
    assert "App received Save" in page.locator("#compare").inner_text()
    go(page, "controls")
    assert "extra operation" in page.locator("#explanation").inner_text()
    go(page, "races")
    assert "Conflict detected" in page.locator("#compare").inner_text()
    go(page, "costs")
    assert "621 to 24 MiB" in page.locator("#finding").inner_text()
    go(page, "mousepad")
    assert page.locator("#illustrations img").count() == 3
    go(page, "matrix")
    assert page.locator("#scenario").input_value() == "fault-08"
    return preview


def inspect_layout(page: Page) -> None:
    for width in (390, 768, 320):
        page.set_viewport_size({"width": width, "height": 850})
        for key in ("matrix", *SAMPLES):
            go(page, key)
            if key != "matrix":
                page.locator("#source summary").click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (key, width)
            assert page.locator("#rail a").count() == 8
        if width == 390 and "--preview" in sys.argv:
            go(page, "scope")
            send("mobile.png", page.locator("main").screenshot())
    page.set_viewport_size({"width": 1040, "height": 600})
    for name in bundle.CHARTS:
        page.goto(Path(f"evidence/{name}.svg").resolve().as_uri())
        boxes = page.locator("svg text").evaluate_all(
            "nodes=>nodes.map(n=>n.getBoundingClientRect().toJSON())"
        )
        assert boxes, name
        assert all(0 <= b["left"] < b["right"] <= 1040 for b in boxes), name


def main() -> None:
    require_guest()
    archive = bundle.package()
    bundle.check(archive)
    path = Path("/tmp/Readback.html")
    with zipfile.ZipFile(io.BytesIO(archive)) as compressed:
        path.write_bytes(compressed.read("Readback.html"))
    with sync_playwright() as pw:
        chrome = pw.chromium.launch(executable_path="/usr/bin/chromium")
        page = chrome.new_page(viewport={"width": 1232, "height": 1000}, device_scale_factor=1.5)
        page.set_default_timeout(4000)
        page.context.set_offline(True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "request",
            lambda request: (
                errors.append(request.url) if request.url.startswith(("http:", "https:")) else None
            ),
        )
        page.goto(path.as_uri())
        poster = inspect_matrix(page)
        preview = inspect_studies(page)
        inspect_layout(page)
        assert not errors, errors
        chrome.close()
    send("readback.zip", archive)
    send("overview.png", poster)
    send("explorer.png", preview)


if __name__ == "__main__":
    main()
