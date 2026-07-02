from sortedcontainers import SortedDict

# --- CREATE ---
d = SortedDict({'c': 3, 'a': 1})
d['b'] = 2         # Adds a single pair
d.update({'e': 5, 'd': 4})  # Adds multiple pairs
# Current dict: SortedDict({'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5})

# --- READ ---
min_k, min_v = d.peekitem(0)
print(f"Min Pair: {min_k}: {min_v}")  # Output: Min Pair: a: 1

max_k, max_v = d.peekitem(-1)
print(f"Max Pair: {max_k}: {max_v}")  # Output: Max Pair: e: 5

print("Value for 'c':", d['c'])       # Output: 3

# --- UPDATE ---
d['c'] = 300       # Updates the value for key 'c'
# Current dict: SortedDict({'a': 1, 'b': 2, 'c': 300, 'd': 4, 'e': 5})

# --- DELETE ---
popped_min = d.peekitem(0)  # Removes and returns ('a', 1)
popped_max = d.peekitem(-1)  # Removes and returns ('e', 5)

del d['b']                 # Deletes key 'b'
val = d.pop('d')           # Deletes key 'd' and returns its value (4)

print("Final Dict:", d)    # Output: SortedDict({'c': 300})
