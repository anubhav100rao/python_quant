nums = [1, 2, 3]
squares = map(lambda x: x * x, nums)

print(squares)       # map object
# print(list(squares))  # [1, 4, 9]

for i in squares:
    print(i)
