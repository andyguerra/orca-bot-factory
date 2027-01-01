# shellcheck shell=bash disable=SC2034 # read by factory/py/factory/config.py; nothing sources it
# This project's own settings: lines NAME="value", only where they differ from the program's (factory/defaults/config.sh lists
# them all). They count once they are on the main branch. What is one person's choice (hours, models, time zone) is not here.
FACTORY_PROJECT_TITLE="Orca Bot Factory"
FACTORY_MAX_ROUNDS="1"   # written out although it is the default: this file is on the protected list, factory/defaults/ is not (#271)
FACTORY_PROTECTED_PATHS="tools/dev/verify.sh test.sh .github/ .factory/"
FACTORY_LIAISON_ISSUE="37"
