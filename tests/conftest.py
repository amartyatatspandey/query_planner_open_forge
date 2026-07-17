"""Make `import query_planner` work without an editable install when this
directory is checked out as `.../query_planner` (ecosystem layout or
`git clone ... query_planner`). Prefer `pip install -e .` for other clone names.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PARENT = _ROOT.parent
if _ROOT.name == "query_planner" and str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))
