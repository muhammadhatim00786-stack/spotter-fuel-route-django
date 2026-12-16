"""Vercel serverless entry point: exposes the Django WSGI app.

Vercel rewrites every request to this function and the rewritten path
replaces the original one, so vercel.json passes the original path as a
``path`` query parameter and this wrapper restores it as PATH_INFO
before Django routes the request.
"""

import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("DJANGO_DEBUG", "0")

from django.core.wsgi import get_wsgi_application  # noqa: E402

_django_app = get_wsgi_application()


def app(environ, start_response):
    query = urllib.parse.parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    original = [value for key, value in query if key == "path"]
    if original:
        environ["PATH_INFO"] = "/" + original[0].lstrip("/")
        environ["QUERY_STRING"] = urllib.parse.urlencode(
            [(key, value) for key, value in query if key != "path"]
        )
    return _django_app(environ, start_response)
