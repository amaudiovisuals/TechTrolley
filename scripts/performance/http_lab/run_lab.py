#!/usr/bin/env python3
"""One-shot synthetic HTTP/PostgreSQL performance lab (never production).

The runner creates a new PostgreSQL 16 cluster on a private Unix socket, seeds
synthetic rows, runs an authenticated GET-only Gunicorn fixture on loopback and
executes four bounded k6 stages. No database URL or arbitrary HTTP target is
accepted. Only sanitized metrics leave the temporary directory.
"""
import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DB = 'tt_perf_staging'
USER = 'tt_perf_owner'
PORT = '55439'
LEVELS = (1, 5, 10, 25)


def clean_env(base):
    return {'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': str(base), 'TMPDIR': str(base),
            'PYTHONDONTWRITEBYTECODE': '1', 'LC_ALL': 'C.UTF-8'}


def child_env(base, nonce):
    env = clean_env(base)
    env.update(DJANGO_SETTINGS_MODULE='config.settings', DJANGO_ENV='staging', DJANGO_DEBUG='false',
               DJANGO_SECRET_KEY=secrets.token_urlsafe(64), DJANGO_ALLOWED_HOSTS='127.0.0.1',
               TT_INSTANCE_ID='perf-lab-' + nonce[:16], TT_LAB_INSTANCE='perf-lab-' + nonce[:16],
               TT_APP_ORIGIN='https://127.0.0.1', TT_EXTERNAL_AI_ENABLED='false',
               TT_DB_NAME=DB, TT_DB_USER=USER, TT_DB_PASSWORD=secrets.token_urlsafe(32),
               TT_DB_HOST=str(base / 'socket'), TT_DB_PORT=PORT, TT_DB_SSLMODE='disable',
               TT_MEDIA_ROOT=str(base / 'media'), TT_STATIC_ROOT=str(base / 'static'),
               TT_LAB_ROOT=str(base), TT_LAB_NONCE=nonce, PYTHONPATH=os.pathsep.join([str(ROOT / 'backend'), str(HERE)]))
    return env


def seed():
    # Called only by the orchestrator. Reject any pre-existing schema.
    base = Path(os.environ['TT_LAB_ROOT']).resolve()
    if not base.name.startswith('tt-pg-http-') or any((p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077)
            for p in (base, base / 'socket', base / 'data')):
        raise RuntimeError('Private lab directories required')
    from lab_wsgi import configure
    configure()
    import django
    django.setup()
    from django.db import connection
    from django.core.management import call_command
    connection.ensure_connection()
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.django_migrations')")
        if cursor.fetchone()[0] is not None:
            raise RuntimeError('Refusing existing database schema')
    call_command('check', verbosity=0)
    call_command('migrate', verbosity=0, interactive=False)
    from fixture import make_fixture
    fixture, tokens = make_fixture()
    # Private temp files only. No tokens, nonce, or fixture records in artifacts.
    with (base / 'fixture.json').open('x') as out:
        json.dump({'fixture': fixture, 'tokens': tokens}, out)
    if os.environ.get('TT_LAB_DIAGNOSE') == '1':
        from diagnose import diagnose
        with (base / 'diagnostic.json').open('x') as out:
            json.dump(diagnose(fixture, tokens[0]), out)
    connection.close()


def ensure_loopback():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def identify(port, nonce, instance, method='GET', path='/__tt_perf_fixture__', send_nonce=True):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        conn.request(method, path, headers={'X-TT-Perf-Nonce': nonce} if send_nonce else {})
        reply = conn.getresponse()
        status = reply.status
        payload = json.loads(reply.read())
    finally:
        conn.close()
    if method == 'GET' and path == '/__tt_perf_fixture__' and send_nonce:
        if status != 200 or payload != {'nonce': nonce, 'instance': instance}:
            raise RuntimeError('Wrong fixture identity')
    return status


def pg_connection(base):
    import psycopg2
    conn = psycopg2.connect(host=str(base / 'socket'), port=PORT, user=USER, dbname=DB,
                            connect_timeout=3, application_name='tt-lab-metrics')
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_setting('data_directory'), current_setting('listen_addresses')")
        name, directory, listeners = cur.fetchone()
        if name != DB or Path(directory).resolve() != base / 'data' or listeners:
            conn.close()
            raise RuntimeError('Unexpected metrics database')
    return conn


