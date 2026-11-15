"""Простая экстраполяция очередей по истории одного запуска."""


def predict_queues(snapshots, horizon_s, capacities=None):
    if horizon_s not in (300, 600):
        raise ValueError("Выберите прогноз на 5 или 10 минут.")
    # Observations must span two minutes: short bursts are not evidence of a trend.
    if len(snapshots) < 3 or snapshots[-1][0] - snapshots[0][0] < 120:
        return []
    last = snapshots[-1][0]
    series = {}
    for time_s, state in snapshots:
        if time_s < last - 600:
            continue
        for node, axes in state.get('intersections', {}).items():
            if not isinstance(axes, dict) or not all(isinstance(axes.get(axis), dict) for axis in ('NS', 'EW')):
                continue
            values = [axes[axis].get('queue') for axis in ('NS', 'EW')]
            if all(isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 for value in values):
                series.setdefault(node, []).append((time_s, sum(values)))
    predictions = []
    for node, points in sorted(series.items()):
        if len(points) < 3 or points[-1][0] - points[0][0] < 120:
            continue
        mean_t = sum(t for t, _ in points) / len(points)
        mean_q = sum(q for _, q in points) / len(points)
        denominator = sum((t - mean_t) ** 2 for t, _ in points)
        if not denominator:
            continue
        slope = sum((t - mean_t) * (q - mean_q) for t, q in points) / denominator
        predicted = max(0.0, mean_q + slope * (last + horizon_s - mean_t))
        capacity = (capacities or {}).get(node)
        if capacity:
            predicted = min(predicted, capacity)
        predictions.append({'intersection': node, 'current_queue': points[-1][1],
                            'predicted_queue': round(predicted, 1), 'samples': len(points),
                            'capacity': capacity, 'risk': bool(capacity and predicted / capacity > 0.6)})
    return predictions
