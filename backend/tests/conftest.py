"""Default to a throw-away SQLite database; set DATABASE_URL to test on PostgreSQL."""
import os
import tempfile

_dir = tempfile.mkdtemp(prefix="qr-test-")
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{_dir}/test.db")
os.environ.setdefault("UPLOAD_DIR", f"{_dir}/uploads")
os.environ["OPENROUTER_API_KEY"] = ""  # tests never call the real service