def pg_stats(base):
    with contextlib.closing(pg_connection(base)) as conn, conn.cursor() as cur:
        fields = ('xact_commit', 'xact_rollback', 'blks_read', 'blks_hit', 'temp_bytes', 'deadlocks')
        cur.execute('SELECT ' + ','.join(fields) + ' FROM pg_stat_database WHERE datname=current_database()')
        return dict(zip(fields, cur.fetchone()))


def process_sample(roots):
    # Linux runner only. RSS sums double-count shared mappings; approximate.
    processes = {}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            tail = path.read_text().rsplit(')', 1)[1].split()
            processes[int(path.parent.name)] = (int(tail[1]), int(tail[11]) + int(tail[12]), int(tail[21]))
        except (OSError, ValueError, IndexError):
            continue
    tree = set(roots)
    while True:
        children = {pid for pid, v in processes.items() if v[0] in tree}
        if children <= tree:
            break
        tree.update(children)
    ticks = {pid: processes[pid][1] for pid in tree if pid in processes}
    rss = sum(processes[pid][2] for pid in tree if pid in processes) * os.sysconf('SC_PAGE_SIZE')
    return ticks, rss, len(ticks)


class Monitor:
    def __init__(self, base, app_pid, pg_pid):
        self.base = base
        self.roots = [app_pid, pg_pid]
        self.stop = threading.Event()
        self.samples = []
        self.error = None
        self.thread = threading.Thread(target=self.collect, daemon=True)

    def collect(self):
        try:
            previous, _, _ = process_sample(self.roots)
            last = time.monotonic()
            with contextlib.closing(pg_connection(self.base)) as conn, conn.cursor() as cur:
                while not self.stop.wait(1):
                    now = time.monotonic()
                    ticks, rss, processes = process_sample(self.roots)
                    cpu_cores = sum(max(0, value - previous.get(pid, value)) for pid, value in ticks.items()) / os.sysconf('SC_CLK_TCK') / (now - last)
                    previous, last = ticks, now
                    cur.execute("SELECT state, COALESCE(wait_event_type,''), count(*) FROM pg_stat_activity "
                                "WHERE datname=current_database() AND pid <> pg_backend_pid() GROUP BY state, wait_event_type")
                    rows = cur.fetchall()
                    self.samples.append({'cpu_cores': cpu_cores, 'rss_bytes': rss, 'processes': processes,
                        'db_connections': sum(row[2] for row in rows),
                        'db_active': sum(row[2] for row in rows if row[0] == 'active'),
                        'db_waiting_active': sum(row[2] for row in rows if row[0] == 'active' and row[1])})
        except Exception as exc:
            self.error = type(exc).__name__

    def finish(self):
        self.stop.set()
        self.thread.join(timeout=6)
        if self.error or not self.samples or self.thread.is_alive():
            return {'status': 'incomplete', 'samples': len(self.samples), 'error': self.error}
        return {'status': 'sampled', 'samples': len(self.samples),
                'mean_cpu_cores': round(statistics.mean(x['cpu_cores'] for x in self.samples), 3),
                'peak_cpu_cores': round(max(x['cpu_cores'] for x in self.samples), 3),
                'peak_combined_rss_mb': round(max(x['rss_bytes'] for x in self.samples) / 1048576, 1),
                'peak_db_connections': max(x['db_connections'] for x in self.samples),
                'peak_db_active': max(x['db_active'] for x in self.samples),
                'peak_db_waiting_active': max(x['db_waiting_active'] for x in self.samples)}


def metrics_only(summary):
    # k6 summary exports aggregated data; never upload console or HTTP bodies.
    result = {}
    for name, values in summary.get('metrics', {}).items():
        if name.startswith(('http_', 'checks', 'iterations', 'iteration_duration', 'vus', 'data_')):
            result[name] = values
    return result


