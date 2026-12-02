"""Seeds and removes what the SAFE console browser walk needs: one temp admin. The lab nodes and
the console servers come from ``lab/scripts/seed_lab_console.py`` (run it first).
usage: console_seed.py setup | teardown     (setup prints "user password")"""

import sys

from tests.integration.webtools import PASSWORD, cleanup, make_user
from ztnms.core.config import Settings
from ztnms.core.roles import UserRole

settings = Settings()

if __name__ == "__main__":
    if sys.argv[1] == "teardown":
        cleanup(settings)
    else:
        cleanup(settings)
        print(make_user(settings, UserRole.ADMIN, tag="safe"), PASSWORD)
