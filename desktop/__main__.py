from shared.startup import installed

with installed("install.bat console"):
    from desktop.app import main

raise SystemExit(main())
