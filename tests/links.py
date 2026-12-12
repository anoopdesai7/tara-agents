"""Check local targets in reports and built HTML, with optional external availability audit."""
import concurrent.futures
import re
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "_site"
links = set()
prefix = "https://github.com/anoopdesai7/tara-agents/blob/main/"


def check(src, url):
    if url.startswith("https://anoopdesai7.github.io/tara-agents/"):
        assert (SITE / url.split("/")[-1]).exists(), url
        return
    if url.startswith(prefix):
        assert (ROOT / url[len(prefix):]).is_file(), url
        return
    parts = urlsplit(url)
    if parts.scheme:
        assert parts.scheme == "https", url
        links.add(url)
        return
    target = src.parent / parts.path if parts.path else src
    assert target.exists(), (src, url)
    if target.is_file() and parts.fragment and not parts.fragment.startswith("/"):
        assert f'id="{parts.fragment}"' in target.read_text(), (src, url)


class Links(HTMLParser):
    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src"):
                check(path, value)


def external(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TARA-Field-Guide-Link-Check/1.0"})
        with urllib.request.urlopen(req, timeout=12) as response:
            print(response.status, url)
    except (OSError, ValueError) as exc:
        print(f"::warning::External availability unresolved {url} ({exc})")


for path in SITE.glob("*.html"):
    Links().feed(path.read_text())
for path in [ROOT / "README.md", *ROOT.glob("research/*.md"), *ROOT.glob("experiments/**/*.md")]:
    for link in re.findall(r'\]\(([^)\n ]+)\)', path.read_text()):
        check(path, link)
for path in SITE.glob("*.js"):
    for link in re.findall(r'https://[^\s"<>\x27`]+', path.read_text()):
        check(path, link)
print("Checked local references and formats.", len(links), "external destinations.")
if "--external" in sys.argv:
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        list(pool.map(external, sorted(url for url in links if "docs.google.com" not in url)))
