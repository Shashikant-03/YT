import os
import tempfile

# Tests never touch the real data folder (the jobs' database, videos, the dashboard's events).
os.environ["AUTOPILOT_DATA"] = tempfile.mkdtemp(prefix="autopilot-test-")
