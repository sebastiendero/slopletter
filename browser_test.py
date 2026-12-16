from pathlib import Path
import tempfile, threading, os
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from website import create

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
    path = Path(tmp) / "test.db"
    browser = p.chromium.launch(executable_path=os.getenv("CHROME") or None)
    tab = browser.new_page()
    errors = []
    tab.on("pageerror", lambda e: errors.append(str(e)))
    tab.on("response", lambda r: errors.append(r.url) if r.status >= 400 else None)
    servers = []
    for port in [18765, 18766]:
        server = make_server("127.0.0.1", port, create(path, editor=port == 18766))
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    site = "http://127.0.0.1:18765"
    desk = "http://127.0.0.1:18766/desk"
    tab.set_default_timeout(4000)
    for w in [1280, 768, 375, 320]:
        tab.set_viewport_size(dict(width=w, height=880))
        for route in [
            "fr/",
            "en/",
            "en/articles",
            "fr/archives",
            "fr/issues/1",
            "en/stories/parley",
            "en/about",
            "fr/privacy",
        ]:
            tab.goto(site + "/" + route)
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                route,
                w,
            )
            assert tab.evaluate(
                "Array.from(document.images).every(i=>i.naturalWidth>0)"
            )
            if route == "en/" and w in [1280, 375]:
                tab.screenshot(path="data/site-" + str(w) + ".png")
    tab.goto(site + "/fr/")
    tab.click("a[lang=en]")
    tab.wait_for_url("**/en/")
    tab.wait_for_load_state("load")
    tab.keyboard.press("Control+k")
    tab.fill("#finder input", "Ollama")
    tab.keyboard.press("Enter")
    tab.wait_for_url("**/articles?q=Ollama")
    tab.click(".story")
    assert tab.url.endswith("/localgpt")
    tab.fill(".signup input", "local@example.org")
    tab.click(".signup button")
    tab.wait_for_url("**/pending")
    tab.goto(desk)
    tab.click("#mail a")
    url = tab.locator("a").first.get_attribute("href")
    tab.goto(url.replace(":8765", ":18765"))
    tab.click("article button")
    unsub = tab.locator('a[href*="unsubscribe"]').first.get_attribute("href")
    tab.goto(desk)
    tab.click('#issues form[action*="queue"] button')
    tab.click("#mail a")
    assert "GPU" in tab.inner_text("body")
    tab.goto(site + unsub)
    tab.click("article button")
    tab.goto(desk)
    assert "Nothing queued" in tab.inner_text("#mail")
    tab.set_viewport_size(dict(width=1200, height=900))
    tab.click("[data-filter=Watch]")
    assert tab.locator("details:visible[data-signal=Watch]").count()
    tab.click("[data-filter=qualified]")
    assert not tab.locator("details:visible[data-qualified=no]").count()
    tab.locator("details:visible summary").first.click()
    tab.locator('details[open] [value="keep"]').first.click()
    tab.select_option("#state", "keep")
    tab.locator("details:visible summary").first.click()
    tab.locator("details[open] form a").first.click()
    for field in [
        "slug",
        "project",
        "frtitle",
        "frsummary",
        "frbody",
        "frtest",
        "entitle",
        "ensummary",
        "enbody",
        "entest",
    ]:
        tab.fill("#write [name=" + field + "]", "example-" + field)
    tab.click("#write button")
    tab.wait_for_url("**/stories/example-slug")
    tab.goto(desk)
    tab.fill("#issues [name=fr]", "Deux")
    tab.fill("#issues [name=en]", "Two")
    tab.check("#issues input[value=example-slug]")
    tab.click("#issues form:first-of-type button")
    tab.goto(site + "/fr/issues/2")
    assert "example-frtitle" in tab.inner_text("body")
    assert not errors, errors
    browser.close()
    for server in servers:
        server.shutdown()
    print("Browser workflow passed")
