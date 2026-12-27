"""Run with python3 tests/check_chart_legends.py after building the HTML with full data."""

from pathlib import Path

from playwright.sync_api import sync_playwright


DASHBOARD = Path(__file__).resolve().parents[1] / "security_market_pulse" / "index.html"


def check_series(page, key, names):
    chart = page.locator(f"#{key}Chart")
    buttons = page.locator(f"#{key}Legend button")
    latest = page.locator(f"#{key}Latest")
    lines = chart.locator("path[stroke]")
    assert buttons.count() == len(names) + 1
    colors = lines.evaluate_all("paths => paths.map(path => path.getAttribute('stroke'))")
    assert len(colors) == len(names)
    for index, name in enumerate(names, 1):
        button = buttons.nth(index)
        button.click()
        assert button.get_attribute("aria-pressed") == "true"
        assert lines.count() == 1
        assert lines.get_attribute("stroke") == colors[index - 1]
        chart.locator("rect").hover()
        for text in [latest.inner_text(), chart.locator(".tooltip").inner_text()]:
            assert name in text, text
            assert all(other not in text.replace(name, "") for other in names if other != name), text
        if key == "turnover":
            assert chart.locator(".axis line").count() == 2
            assert chart.locator(".area-fill").count() == int(index == 1)
    buttons.last.press("Enter")
    assert lines.count() == len(names)
    buttons.nth(1).click()
    buttons.first.click()
    assert lines.count() == len(names)
    if key == "turnover":
        assert chart.locator(".axis line").count() == 3


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for width in (1440, 390, 320):
            page = browser.new_page(viewport={"width": width, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(error))
            page.route("https://**", lambda route: route.abort())
            page.goto(DASHBOARD.as_uri())
            page.locator('[data-tab="macroPanel"]').click()
            check_series(page, "prices", ["CPI", "PPI"])
            page.locator("#pricesLegend button").last.click()
            check_series(page, "pmi", ["综合 PMI", "制造业 PMI", "非制造业 PMI"])
            check_series(page, "finance", ["社融存量", "M2", "M1", "剪刀差"])
            page.locator('[data-tab="turnoverPanel"]').click()
            check_series(page, "turnover", ["成交金额", "沪深300"])
            page.locator('[data-tab="macroPanel"]').click()
            assert page.locator("#pricesLegend button").last.get_attribute("aria-pressed") == "true"
            assert page.evaluate("document.documentElement.scrollWidth") == width
            assert not errors, errors
            page.close()
            print(f"{width}px OK")
        browser.close()


if __name__ == "__main__":
    main()
