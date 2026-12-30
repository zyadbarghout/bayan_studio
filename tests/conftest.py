import os
import tempfile

os.environ["BAYAN_HOME"] = tempfile.mkdtemp(prefix="bayan-test-")  # before bayan is imported
