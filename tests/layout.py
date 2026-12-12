"""Open the built static files on loopback. No credentials or external resources."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
from threading import Thread

from playwright.sync_api import sync_playwright

server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory="_site"))
Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}/"
with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in [320, 375, 768, 1280]:
        page = browser.new_page(viewport={"width": width, "height": 830}, reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base)
        page.locator('a[href="./capstone.html"]').first.click(timeout=8000)
        page.wait_for_url(base + "capstone.html")
        assert page.locator("figure").count() == 14
        for el in page.locator("figure, .triangle, .row, table, body, nav, header").all():
            assert el.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), (width, el.inner_text()[:48])
        for row in page.locator(".row").all():
            a, b = map(int, row.locator("b").inner_text().split("/"))
            fraction = row.locator("i").evaluate("e=>e.offsetWidth/e.parentElement.offsetWidth")
            assert abs(fraction - a/b) < 0.015
        for button in page.locator("[data-note]").all():
            button.click()
            assert page.locator("#note").inner_text() == button.get_attribute("data-note")
        assert page.locator("[data-note]").count() == 6
        for detail in page.locator("summary").all():
            detail.click()
        page.locator("#theme").click()
        assert page.locator("html").get_attribute("data-theme") == "light"
        assert not errors, errors
        print(f"Passed at {width}px, 14 figures and six dimensions")
        page.close()
    browser.close()
server.shutdown()
