first = generate_traffic(network, scenario)
second = generate_traffic(network, scenario)

assert first == second

print("Количество машин:", len(first))
print("Первые 5 машин:", first[:5])
print("Воспроизводимость подтверждена")