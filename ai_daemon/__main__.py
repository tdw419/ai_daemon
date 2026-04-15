"""Allow running: python -m ai_daemon [args]"""
import os
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
