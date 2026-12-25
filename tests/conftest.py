import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("AIRSCAN_DB", os.path.join(ROOT, "tests", ".tmp-airscan.db"))

from receivers import fmlist          # noqa: E402
fmlist._update = lambda *a: None        # the tests never download the FM station list
