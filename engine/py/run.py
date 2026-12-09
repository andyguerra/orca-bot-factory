"""Entry point of the launchers bin/factory and bin/factory.cmd. They start Python with -I, which leaves this folder off sys.path."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from factory.cli import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
