"""Entry point of the launchers bin/factory and bin/factory.cmd. They start Python with -I, which leaves this folder off sys.path."""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# No __pycache__ in factory/: a target repo that does not ignore it would always show factory/ as changed, which blocks the
# panel's Go live. -I makes Python ignore PYTHONDONTWRITEBYTECODE, so it is set here.
sys.dont_write_bytecode = True
# Advisory GHSA-3h66-66xg-xqfm, section A. Before the factory's own imports; the programs it starts get it too.
if os.name == "nt":
	os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"

from factory.cli import main


class ReaderMayLeave:
	"""stdout for a reader that may stop early (`factory start ... | head -1`). Once a write fails, the rest of the output is
	dropped and the command still finishes its work: a reader that left is not an error. Windows reports it as EINVAL,
	not as a broken pipe, so any OSError on stdout counts."""

	def __init__(self, stream):
		self._stream = stream
		self._gone = False

	def write(self, text):
		if not self._gone:
			try:
				return self._stream.write(text)
			except OSError:
				self._gone = True
		return len(text)

	def flush(self):
		if not self._gone:
			try:
				self._stream.flush()
			except OSError:
				self._gone = True

	def __getattr__(self, name):
		return getattr(self._stream, name)


# The brief and the repo's text are UTF-8 with LF line endings; a Windows console would print them in its code page.
for stream in (sys.stdout, sys.stderr):
	assert isinstance(stream, io.TextIOWrapper)
	stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
out = ReaderMayLeave(sys.stdout)
sys.stdout = out

code = main(sys.argv[1:])
out.flush()
# Python flushes the real stdout again at exit; point it at nothing so a reader that left gives no exit-time error.
if out._gone and sys.__stdout__:
	os.dup2(os.open(os.devnull, os.O_WRONLY), sys.__stdout__.fileno())
sys.exit(code)
