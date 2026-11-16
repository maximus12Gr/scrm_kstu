import json

import pytest

expect = pytest.importorskip('playwright.sync_api').expect


@pytest.fixture
def live_network(live_network, request):
    if not getattr(request, 'param', {}).get('priority_queue'):
        return live_network
    network = json.loads(live_network.read_text(encoding='utf-8'))
    # A short first road makes the ambulance reach I2 during the initial
    # ordinary red. Keep real queued vehicles and the complete city topology.
    approach = next(road for road in network['roads'] if road['id'] == 'I1-I2')
    approach.update(length_m=70, capacity_veh=10)
    network['signal_defaults'].update(green_s=41, cycle_s=90)
    network['scenarios']['S1'].update(entry_rates_veh_h={}, initial_queues=[
        {'road': approach['id'], 'count': approach['capacity_veh'], 'wait_s': 30},
    ])
    live_network.write_text(json.dumps(network, ensure_ascii=False), encoding='utf-8')
    return live_network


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


def test_dispatcher_opens_confirmation_and_can_cancel_corridor(live_page):
    page = live_page
    page.locator('#logout').click()
    page.locator('#login-username').fill('dispatcher')
    page.locator('#login-password').fill('dispatcher123')
    page.locator('#login-form button[type=submit]').click()
    page.locator('#sim-start').click()
    expect(page.locator('#sim-pause')).to_be_enabled()
    page.locator('#route-pick-origin').click()
    page.get_by_role('button', name='Перекрёсток I1', exact=True).locator('circle').first.click()
    page.locator('#route-pick-destination').click()
    page.get_by_role('button', name='Перекрёсток I9', exact=True).locator('circle').first.click()
    page.locator('#route-calculate').click()
    expect(page.locator('#manual-form')).to_be_hidden()
    page.locator('#corridor-review').click()
    expect(page.locator('#corridor-dialog')).to_be_visible()
    assert not page.request.get('/api/simulation/state').json()['state'].get('corridor')
    expect(page.locator('#corridor-details')).to_contain_text('I9')
    page.locator('#corridor-activate').click()
    expect(page.locator('#corridor-dialog')).to_be_hidden()
    expect(page.locator('.emergency-car')).to_have_count(1)
    page.locator('#corridor-cancel').click()
    expect(page.locator('#corridor-status')).to_contain_text('отменён')
    expect(page.locator('#notifications')).to_contain_text('отменён')


