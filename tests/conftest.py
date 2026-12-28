import concurrent.futures, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("AIRSCAN_DB", os.path.join(ROOT, "tests", ".tmp-airscan.db"))

from receivers import fmlist          # noqa: E402
fmlist._S["tried"] = float("inf")      # the tests never download the FM station list


class AtOnce:
    """Instead of the scanner's decoder process (scanner._POOL["ex"]): does the work here, before submit() returns."""
    def submit(self, fn, *a):
        f = concurrent.futures.Future(); f.set_result(fn(*a)); return f
