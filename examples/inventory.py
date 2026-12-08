"""Simple example with no external dependencies."""
def available(received: int, sold: int) -> int:
    if sold > received:
        return 0
    return received - sold

total = 0
for shipment in range(1, 4):
    total += available(12, shipment)
print("Units available:", total)
print("Reorder?", total <= 10)
