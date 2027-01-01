"""Read-only PostgreSQL ORM timing/plan diagnosis for the disposable lab."""
from collections import defaultdict
import hashlib
import re
import time


def safe_plan(plan):
    """Emit plan topology and measured work, not SQL, values, or filters."""
    nodes = []
    def visit(node, depth):
        if len(nodes) >= 100:
            return
        fields = ('Node Type', 'Parent Relationship', 'Subplan Name', 'Relation Name', 'Index Name',
                  'Join Type', 'Plan Rows', 'Actual Rows', 'Actual Loops', 'Rows Removed by Filter',
                  'Rows Removed by Join Filter', 'Shared Hit Blocks', 'Shared Read Blocks',
                  'Temp Read Blocks', 'Temp Written Blocks')
        nodes.append({'depth': depth, **{key: node[key] for key in fields if key in node}})
        for child in node.get('Plans', []):
            visit(child, depth + 1)
    visit(plan['Plan'], 0)
    return {'planning_ms': plan.get('Planning Time'), 'execution_ms': plan.get('Execution Time'),
            'nodes': nodes}


def diagnose(fixture, token):
    from django.db import connection
    from django.test import Client
    connection.ensure_connection()
    client = Client()
    route_paths = {
        'scan_compact': '/api/assets/?all=true&include_containers=true&scan_index=compact-v1',
        'inventory_all': '/api/assets/?all=true&search=',
        'inventory_page': '/api/assets/?page=1',
        'conferences_all': '/api/conferences/',
    }
    results = {}
    explained = set()
    for name, path in route_paths.items():
        queries = defaultdict(lambda: {'count': 0, 'ms': 0.0, 'max_ms': 0.0, 'tables': []})
        slowest = None
        def record(execute, sql, params, many, context):
            nonlocal slowest
            start = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                elapsed = (time.perf_counter() - start) * 1000
                signature = hashlib.sha256(sql.encode()).hexdigest()[:16]
                entry = queries[signature]
                entry['count'] += 1
                entry['ms'] += elapsed
                entry['max_ms'] = max(entry['max_ms'], elapsed)
                entry['tables'] = sorted(set(re.findall(r'(?:FROM|JOIN) "([A-Za-z0-9_]+)"', sql, re.I)))
                if sql.lstrip().upper().startswith('SELECT') and not many and (slowest is None or elapsed > slowest[0]):
                    slowest = (elapsed, signature, sql, params)
        start = time.perf_counter()
        with connection.execute_wrapper(record):
            response = client.get(path, secure=True, HTTP_HOST='127.0.0.1', HTTP_AUTHORIZATION='Token ' + token,
                                  HTTP_ACCEPT='application/json')
            body = response.content
        request_ms = (time.perf_counter() - start) * 1000
        payload = response.json()
        expected = (payload.get('count') == fixture['assets'] and len(payload['rows']) == fixture['assets']
                    if name == 'scan_compact' else
                    len(payload) == fixture['assets'] if name == 'inventory_all' else
                    len(payload['results']) == 50 if name == 'inventory_page' else
                    len(payload) == fixture['events'])
        if response.status_code != 200 or not expected:
            raise RuntimeError('Diagnostic response did not match the fixture')
        total = sum(q['ms'] for q in queries.values())
        result = {'status': response.status_code, 'response_bytes': len(body), 'elapsed_ms': round(request_ms, 3),
                  'query_count': sum(q['count'] for q in queries.values()), 'execute_ms': round(total, 3),
                  'other_ms': round(request_ms - total, 3), 'top_signatures': [
                     {'signature': key, **{k: round(v, 3) if isinstance(v, float) else v for k, v in value.items()}}
                     for key, value in sorted(queries.items(), key=lambda item: -item[1]['ms'])[:6]]}
        if slowest:
            _, signature, sql, params = slowest
            if signature not in explained:
                explained.add(signature)
                try:
                    with connection.cursor() as cur:
                        cur.execute('EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) ' + sql, params)
                        plan = cur.fetchone()[0]
                    if isinstance(plan, str):
                        import json
                        plan = json.loads(plan)
                    result['slowest_select_plan'] = {'signature': signature, **safe_plan(plan[0])}
                except Exception as exc:
                    result['slowest_select_plan'] = {'signature': signature, 'error': type(exc).__name__}
            else:
                result['slowest_select_plan'] = {'signature': signature, 'duplicate_of_earlier_plan': True}
        results[name] = result
    return results
