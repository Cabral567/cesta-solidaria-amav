from __future__ import annotations

import os

from app import create_app

app = create_app({"AUTO_SEED": True})

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "0.0.0.0")
    port = int(os.getenv("FLASK_PORT", "5000"))
    debug = os.getenv("FLASK_ENV", "development").lower() == "development"
    app.run(host=host, port=port, debug=debug)
