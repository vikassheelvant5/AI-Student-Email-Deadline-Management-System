import os

from app import create_app

app = create_app(os.environ.get("FLASK_ENV", "development"))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "0.0.0.0")
    debug = os.environ.get("FLASK_DEBUG", "true").lower() in ["true", "1"]
    print(
        f"🚀 Student AI Email & Deadline Management System running at:\n"
        f"   ➜ Local PC:      http://127.0.0.1:{port}\n"
        f"   ➜ Mobile Device: http://192.168.0.113:{port} (connect on same Wi-Fi)\n"
    )
    app.run(host=host, port=port, debug=debug)
