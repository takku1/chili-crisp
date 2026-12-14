import sys
from collections import Counter

n = int(sys.argv[1])
counts = Counter()
for i in range(n):
    counts[f"word-{i % 5000}"] += 1
print(len(counts), sum(counts.values()))
