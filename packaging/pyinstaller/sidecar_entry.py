import multiprocessing
import sys

from frameflow.bundle_env import configure_bundle_environment

multiprocessing.freeze_support()
configure_bundle_environment()
if len(sys.argv) > 1:
    from frameflow.__main__ import main

    raise SystemExit(main(sys.argv[1:]))
from frameflow.sidecar import main

main()
