"""The deployed UI, built from the environment. Gunicorn serves `janett_ai.ui.wsgi:server`."""

import os

from janett_ai.ui.app import create_dash
from janett_ai.ui.client import ApiClient

_client = ApiClient(os.environ.get("JANETT_API_URL", "http://api:8000"), os.environ.get("JANETT_API_KEY", ""))
dash_app = create_dash(_client)
server = dash_app.server

# The dev server binds all interfaces so a container can expose it.
if __name__ == "__main__":
    dash_app.run(host="0.0.0.0", port=8050)
