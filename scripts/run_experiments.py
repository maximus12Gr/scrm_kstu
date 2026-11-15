"""Run the 45 paired experiments and write their data and report."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from statistics import mean, stdev
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analytics import COMPARISON_MODES, CUMULATIVE_WAIT, integrate, metric_points
from app.forecast import predict_queues
from app.simulation.traffic_engine import TrafficEngine

SCENARIOS = {"S1": "Обычный день", "S2": "Час пик", "S3": "Перекрытие дороги"}
MODES = dict(zip(COMPARISON_MODES, ("Фиксированный", "Адаптивный", "Согласованный")))
SEEDS = (42, 43, 44, 45, 46)
FIELDS = {"avg_wait_s": "Ожидание, с", "queue_vehicles": "Очередь, авто",
          "avg_speed_kmh": "Скорость, км/ч", "throughput_veh_h": "Пропускная способность, авто/ч",
          "avg_travel_time_s": "Время поездки, с", "avg_stops_per_vehicle": "Остановки на поездку"}


def evaluate_forecast(snapshots, horizon, capacities):
    """Compare predictions to future observations, using past input only."""
    errors, baseline = [], []
    stride = 30  # Forecast every 300 model seconds on the 10-second grid.
    steps = horizon // 10
    for i in range(30, len(snapshots) - steps, stride):
        future = snapshots[i + steps][1]["intersections"]
        for row in predict_queues(snapshots[:i + 1], horizon, capacities):
            actual = sum(axis["queue"] for axis in future[row["intersection"]].values())
            errors.append(abs(row["predicted_queue"] - actual))
            baseline.append(abs(row["current_queue"] - actual))
    return {"count": len(errors), "error_sum": sum(errors), "baseline_sum": sum(baseline)}


def run_case(network, scenario, mode, seed):
    engine = TrafficEngine(network, scenario, seed, mode)
    snapshots = [(0, engine.get_state())]
    while not engine.finished:
        target = min(engine.duration, engine.time + 10)
        while engine.time + 1e-9 < target:
            engine.step(min(0.1, target - engine.time))
        state = engine.get_state()
        snapshots.append((engine.time, {"stats": state["stats"], "intersections": state["intersections"]}))
    summary = engine.summary()
    row = integrate(metric_points(snapshots), engine.time, CUMULATIVE_WAIT)
    capacities = {}
    for road in engine.roads.values():
        capacities[road.to] = capacities.get(road.to, 0) + road.capacity
    return {"scenario": scenario, "mode": mode, "seed": seed, "duration_s": engine.time,
            "arrived": engine.total_arrivals, "completed_trips": summary["completed_trips"],
            **row["metrics"], **{k: summary[k] for k in ("avg_travel_time_s", "avg_stops_per_vehicle")},
            "forecast": {str(h): evaluate_forecast(snapshots, h, capacities) for h in (300, 600)}}


def write_report(output, rows, network_hash, engine_hash):
    output.mkdir(parents=True, exist_ok=True)
    with (output / "experiments.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        columns = [k for k in rows[0] if k != "forecast"]
        writer = csv.DictWriter(stream, columns, delimiter=";", extrasaction="ignore")
        writer.writeheader()
        writer.writerows({k: str(v).replace(".", ",") if isinstance(v, float) else v
                          for k, v in row.items()} for row in rows)
    (output / "experiments.json").write_text(json.dumps({
        "step_s": 0.1, "sample_s": 10, "network_sha256": network_hash, "engine_sha256": engine_hash, "runs": rows
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def group(scenario, mode):
        return [row for row in rows if (row["scenario"], row["mode"]) == (scenario, mode)]

    metrics = {s: {m: {k: (mean(values), stdev(values)) if len(values) >= 2 else (None, None)
                        for k in FIELDS
                        for values in [[row[k] for row in group(s, m) if row[k] is not None]]}
                   for m in MODES} for s in SCENARIOS}
    fmt = lambda value: f"{value:.2f}".replace(".", ",")
    report = ["# Итоговое сравнение режимов светофоров", "",
              "Выполнены 45 запусков: три ситуации, три режима, пять общих seed (42–46) на каждую пару. "
              "Каждый запуск охватывает 3600 модельных секунд. Шаг модели 0,1 с, замеры каждые 10 с. "
              "Согласованный режим использовал коридор по умолчанию из штатной сети. "
              "Ручные команды и приоритетный проезд не применялись. Для каждого сочетания ситуации и seed "
              "проверено одинаковое число поступивших на въезды машин.", "",
              "В таблице приведены среднее и выборочное стандартное отклонение по пяти запускам. "
              "Ожидание — накопленное время стоянки в расчёте на въехавший автомобиль к концу прогона. "
              "Очередь и скорость усреднены по модельному времени. Время поездки и число остановок "
              "рассчитаны по завершившим поездку автомобилям.", "",
              "| Ситуация | Режим | " + " | ".join(FIELDS.values()) + " |",
              "|---|---|" + "---:|" * len(FIELDS)]
    for s, label in SCENARIOS.items():
        for m, mode_label in MODES.items():
            values = metrics[s][m]
            cells = [f"{fmt(a)} ± {fmt(b)}" if a is not None else "—" for a, b in values.values()]
            report.append("| " + " | ".join((label, mode_label, *cells)) + " |")
    report.extend(["", "![Среднее ожидание и очереди по ситуациям](comparison.svg)", ""])
    for s, label in SCENARIOS.items():
        best_wait = min(MODES, key=lambda m: metrics[s][m]["avg_wait_s"][0])
        best_queue = min(MODES, key=lambda m: metrics[s][m]["queue_vehicles"][0])
        best_flow = max(MODES, key=lambda m: metrics[s][m]["throughput_veh_h"][0])
        report.append(f"- **{label}.** Меньше всего ожидание у режима «{MODES[best_wait]}», "
                      f"средняя очередь у режима «{MODES[best_queue]}», "
                      f"больше всего машин пропустил режим «{MODES[best_flow]}».")
    fixed = metrics["S2"]["fixed"]["avg_wait_s"][0]
    adaptive = metrics["S2"]["adaptive"]["avg_wait_s"][0]
    change = 100 * (fixed - adaptive) / fixed
    verdict = "подтвердилась" if change >= 10 else "не подтвердилась"
    report.extend(["", f"Гипотеза ТЗ о снижении среднего ожидания в час пик минимум на 10 % {verdict}. "
                   f"Изменение относительно фиксированного режима по формуле "
                   f"(фиксированный − адаптивный) / фиксированный составило {fmt(change)} %.",
                   "Результат относится к этой сети, потокам и выбранному коридору. "
                   "Действующий адаптивный движок также может выбирать свободный поворот, поэтому "
                   "разница отражает работу режима целиком, включая выбор поворотов. "
                   "При сравнении ожидания следует также учитывать пропускную способность и очереди: "
                   "режимы пропускают через сеть разное число машин, а ожидание на внешних въездах "
                   "в показатель стоянки внутри сети не входит.", "", "## Проверка прогноза", "",
                   "Прогноз строился только по предшествующим снимкам. Значения сверялись со снимком "
                   "той же модели через 5 или 10 минут. Оценка ограничена вместимостью подходов. "
                   "Базовый прогноз оставляет очередь неизменной.", "",
                   "| Горизонт | Число проверок | Средняя абсолютная ошибка, авто | Базовый прогноз, авто |",
                   "|---|---:|---:|---:|"])
    for h in (300, 600):
        checks = [row["forecast"][str(h)] for row in rows]
        count = sum(v["count"] for v in checks)
        report.append(f"| {h // 60} мин | {count} | {fmt(sum(v['error_sum'] for v in checks) / count)} "
                      f"| {fmt(sum(v['baseline_sum'] for v in checks) / count)} |")
    report.extend(["", "Сырые результаты: [CSV](experiments.csv), [JSON](experiments.json). "
                   "Повторение из корня проекта: python scripts/run_experiments.py --workers 4.", ""])
    (output / "README.md").write_text("\n".join(report), encoding="utf-8")
    write_html(output / "report.html", report)
    draw_chart(output / "comparison.svg", metrics)


def write_html(path, report):
    """Render the generated rows and prose without a Markdown dependency."""
    content = []
    in_table = False
    for line in report:
        if line.startswith("|"):
            if line.startswith("|---"):
                continue
            tag = "td" if in_table else "th"
            if not in_table:
                content.append('<div class="table"><table>')
                in_table = True
            cells = (f"<{tag}>{escape(cell.strip())}</{tag}>" for cell in line.strip("|").split("|"))
            content.append("<tr>" + "".join(cells) + "</tr>")
            continue
        if in_table:
            content.append("</table></div>")
            in_table = False
        if line.startswith("# "):
            content.append("<h1>" + escape(line[2:]) + "</h1>")
        elif line.startswith("## "):
            content.append("<h2>" + escape(line[3:]) + "</h2>")
        elif line.startswith("!["):
            content.append('<img src="comparison.svg" alt="Сравнение ожидания и очередей в трёх ситуациях">')
        elif line.startswith("Сырые результаты"):
            content.append('<p><a href="experiments.csv" download>Скачать CSV</a> · '
                           '<a href="experiments.json" download>Скачать JSON</a></p>')
        elif line:
            content.append("<p>" + escape(line.removeprefix("- ").replace("**", "")) + "</p>")
    head = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Итоговое сравнение режимов светофоров</title>
<style>body{font:16px/1.55 system-ui,sans-serif;color:#17354a;margin:2rem auto;padding:0 1rem;max-width:1120px}
img{max-width:100%;height:auto}.table{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:9px;border-bottom:1px solid #cedde5;text-align:left}th{background:#edf5f7;color:#14384f}
a{color:#075f99}</style><main>"""
    path.write_text(head + "\n".join(content) + "</main></html>\n", encoding="utf-8")


