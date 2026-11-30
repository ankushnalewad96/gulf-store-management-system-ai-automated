"""Run with:  python -m dukaanpro"""

import sys

if "--demo" in sys.argv:
    from .demo import seed

    seed()
    print("Demo data added.")
else:
    from .ui.app import main

    main()
