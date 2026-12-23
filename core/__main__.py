import sys

from shared.startup import installed

with installed("install.bat"):
    from core.cli import main

sys.exit(main())
