"""Point d'entrée de l'applet Ambient : python -m ambient.applet"""

import sys

from .indicator import main

if __name__ == "__main__":
    sys.exit(main())
