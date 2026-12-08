import os
import tempfile
from pathlib import Path

# Test không được ghi vào logs/scrape.log thật của người dùng.
os.environ.setdefault('THREADVIRAL_LOG', str(Path(tempfile.gettempdir()) / 'threadviral-test-scrape.log'))
