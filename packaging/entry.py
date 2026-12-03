"""PyInstaller 打包用的入口（apdetecter.exe）。"""

import sys

from apdetecter.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
