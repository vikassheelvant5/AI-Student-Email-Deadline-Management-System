import os

from app import create_app

app = create_app(os.environ.get("FLASK_ENV", "development"))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "127.0.0.1")
    debug = os.environ.get("FLASK_DEBUG", "true").lower() in ["true", "1"]
    print(
        f"🚀 Starting Student AI Email & Deadline Management System on http://{host}:{port}"
    )
    app.run(host=host, port=port, debug=debug)
