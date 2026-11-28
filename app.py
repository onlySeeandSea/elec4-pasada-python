"""Entry point.

    python app.py            -> development server on http://127.0.0.1:5000
    flask --app app run      -> same, using the Flask command
    gunicorn app:app         -> production (Render, Railway)
"""
import os

from pasada import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=os.environ.get("FLASK_DEBUG") == "1")
