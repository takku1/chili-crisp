import sys

n = int(sys.argv[1])
vals = [i * i % 1000003 for i in range(n)]
print(sum(vals) % 1000003, len(vals))
