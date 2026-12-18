import sys
from pathlib import Path

# Make backend/ importable (config, db_config, services, routers) when running pytest.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
