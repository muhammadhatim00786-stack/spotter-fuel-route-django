"""WSGI entry point.

On Vercel every request is rewritten to the serverless function and the
rewritten path replaces the original one, so vercel.json passes the
original path as a ``path`` query parameter. This wrapper restores it as
PATH_INFO before Django routes the request. Locally the parameter is
absent and the wrapper is a no-op.
"""

import os
import urllib.parse

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
_django_application = get_wsgi_application()


def application(environ, start_response):
    query = urllib.parse.parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    original = [value for key, value in query if key == "path"]
    if original:
        environ["PATH_INFO"] = "/" + original[0].lstrip("/")
        environ["QUERY_STRING"] = urllib.parse.urlencode(
            [(key, value) for key, value in query if key != "path"]
        )
    return _django_application(environ, start_response)
