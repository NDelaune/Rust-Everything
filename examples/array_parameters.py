def last_unit(units: list[int]) -> int:
    return units[-1]

def total_endpoints(units: list[int]) -> int:
    return units[0] + last_unit(units)

stock = [12, 8, 20]
stock[2] = stock[2] + 5
print("First and last:", total_endpoints(stock))
