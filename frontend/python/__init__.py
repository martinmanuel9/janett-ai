"""Magic UI components for Janett AI, wrapped as Dash components.

`npm --prefix frontend run build` generates this package from `frontend/`.
Don't edit the generated files; change the source in `frontend/` and build again.
"""

import json as _json
import os as _os

from . import _imports_
from ._imports_ import *
from ._imports_ import __all__

_basepath = _os.path.dirname(__file__)
with open(_os.path.join(_basepath, "package-info.json"), encoding="utf-8") as _f:
    _package = _json.load(_f)

package_name = _package["name"]
__version__ = _package["version"]

_js_dist = [
    {"relative_package_path": "janett_ui.min.js", "namespace": package_name},
    {"relative_package_path": "janett_ui.min.js.map", "namespace": package_name, "dynamic": True},
]
_css_dist = []

for _name in __all__:
    _component = getattr(_imports_, _name)
    _component._js_dist = _js_dist
    _component._css_dist = _css_dist
