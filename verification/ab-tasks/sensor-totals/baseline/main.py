import sys

n = int(sys.argv[1])
rows = [(i % 13, i * 7919 % 100003) for i in range(n)]
totals = {}
for sensor, value in rows:
    totals[sensor] = totals.get(sensor, 0) + value
print(sorted(totals.items()))
