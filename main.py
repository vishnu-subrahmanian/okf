"""okf entry point.

Run via:
    python main.py generate <bundle_name> [options]
    python main.py validate <bundle_path>

Or install the package and use the `okf` script directly.
"""

from cli import main

if __name__ == "__main__":
    main()
