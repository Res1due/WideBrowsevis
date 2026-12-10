"""Small metrics shared by the data and structure layers."""
from collections import Counter


def multiset_f1(left, right):
    a, b = Counter(left), Counter(right)
    if not a and not b:
        return 1.0
    return 2 * sum((a & b).values()) / (sum(a.values()) + sum(b.values()))
