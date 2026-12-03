import math

SLOTS_PER_DAY = 96
SLOTS_TOTAL = 7 * SLOTS_PER_DAY  # 672


def make_prices(count, base_price=5000, amplitude=3000):
    """Generates a sine-wave price curve"""
    prices = []
    for i in range(count):
        price = int(base_price + amplitude * math.sin(2 * math.pi * i / count))
        prices.append(price)
    return prices
