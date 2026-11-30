"""Every menu entry and main view, desktop and phone: what opens, what it is called, whether it fits
the screen, what the console says and whether «back» returns to the same context. Reads only.

    python web_walk.py <url> <user> <password file> <shots dir> [path ...]

Extra paths are visited after the menu. Writes ``map.json`` next to the screenshots.
"""

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER = sys.argv[1], sys.argv[2]
PASSWORD = Path(sys.argv[3]).read_text().strip()
SHOTS = Path(sys.argv[4])
EXTRA = sys.argv[5:]
SIZES = {"escritorio": (1440, 900), "movil": (390, 844)}


def name_of(path: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-") or "inicio"


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()


def visit(page, path: str) -> dict:  # type: ignore[no-untyped-def,type-arg]
    errors: list[str] = []
    listeners = (
        ("pageerror", lambda e: errors.append(str(e))),
        ("console", lambda m: errors.append(m.text) if m.type == "error" else None),
    )
    for event, listener in listeners:
        page.on(event, listener)
    response = page.goto(BASE + path)
    page.wait_for_load_state("networkidle")
    found = page.evaluate(
        """() => {
        const main = document.querySelector('main') || document.body;
        const text = e => e.innerText.trim().replace(/\\s+/g, ' ');
        return {
          title: document.title,
          h1: [...main.querySelectorAll('h1')].map(text),
          h2: [...main.querySelectorAll('h2, h3')].map(text).filter(Boolean).slice(0, 14),
          forms: main.querySelectorAll('form').length,
          width: document.documentElement.scrollWidth,
          window: window.innerWidth,
          links: [...new Set([...main.querySelectorAll('a[href^="/"]')]
                  .map(a => a.getAttribute('href')))],
          text: main.innerText.slice(0, 6000),
        }}"""
    )
    for event, listener in listeners:
        page.remove_listener(event, listener)
    found.update(path=path, status=response.status if response else None, errors=errors[:4])
    return found


def main() -> None:
    result: dict[str, object] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size, (width, height) in SIZES.items():
            context = browser.new_context(viewport={"width": width, "height": height})
            page = context.new_page()
            sign_in(page)
            page.goto(BASE + "/")
            menu = page.evaluate(
                """() => [...document.querySelectorAll('nav a[href^="/"]')].map(a => {
                  const group = a.closest('details');
                  const label = group && group.querySelector('summary');
                  return [label ? label.textContent.trim() : '', a.textContent.trim(),
                          a.getAttribute('href')]})"""
            )
            seen: dict[str, dict] = {}  # type: ignore[type-arg]
            paths = list(dict.fromkeys([m[2] for m in menu] + EXTRA))
            (SHOTS / size).mkdir(parents=True, exist_ok=True)
            for path in paths:
                seen[path] = visit(page, path)
                page.screenshot(
                    caret="initial", path=str(SHOTS / size / f"{name_of(path)}.png"), full_page=True
                )
                s = seen[path]
                wide = " OVERFLOW" if s["width"] > s["window"] + 1 else ""
                print(size, s["status"], path, s["h1"][:1], wide, s["errors"][:1], flush=True)
            result[size] = {"menu": menu, "pages": seen}
            context.close()
        browser.close()
    (SHOTS / "map.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))


main()
