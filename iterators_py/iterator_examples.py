# iterable: an object we can loop over
# it must implement: __iter__()

nums = [1, 2, 3]
for x in nums:
    print(x)


# iterator: an object that produces values one by one and remembers where it is
# it implements __iter__() and __next__()

nums = [1, 2, 3]
it = iter(nums)
print(next(it))  # 1
print(next(it))  # 2
print(next(it))  # 3
# print(next(it))  # StopIteration

# once consumed, iterator is exhausted


# generator is a special iterator created by a function using yield

def squares(n):
    for i in range(n):
        yield i * i


for i in squares(10):
    print(i)


class Countdown:

    def __init__(self, start: int):
        self.current = start

    def __iter__(self):
        return self

    def __next__(self):
        if self.current <= 0:
            raise StopIteration
        value = self.current
        self.current -= 1
        return value


for x in Countdown(3):
    print(x)
