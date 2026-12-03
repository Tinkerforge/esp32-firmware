import math

TEMP_COUNT = 48  # 48 hourly temperatures


def make_temperatures(count=TEMP_COUNT, base_temp=100, amplitude=150):
    """Generates a sine-wave temperature curve"""
    temps = []
    for i in range(count):
        temp = int(base_temp + amplitude * math.sin(2 * math.pi * i / count))
        temps.append(temp)
    return temps
