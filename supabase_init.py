"""Set app.supabase so routes can reach the database."""
def init_app(flask_app) -> None:
    try:
        from app import supabase
        flask_app.supabase = supabase
    except Exception:
        pass
