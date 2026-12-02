# -*- coding: utf-8 -*-
"""`python -m langaccess` runs the same command line as the `langaccess` script.

On Windows the console script lives in a virtual environment's Scripts directory, which is not on
PATH until the environment is activated; the module form works either way.
"""
import sys

from .cli import main

if __name__ == '__main__':
    sys.exit(main())
