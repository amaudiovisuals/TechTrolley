"""Private loopback-only HTTP fixture. Not an application/deployment endpoint."""
import hmac
import json
import os
from pathlib import Path

from django.core.wsgi import get_wsgi_application
from django.db.backends.signals import connection_created

DB_NAME = 'tt_perf_staging'
DB_USER = 'tt_perf_owner'


def verify_database(sender, connection, **kwargs):
    cfg = connection.settings_dict
    expected = Path(os.environ['TT_LAB_ROOT']).resolve()
    if (connection.vendor != 'postgresql' or cfg['NAME'] != DB_NAME or
            cfg['USER'] != DB_USER or cfg['HOST'] != str(expected / 'socket')):
        raise RuntimeError('Refusing non-lab database configuration')
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_setting('data_directory'), current_setting('listen_addresses')")
        name, directory, listeners = cursor.fetchone()
    if name != DB_NAME or Path(directory).resolve() != expected / 'data' or listeners:
        raise RuntimeError('Refusing non-lab PostgreSQL cluster')


def configure():
    from django.conf import settings
    if (settings.RUNTIME_ENVIRONMENT != 'staging' or
            settings.RUNTIME_INSTANCE_ID != os.environ['TT_LAB_INSTANCE'] or
            settings.EXTERNAL_AI_ENABLED or settings.DEBUG or
            settings.EMAIL_BACKEND != 'django.core.mail.backends.dummy.EmailBackend' or
            settings.DATABASES['default']['NAME'] != DB_NAME or
            settings.DATABASES['default']['HOST'] != str(Path(os.environ['TT_LAB_ROOT']) / 'socket')):
        raise RuntimeError('Refusing unsafe staging settings')
    connection_created.connect(verify_database, weak=False)


def build_application():
    configure()
    django_app = get_wsgi_application()
    allowed = set(json.loads(os.environ['TT_LAB_PATHS']))
    nonce = os.environ['TT_LAB_NONCE']

    def response(start, status, value):
        start(status, [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')])
        return [json.dumps(value).encode()]

    def application(environ, start_response):
        if environ.get('REMOTE_ADDR') != '127.0.0.1':
            return response(start_response, '403 Forbidden', {'error': 'loopback_only'})
        if not hmac.compare_digest(environ.get('HTTP_X_TT_PERF_NONCE', ''), nonce):
            return response(start_response, '403 Forbidden', {'error': 'fixture_identity_required'})
        if environ.get('REQUEST_METHOD') != 'GET':
            return response(start_response, '405 Method Not Allowed', {'error': 'read_only_lab'})
        path = environ.get('PATH_INFO', '')
        if path == '/__tt_perf_fixture__':
            return response(start_response, '200 OK', {'nonce': nonce, 'instance': os.environ['TT_LAB_INSTANCE']})
        if path not in allowed:
            return response(start_response, '404 Not Found', {'error': 'not_a_lab_route'})
        # Deliberate loopback-only simulation of the HTTPS ingress metadata:
        # the load-generator-to-Gunicorn connection itself is HTTP, not TLS.
        environ['wsgi.url_scheme'] = 'https'
        environ.pop('HTTP_X_FORWARDED_PROTO', None)
        return django_app(environ, start_response)

    return application


# Gunicorn calls the factory; seeding imports only configure/verify_database.
