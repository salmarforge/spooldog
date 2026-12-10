"""Builds a small, believable library of made-up models for trying the site by hand or in the browser.

    python3 -s tests/make_fixture_library.py /tmp/some-folder     # writes <folder>/root and <folder>/data

Then start the server with PRINTS_ROOT=<folder>/root PRINTS_DATA=<folder>/data (see the project sheet).
The builder itself lives in app/demo_library.py, so the server can make the same library in demo mode.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
from demo_library import build  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print("root=%s\ndata=%s" % build(sys.argv[1]))