def draw_chart(path, data):
    colors = ("#087e76", "#406cb0", "#a76624")
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="550" viewBox="0 0 1000 550" '
           'role="img" aria-label="Среднее ожидание и длина очередей по режимам">',
           '<rect width="1000" height="550" fill="white"/>',
           '<g font-family="Arial,sans-serif" fill="#203447">']
    for plot, metric in enumerate(("avg_wait_s", "queue_vehicles")):
        left, top = 55 + plot * 500, 80
        chart_height = 340
        maximum = max(sum(data[s][m][metric]) for s in SCENARIOS for m in MODES) * 1.12 or 1
        svg.append(f'<text x="{left}" y="42" font-size="20">{FIELDS[metric]}</text>')
        for tick in range(5):
            y = top + chart_height * (1 - tick / 4)
            value = maximum * tick / 4
            svg.append(f'<path d="M{left} {y}h420" stroke="#dce5e9"/>')
            svg.append(f'<text x="{left - 8}" y="{y + 4}" text-anchor="end" font-size="11">{value:.0f}</text>')
        for i, (scenario, label) in enumerate(SCENARIOS.items()):
            x = left + 18 + i * 140
            svg.append(f'<text x="{x + 48}" y="447" text-anchor="middle" font-size="12">{label}</text>')
            for j, mode in enumerate(MODES):
                value, deviation = data[scenario][mode][metric]
                center = x + j * 34 + 14
                y = top + chart_height * (1 - value / maximum)
                y_low = top + chart_height * (1 - max(0, value - deviation) / maximum)
                y_high = top + chart_height * (1 - (value + deviation) / maximum)
                svg.append(f'<rect x="{center - 13}" y="{y}" width="26" height="{top + chart_height - y}" fill="{colors[j]}"><title>{MODES[mode]}: {value:.2f} ± {deviation:.2f}</title></rect>')
                svg.append(f'<path d="M{center} {y_low}V{y_high}m-5 0h10M{center - 5} {y_low}h10" stroke="#203447"/>')
    for i, text in enumerate(MODES.values()):
        x = 155 + 240 * i
        svg.append(f'<rect x="{x}" y="490" width="17" height="17" fill="{colors[i]}"/>')
        svg.append(f'<text x="{x + 24}" y="504" font-size="14">{text}</text>')
    svg.append('</g></svg>')
    path.write_text("\n".join(svg) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "experiments")
    args = parser.parse_args()
    network_bytes = (ROOT / "backend/data/network.json").read_bytes()
    network_hash = sha256(network_bytes).hexdigest()
    engine_hash = sha256((ROOT / "backend/app/simulation/traffic_engine.py").read_bytes()).hexdigest()
    network = json.loads(network_bytes)
    cases = [(s, m, seed) for s in SCENARIOS for m in MODES for seed in SEEDS]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_case, network, s, m, seed) for s, m, seed in cases]
        rows = []
        for future in futures:
            row = future.result()
            rows.append(row)
            print(f"{len(rows)}/{len(cases)}: {row['scenario']} {row['mode']} seed={row['seed']}", flush=True)
    for scenario in SCENARIOS:
        for seed in SEEDS:
            pair = [row for row in rows if row["scenario"] == scenario and row["seed"] == seed]
            if len({row["arrived"] for row in pair}) != 1 or len({row["duration_s"] for row in pair}) != 1:
                raise RuntimeError(f"Несопоставимые прогоны для {scenario} seed={seed}")
    write_report(args.output, rows, network_hash, engine_hash)


if __name__ == "__main__":
    main()
