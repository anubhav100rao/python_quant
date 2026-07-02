from functools import wraps


def timer_decorator(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        import time
        # now = time.perf_counter()
        now = time.time()
        result = func(*args, *kwargs)
        # end = time.perf_counter()
        end = time.time()
        print(f"Execution time for {func.__name__}: {end - now}")
        return result
    return wrapper


@timer_decorator
def heavy_computation():
    total = sum(i * i for i in range(1000000))
    return total


heavy_computation()

# The Class Decorator


def auto_repr(cls):
    """A decorator that adds a custom string representation to a class."""

    def custom_repr(self):
        # Grabs all instance variables and formats them as key=value
        attrs = ', '.join(f"{key}={value!r}" for key,
                          value in self.__dict__.items())
        return f"{cls.__name__}({attrs})"

    # Attach the new method to the class
    cls.__repr__ = custom_repr

    # Return the modified class
    return cls

# Using the Decorator


@auto_repr
class Car:
    def __init__(self, make, model, year):
        self.make = make
        self.model = model
        self.year = year


# Let's test it out
my_car = Car("Toyota", "Corolla", 2022)

# Without the decorator, this would print something like: <__main__.Car object at 0x7f8b...>
# With the decorator, it prints nicely:
print(my_car)
