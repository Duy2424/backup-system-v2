from shared.startup import installed

with installed("install.bat"):
    from server.server import main

main()
