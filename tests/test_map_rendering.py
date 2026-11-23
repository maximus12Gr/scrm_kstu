"""Offline browser checks for vehicle sizing and bounded pedestrian queues."""
import re
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def rendered_page():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1200})
        html = re.sub(r"<script\b[^>]*>[\s\S]*?</script>", "", (ROOT / "web/index.html").read_text(encoding="utf-8"))
        page.set_content(html)
        page.add_script_tag(path=str(ROOT / "web/js/traffic-scene.js"))
        page.add_script_tag(path=str(ROOT / "web/js/app.js"))
        yield page
        browser.close()


def test_car_size_is_constant_on_different_roads_and_in_junction(rendered_page):
    page = rendered_page
    page.evaluate("""() => TrafficMap.setState({
      intersections: [{id:'I8',x:720,y:1000},{id:'I5',x:720,y:600},{id:'I4',x:240,y:600}],
      roads: [{id:'I8-I5',from:'I8',to:'I5',capacity:180,length_m:800,status:'open'},
              {id:'I5-I4',from:'I5',to:'I4',capacity:90,length_m:300,status:'open'}],
      vehicles: [{id:1,roadId:'I8-I5',progress:.5},{id:2,roadId:'I5-I4',progress:.5},
        {id:3,roadId:'I8-I5',progress:1,junction:{from_road:'I8-I5',to_road:'I5-I4',progress:.5}}]
    })""")
    scales = page.locator('.car').evaluate_all("els => els.map(e => {const m=e.transform.baseVal.getItem(2).matrix; return [m.a,m.d]})")
    assert len(scales) == 3
    for x, y in scales:
        assert x * 24 == pytest.approx(10)
        assert y * 10 == pytest.approx(5.5)


def test_large_waiting_group_stays_on_pavement_and_keeps_count(rendered_page):
    page = rendered_page
    result = page.evaluate("""() => {
      const svg=document.getElementById('network');
      const node={id:'I5',x:720,y:600};
      const scene=TrafficScene.build({svg,intersections:[node],roadHalf:36,crossingOffset:44});
      const pedestrians=['N','E','S','W'].flatMap(side=>[-1,1].flatMap(direction=>
        Array.from({length:100},(_,i)=>({id:`${side}:${direction}:${i}`,crosswalk_id:`I5-${side}`,
          intersection:'I5',side,direction,status:'waiting',wait_s:20}))));
      scene.update({intersections:[node],pedestrians});
      const positions=Array.from(svg.querySelectorAll('.pedestrian')).map(e=> {
        const m=e.transform.baseVal.getItem(0).matrix;return [Math.abs(m.e-720),Math.abs(m.f-600)];
      });
      const badges=Array.from(svg.querySelectorAll('.pedestrian-overflow')).map(e=>e.textContent);
      scene.update({intersections:[node],pedestrians:[{...pedestrians[99],status:'crossing',progress:.5}]});
      return {positions,badges,remaining:svg.querySelectorAll('.pedestrian').length,
        crossing:svg.querySelectorAll('.pedestrian[data-status="crossing"]').length,
        remainingBadges:svg.querySelectorAll('.pedestrian-overflow').length};
    }""")
    assert len(result['positions']) == 48
    assert result['badges'] == ['+94'] * 8
    assert all(45 <= x <= 90 and 45 <= y <= 90 for x,y in result['positions'])
    assert result['remaining'] == result['crossing'] == 1
    assert result['remainingBadges'] == 0


def test_live_demo_uses_updated_assets_and_uniform_cars(live_page):
    page = live_page
    assert page.request.get('/js/app.js').headers['cache-control'] == 'no-cache, must-revalidate'
    page.select_option("#demo-preset", "D_BALANCED")
    page.locator("#sim-load").click()
    page.wait_for_function("document.querySelectorAll('#network .car').length === 216")
    assert page.locator('script[src="js/app.js?v=101.2"]').count() == 1
    sizes=page.locator('.car').evaluate_all("els => els.map(e=> {const m=e.transform.baseVal.getItem(2).matrix;return [m.a*24,m.d*10]})")
    assert all(abs(a-10)<1e-6 and abs(b-5.5)<1e-6 for a,b in sizes)
    gaps = page.locator('.car').evaluate_all("""els => {
      const groups = new Map();
      for (const el of els) {
        const key = el.dataset.road + ':' + el.dataset.lane;
        const m = el.transform.baseVal.getItem(0).matrix;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push([m.e, m.f]);
      }
      return Array.from(groups.values()).flatMap(points => {
        points.sort((a,b) => a[0]-b[0] || a[1]-b[1]);
        return points.slice(1).map((p,i) => Math.hypot(p[0]-points[i][0],p[1]-points[i][1]));
      });
    }""")
    assert gaps and min(gaps) >= 12 - 0.01
    page.locator('.junction').nth(4).locator('circle').first.click()
    page.locator('[data-map-zoom="3"]').click()
    page.locator('#network').screenshot(path=str(ROOT / 'test-results/map-sizing-live.png'))
