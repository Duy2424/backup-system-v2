from shared.startup import installed

with installed("install.bat"):
    from agent.agent import main

main()
