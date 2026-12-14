import sys

n = int(sys.argv[1])
totals = {}
for i in range(n):
    sensor = i % 13
    totals[sensor] = totals.get(sensor, 0) + i * 7919 % 100003
print(sorted(totals.items()))
