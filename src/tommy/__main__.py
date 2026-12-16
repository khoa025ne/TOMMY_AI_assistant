import sys

from .local_ops import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["run"]))
