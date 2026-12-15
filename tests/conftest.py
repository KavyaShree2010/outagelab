import os

# Each test run uses a fresh SQLite file instead of PostgreSQL.
os.environ["DATABASE_URL"] = "sqlite:///./test-outagelab.db"
if os.path.exists("test-outagelab.db"):
    os.remove("test-outagelab.db")
