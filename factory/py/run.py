"""Entry point of the launchers bin/factory and bin/factory.cmd. They start Python with -I, which leaves this folder off sys.path."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from factory.cli import main  # noqa: E402

# The brief and the repo's text are UTF-8 with LF line endings; a Windows console would print them in its code page.
for stream in (sys.stdout, sys.stderr):
	stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")

sys.exit(main(sys.argv[1:]))