@pytest.mark.parametrize('live_network', [{'priority_queue': True}], indirect=True)
def test_ambulance_passes_a_yielding_queue_while_ordinary_lamps_stay_red(live_page):
    page = live_page
    frames = []

    def watch_socket(socket):
        if socket.url.endswith('/ws/state'):
            socket.on('framereceived', lambda payload: frames.append(json.loads(payload)))

    page.on('websocket', watch_socket)
    page.reload()
    expect(page.locator('#sim-start')).to_be_enabled()
    page.select_option('#scenario', 'S1')
    page.locator('#sim-start').click()
    expect(page.locator('#sim-pause')).to_be_enabled()
    before = page.request.get('/api/simulation/state').json()['state']
    assert before['signals']['I2']['ew'] == 'red'
    queue = {car['id']: car['pos_m'] for car in before['vehicles'] if car['road'] == 'I1-I2'}
    assert len(queue) == 10

    for choice, node in (('origin', 'I1'), ('destination', 'I3')):
        page.locator(f'#route-pick-{choice}').click()
        page.get_by_role('button', name=f'Перекрёсток {node}', exact=True).locator('circle').first.click()
    page.locator('#route-calculate').click()
    page.locator('.route-option').filter(has_text='I1 → I2 → I3 ·').click()
    page.locator('#corridor-review').click()
    with page.expect_response(lambda response: response.url.endswith('/api/corridors')
                              and response.request.method == 'POST') as activated:
        page.locator('#corridor-activate').click()
    assert activated.value.ok, activated.value.text()
    expect(page.locator('#corridor-dialog')).to_be_hidden()

    # Capture the SVG during the crossing, when the passage and red lamps
    # belong to the same rendered frame. The server emits 10 frames per second.
    view = page.wait_for_function('''() => {
        const ambulance = document.querySelector('#network .emergency-car[data-location="junction"]');
        if (!ambulance || ambulance.dataset.road !== 'I1-I2') return false;
        const lamps = document.querySelectorAll('.traffic-signal-lamp.light-active[data-intersection="I2"]');
        const intersection = document.querySelector('.junction[aria-label="Перекрёсток I2"]');
        const priority = document.querySelector('.priority-signal[data-intersection="I2"][data-color="green"]');
        const yielding = document.querySelectorAll('#network .car[data-road="I1-I2"][data-yielding="true"]');
        return {id: Number(ambulance.dataset.vehicleId), lane: ambulance.dataset.lane,
            passage: intersection.dataset.priorityPassage,
            priority: priority?.dataset.heading,
            lamps: Array.from(lamps, lamp => lamp.dataset.color),
            yielding: Array.from(yielding, car => Number(car.dataset.vehicleId))};
    }''', timeout=55000).json_value()
    assert view['lane'] == 'priority'
    assert view['passage'] == 'true'
    assert view['priority'] == 'E'
    assert view['lamps'] == ['red'] * 4
    assert view['yielding'] and set(view['yielding']) <= queue.keys()

    matched = next((frame['state'] for frame in reversed(frames) if frame.get('state')
                    and any(car['id'] == view['id'] and car.get('junction', {}).get('intersection') == 'I2'
                            for car in frame['state']['vehicles'])), None)
    assert matched is not None, 'No WebSocket frame shows the ambulance entering I2'
    passage = matched['signals']['I2']
    assert passage['priority_passage'] is True
    assert passage['priority_signal']['color'] == 'green'
    assert passage['ns'] == passage['ew'] == 'red'
    ambulance = next(car for car in matched['vehicles'] if car['id'] == view['id'])
    assert ambulance['emergency'] is ambulance['priority_lane'] is True
    assert ambulance['junction']['from_road'] == 'I1-I2'
    assert ambulance['junction']['to_road'] == 'I2-I3'
    still_waiting = {car['id']: car for car in matched['vehicles'] if car['id'] in queue}
    assert still_waiting.keys() == queue.keys()
    assert all(car['road'] == 'I1-I2' and not car.get('junction') and car['speed_kmh'] == 0
               and car['pos_m'] == queue[car_id] for car_id, car in still_waiting.items())
    assert any(car.get('yield_offset', 0) > 0 for car in still_waiting.values())

    expect(page.locator(f'.emergency-car[data-vehicle-id="{view["id"]}"][data-road="I2-I3"]')).to_be_visible()


def test_demo_fire_engine_uses_confirmation_and_is_shown_on_map(live_page):
    page = live_page
    expect(page.locator('#corridor-demo')).to_be_disabled()
    page.locator('#sim-start').click()
    page.locator('#corridor-demo').click()
    expect(page.locator('#corridor-details')).to_have_text('I4 → I5 → I6')
    assert not page.request.get('/api/simulation/state').json()['state'].get('corridor')
    page.select_option('#corridor-vehicle', 'fire_engine')
    with page.expect_response(lambda response: response.url.endswith('/api/corridors')
                              and response.request.method == 'POST') as activated:
        page.locator('#corridor-activate').click()
    assert activated.value.ok, activated.value.text()
    corridor = activated.value.json()
    assert corridor['nodes'] == ['I4', 'I5', 'I6']
    assert corridor['roads'] == ['W2-I4', 'I4-I5', 'I5-I6', 'I6-E2']
    engine = page.locator('.emergency-car[data-emergency-kind="fire_engine"]')
    expect(engine).to_have_attribute('data-road', 'W2-I4')
    expect(page.locator('#corridor-status')).to_contain_text('Пожарная машина')
    page.locator('[data-speed="10"]').click()
    expect(engine).to_have_attribute('data-road', 'I6-E2', timeout=20000)
    expect(engine).to_have_count(0, timeout=10000)
    expect(page.locator('#corridor-status')).to_contain_text('покинул карту')
