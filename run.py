import os

from app import create_app

app = create_app(os.environ.get("FLASK_ENV", "development"))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "0.0.0.0")
    debug = os.environ.get("FLASK_DEBUG", "true").lower() in ["true", "1"]

    base_dir = os.path.abspath(os.path.dirname(__file__))
    env_file = os.path.join(base_dir, ".env")
    extra_files = [env_file] if os.path.exists(env_file) else None

    with app.app_context():
        from app.services.gmail_service import GmailService
        from app.services.supabase_auth_service import SupabaseAuthService

        sb_ok, sb_reason = SupabaseAuthService.get_configuration_status()
        gm_ok = GmailService.is_configured()
        print(
            f"🚀 Student AI Email & Deadline Management System running at:\n"
            f"   ➜ Local PC:      http://127.0.0.1:{port}\n"
            f"   ➜ Mobile Device: http://192.168.0.113:{port} (connect on same Wi-Fi)\n"
            f"   ➜ Supabase Auth: {'READY' if sb_ok else f'SETUP NEEDED ({sb_reason})'}\n"
            f"   ➜ Gmail API:     {'READY' if gm_ok else 'SETUP NEEDED'}\n"
        )

    app.run(host=host, port=port, debug=debug, extra_files=extra_files)
