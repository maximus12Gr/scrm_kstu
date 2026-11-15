import pytest

expect = pytest.importorskip('playwright.sync_api').expect


def test_route_selection_on_map_uses_server_and_highlights_road(live_page):
    page = live_page
    page.locator('#route-pick-origin').click()
    page.locator('.junction').nth(0).locator('circle').first.click()
    expect(page.locator('#route-origin')).to_have_text('I1')
    page.locator('#route-pick-destination').click()
    page.locator('.junction').nth(2).locator('circle').first.click()
    expect(page.locator('#route-destination')).to_have_text('I3')
    with page.expect_response(lambda response: '/api/routes' in response.url) as result:
        page.locator('#route-calculate').click()
    data = result.value.json()
    assert len(data['routes']) == 3
    expect(page.locator('.route-option')).to_have_count(3)
    expect(page.locator('.route-option').first).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#route-message')).to_contain_text('параметры сети')
    page.locator('.route-option').nth(1).click()
    expect(page.locator('.route-option').nth(1)).to_have_attribute('aria-pressed', 'true')
