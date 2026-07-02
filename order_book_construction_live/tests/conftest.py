import os
import sys

# Make `order_book.py` (one level up) importable when running `pytest` from
# anywhere inside the project.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
