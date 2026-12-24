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


def inspect_ordering(page: Page) -> bytes:
    go(page, "ordering")
    assert page.locator("#sample").input_value() == "Depth"
    assert page.locator("#depth").input_value() == "3"
    assert page.locator("#compare h3").all_text_contents() == ["14 UI actions", "8 UI actions"]
    bottom = page.locator("#witness").evaluate("el=>Math.ceil(el.getBoundingClientRect().bottom)")
    preview = page.screenshot(clip={"x": 0, "y": 0, "width": 1232, "height": bottom + 10})
    page.locator('#conditions button[value="moved"]').click()
    assert page.locator("#compare h3").all_text_contents() == ["8 UI actions", "10 UI actions"]
    page.locator("#depth").select_option("1")
    assert page.locator("#compare h3").all_text_contents() == ["8 UI actions", "14 UI actions"]
    page.locator('#conditions button[value="stale"]').click()
    assert page.locator(".visits li.stale").count() == 2
    assert "without saving" in page.locator("#explanation").inner_text()
    page.locator("#choice").select_option("reuse")
    page.locator("#depth").select_option("3")
    assert "0 model calls" in page.locator("#compare article").last.inner_text()
    page.locator("#next").click()
    assert page.locator("#sample").input_value() == "Crates"
    page.locator("#source summary").click()
    records = page.evaluate("""() => {
      const get = id => document.getElementById(id);
      const rows = new Map();
      const save = row => rows.set([row.case,row.mode,row.prefer_unseen].join('/'),row);
      const select = (id,value) => {
        get(id).value=value;
        get(id).dispatchEvent(new Event('change'));
      };
      const fields = Array.from(get('sample').options, x=>x.value);
      const buttons = Array.from(get('conditions').children);
      for(const [i,field] of fields.entries()){
        select('sample',field);
        for(const mode of ['index','reuse']){
          select('choice',mode);
          for(const depth of [1,2,3]){
            select('depth',depth);
            for(const button of buttons){
              button.click();
              const pair = JSON.parse(get('raw').textContent);
              const key = 'position-'+(i+1)+'-known-'+depth+'-'+button.value;
              if(!get('request').textContent.includes(field) || pair.warmups.length!==depth ||
                 button.getAttribute('aria-pressed')!=='true') throw Error('Incorrect context');
              const delta=pair.earlier.actions-pair.updated.actions;
              const expectedLabel=delta===0 ? "Same action count" :
                Math.abs(delta)+(delta>0 ? " fewer actions" : " extra actions");
              if(button.querySelector("span").textContent!==expectedLabel) throw Error('Wrong delta');
              for(const [j,seed] of pair.warmups.entries()){
                if(seed.case!=='position-'+(i+1)+'-known-'+(j+1)+'-seed') throw Error('Wrong seed');
                save(seed);
              }
              for(const [j,row] of [pair.earlier,pair.updated].entries()){
                const card=get('compare').children[j];
                const path=Array.from(card.querySelectorAll('li strong'),el=>el.textContent);
                const expected=row.trace.filter(t=>t.startsWith('Opened ')).map(t=>t.slice(7).split(' → ')[0]);
                const tokens=row.calls.reduce((sum,c)=>sum+c.total_tokens,0);
                if(row.case!==key || row.mode!==mode || row.prefer_unseen!==Boolean(j) ||
                   card.querySelector('h3').textContent!==row.actions+' UI actions' ||
                   card.querySelector('p').textContent.split('·').at(-1).trim()!==tokens+' tokens' ||
                   !card.querySelector('footer').textContent.includes(row.mutation_count+' row update') ||
                   path.join('/')!==expected.join('/')) throw Error('Incorrect path for '+key);
                save(row);
              }
            }
          }
        }
      }
      return Array.from(rows.values());
    }""")
    original = json.loads(Path("evidence/ordering.json").read_bytes())["runs"]

    def key(row):
        return row["case"], row["mode"], row["prefer_unseen"]

    assert len(records) == 156
    assert sorted(records, key=key) == sorted(original, key=key)
    print("ordering 72 pairs and 12 warmups verified", file=sys.stderr)
    page.locator("#choice").select_option("index")
    page.locator('#conditions button[value="stable"]').click()
    return preview


def inspect_layout(page: Page) -> None:
    for width in (390, 768, 320):
        page.set_viewport_size({"width": width, "height": 850})
        for key in ("matrix", *SAMPLES, "ordering"):
            go(page, key)
            if key != "matrix":
                page.locator("#source summary").click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (key, width)
            assert page.locator("#rail a").count() == 9
            if key in ("ordering", "rotation", "costs", "readiness"):
                zoom = page.locator(".chart .zoom")
                scroll = page.locator(".chart .scroll")
                overflowing = "el=>el.scrollWidth>el.clientWidth"
                assert not scroll.evaluate(overflowing)
                page.locator(".chart img").evaluate("img=>img.decode()")
                zoom.click()
                assert scroll.evaluate(overflowing)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                zoom.click()
                assert not scroll.evaluate(overflowing)
            if key == "ordering":
                for state in ("moved", "stale", "stable"):
                    page.locator(f'#conditions button[value="{state}"]').click()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if width == 390 and "--preview" in sys.argv:
                    page.locator("#source summary").click()
                    send("mobile-order.png", page.locator("main").screenshot())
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
        ordering = inspect_ordering(page)
        inspect_layout(page)
        assert not errors, errors
        chrome.close()
    send("readback.zip", archive)
    send("overview.png", poster)
    send("explorer.png", preview)
    send("search.png", ordering)


if __name__ == "__main__":
    main()
