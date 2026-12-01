import os
import sys
import types

# Settings are read once at import time, so test configuration comes first.
os.environ.setdefault("JWT_SECRET", "ledger-tests-secret-key-with-32-plus-chars")
os.environ.setdefault("DATABASE_URL", "postgresql://unused:unused@127.0.0.1:1/unused")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/0")

# The offline test environment lacks the psycopg[pool] extra. The services
# under test never touch a real pool, so a minimal stand-in is enough.
try:
    import psycopg_pool  # noqa: F401
except ModuleNotFoundError:
    shim = types.ModuleType("psycopg_pool")

    class PoolTimeout(Exception):
        pass

    class ConnectionPool:
        def __init__(self, *args, **kwargs):
            # Instantiated at src.database import time; never used in tests.
            pass

    shim.PoolTimeout = PoolTimeout
    shim.ConnectionPool = ConnectionPool
    sys.modules["psycopg_pool"] = shim