def run_lab(args, report):
    # This workflow intentionally runs only on Linux, in a disposable runner.
    if not sys.platform.startswith('linux') or os.getuid() == 0:
        raise RuntimeError('Run the non-root Linux disposable performance job')
    pg_bin, k6 = args.pg_bin.resolve(), args.k6.resolve()
    for name in ('postgres', 'initdb', 'pg_ctl', 'createdb'):
        if not (pg_bin / name).is_file():
            raise RuntimeError('Missing PostgreSQL binary: ' + name)
    pg_version = subprocess.check_output([str(pg_bin / 'postgres'), '--version'], text=True).strip()
    if not re.search(r'PostgreSQL\) 16\.', pg_version):
        raise RuntimeError('PostgreSQL 16 required')
    k6_version = subprocess.check_output([str(k6), 'version'], text=True).strip()
    if not k6_version.startswith('k6 v2.4.0 '):
        raise RuntimeError('Reviewed k6 v2.4.0 required')
    if not re.fullmatch(r'[a-f0-9]{40}', args.revision):
        raise RuntimeError('Exact candidate revision required')
    actual = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != args.revision:
        raise RuntimeError('Source revision mismatch')
    subprocess.run(['git', '-C', str(ROOT), 'diff', '--quiet', 'HEAD', '--', 'backend', 'scripts/performance/http_lab'], check=True)
    report.update(postgresql=pg_version, k6=k6_version, python=sys.version.split()[0],
                  revision=actual, gunicorn_workers=2, threads_per_worker=2,
                  host_available_cpus=len(os.sched_getaffinity(0)),
                  host_memory_mb=round(os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') / 1048576),
                  http_tls=False, no_production=True, read_only=True, stages=[])
    cpus = sorted(os.sched_getaffinity(0))
    taskset = shutil.which('taskset')
    server_cpus = cpus[:2]
    server_prefix = [taskset, '-c', ','.join(map(str, server_cpus))] if taskset else []
    load_prefix = [taskset, '-c', ','.join(map(str, cpus[2:]))] if taskset and len(cpus) > 2 else []
    report.update(server_cpu_affinity=len(server_cpus) if taskset else len(cpus),
                  load_generator_separate_cpu_affinity=bool(load_prefix), memory_limit_enforced=False)
    with tempfile.TemporaryDirectory(prefix='tt-pg-http-', dir='/tmp') as temporary:
        base = Path(temporary).resolve()
        base.chmod(0o700)
        for child in ('socket', 'media', 'static'):
            (base / child).mkdir(mode=0o700)
        nonce = secrets.token_urlsafe(32)
        env = child_env(base, nonce)
        if args.diagnose_only:
            env['TT_LAB_DIAGNOSE'] = '1'
        plain_env = clean_env(base)
        port = None if args.diagnose_only else ensure_loopback()
        report['loopback_only'] = True
        app = None
        pg_started = False
        def execute(cmd, **kwargs):
            return subprocess.run([str(x) for x in cmd], env=plain_env, check=True, **kwargs)
        with (base / 'postgres-setup.log').open('w') as db_log, (base / 'gunicorn.log').open('w') as app_log:
            try:
                execute([pg_bin / 'initdb', '--pgdata', base / 'data', '--username', USER,
                         '--auth-local=trust', '--auth-host=reject', '--encoding=UTF8', '--no-locale'],
                        stdout=db_log, stderr=subprocess.STDOUT, timeout=90)
                options = f"-k {shlex.quote(str(base / 'socket'))} -p {PORT} -c listen_addresses='' -c unix_socket_permissions=0700 -c shared_buffers=128MB -c max_connections=40 -c statement_timeout=15000"
                pg_started = True
                execute(server_prefix + [pg_bin / 'pg_ctl', '-D', base / 'data', '-l', base / 'postgres.log', '-o', options, '-w', 'start'],
                        stdout=db_log, stderr=subprocess.STDOUT, timeout=60)
                execute([pg_bin / 'createdb', '--host', base / 'socket', '--port', PORT, '--username', USER, DB],
                        stdout=db_log, stderr=subprocess.STDOUT, timeout=30)
                subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--seed'], cwd=ROOT / 'backend',
                               env=env, check=True, timeout=180, stdout=db_log, stderr=subprocess.STDOUT)
                packet = json.loads((base / 'fixture.json').read_text())
                fixture, tokens = packet['fixture'], packet['tokens']
                report['fixture'] = {key: fixture[key] for key in ('assets', 'events', 'supplier_companies', 'users', 'own_assets')}
                report['fixture']['populated_events'] = fixture['events']
                if args.diagnose_only:
                    report['method'] = 'Isolated PostgreSQL ORM timing and bounded EXPLAIN ANALYZE; no HTTP load'
                    report['diagnostic'] = json.loads((base / 'diagnostic.json').read_text())
                    report['success'] = True
                    return
                env['TT_LAB_PATHS'] = json.dumps(['/api/asset-stats/', '/api/assets/',
                    f"/api/assets/{fixture['asset_id']}/", '/api/conferences/', f"/api/conferences/{fixture['event_id']}/"])
                app = subprocess.Popen(server_prefix + [sys.executable, '-m', 'gunicorn', '--bind', f'127.0.0.1:{port}',
                    '--workers', '2', '--threads', '2', '--timeout', '30', 'lab_wsgi:build_application()'],
                    cwd=ROOT / 'backend', env=env, stdout=app_log, stderr=subprocess.STDOUT)
                ready = False
                for _ in range(60):
                    if app.poll() is not None:
                        raise RuntimeError('Private Gunicorn failed to start')
                    try:
                        identify(port, nonce, env['TT_LAB_INSTANCE'])
                        ready = True
                        break
                    except (OSError, http.client.HTTPException):
                        time.sleep(.25)
                if not ready:
                    raise RuntimeError('Private fixture identity not verified')
                # Test the route/method/nonce controls before sending any load.
                if (identify(port, nonce, env['TT_LAB_INSTANCE'], send_nonce=False) != 403 or
                    identify(port, nonce, env['TT_LAB_INSTANCE'], method='POST') != 405 or
                    identify(port, nonce, env['TT_LAB_INSTANCE'], path='/api/unapproved/') != 404):
                    raise RuntimeError('Fixture safety controls did not hold')
                report['fixture_guards_passed'] = True
                pg_pid = int((base / 'data' / 'postmaster.pid').read_text().splitlines()[0])
                for vus in LEVELS:
                    summary_file = base / f'k6-{vus}.json'
                    stage = {'vus': vus}
                    before = pg_stats(base)
                    monitor = Monitor(base, app.pid, pg_pid)
                    monitor.thread.start()
                    try:
                        with (base / f'k6-{vus}.log').open('w') as output:
                            result = subprocess.run(load_prefix + [str(k6), 'run', '--no-usage-report', '--summary-export',
                                str(summary_file), str(HERE / 'workload.js')], env=dict(plain_env,
                                TT_LAB_PORT=str(port), TT_LAB_VUS=str(vus), TT_LAB_NONCE=nonce,
                                TT_LAB_INSTANCE=env['TT_LAB_INSTANCE'], TT_LAB_FIXTURE=json.dumps(fixture),
                                TT_LAB_TOKENS=json.dumps(tokens)), stdout=output, stderr=subprocess.STDOUT, timeout=55)
                        stage['exit_code'] = result.returncode
                    finally:
                        stage['resources'] = monitor.finish()
                    after = pg_stats(base)
                    stage['postgres_delta'] = {key: after[key] - value for key, value in before.items()}
                    if summary_file.exists():
                        stage['metrics'] = metrics_only(json.loads(summary_file.read_text()))
                    report['stages'].append(stage)
                    print('Stage', vus, 'VU, exit', stage['exit_code'], 'resources', stage['resources']['status'], flush=True)
                    if stage['exit_code'] or not stage.get('metrics') or stage['resources']['status'] != 'sampled':
                        break
                    time.sleep(2)
                report['success'] = len(report['stages']) == len(LEVELS) and all(s['exit_code'] == 0 and
                    s.get('metrics') and s['resources']['status'] == 'sampled' for s in report['stages'])
            finally:
                if app is not None:
                    app.terminate()
                    try:
                        app.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        app.kill()
                        app.wait(timeout=5)
                if pg_started and (base / 'data' / 'postmaster.pid').exists():
                    execute([pg_bin / 'pg_ctl', '-D', base / 'data', '-m', 'fast', '-w', 'stop'],
                            stdout=db_log, stderr=subprocess.STDOUT, timeout=45)
                report['services_stopped'] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-bin', type=Path)
    parser.add_argument('--k6', type=Path)
    parser.add_argument('--revision')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--diagnose-only', action='store_true', help='Profile a few synthetic reads; no HTTP listener or load')
    parser.add_argument('--seed', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if args.seed:
        seed()
        return 0
    if not all((args.pg_bin, args.k6, args.revision, args.output)):
        parser.error('pg-bin, k6, exact revision and new output are required')
    output = args.output.resolve()
    if output.exists():
        parser.error('Refusing to overwrite a report')
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'success': False, 'method': 'isolated Linux HTTP lab; not AWS capacity or production SLA'}
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    try:
        run_lab(args, report)
    except (Exception, KeyboardInterrupt) as error:
        report['error'] = type(error).__name__ + ': ' + str(error)[:300]
        report['success'] = False
    with output.open('x') as out:
        json.dump(report, out, indent=2)
        out.write('\n')
    print(json.dumps(report, indent=2), flush=True)
    return 0 if report['success'] else 1


if __name__ == '__main__':
    sys.exit(main())
