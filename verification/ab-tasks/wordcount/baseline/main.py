import sys
from collections import Counter

n = int(sys.argv[1])
lines = [f"word-{i % 5000}" for i in range(n)]
counts = Counter(lines)
print(len(counts), sum(counts.values()))
