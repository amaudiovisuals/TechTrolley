// Bounded READ-ONLY PostgreSQL HTTP lab. No arbitrary target URLs.
import http from 'k6/http';
import { check, sleep, fail } from 'k6';
import exec from 'k6/execution';

const port = Number(__ENV.TT_LAB_PORT);
const vus = Number(__ENV.TT_LAB_VUS);
const nonce = __ENV.TT_LAB_NONCE;
const instance = __ENV.TT_LAB_INSTANCE;
if (!Number.isInteger(port) || port < 1024 || port > 65535 ||
    ![1, 5, 10, 25].includes(vus) || typeof nonce !== 'string' || nonce.length < 30 ||
    typeof instance !== 'string' || !instance.startsWith('perf-lab-')) {
  throw Error('Use the isolated HTTP lab runner');
}
const base = 'http://127.0.0.1:' + port;
const fixture = JSON.parse(__ENV.TT_LAB_FIXTURE);
const tokens = JSON.parse(__ENV.TT_LAB_TOKENS);
if (fixture.assets !== 10000 || fixture.events !== 100 || !Array.isArray(tokens) || tokens.length < vus)
  throw Error('Unexpected synthetic dataset');

export const options = {
  scenarios: { lab: { executor: 'constant-vus', vus, duration: '20s', gracefulStop: '15s' } },
  maxRedirects: 0,
  thresholds: {
    http_req_failed: ['rate<0.01'],
    checks: ['rate==1'],
    'http_reqs{route:stats}': ['count>0'],
    'http_req_duration{route:stats}': ['p(95)<1000'],
    'http_reqs{route:inventory_page}': ['count>0'],
    'http_req_duration{route:inventory_page}': ['p(95)<1000'],
    'http_reqs{route:inventory_search}': ['count>0'],
    'http_req_duration{route:inventory_search}': ['p(95)<1000'],
    'http_reqs{route:supplier_inventory}': ['count>0'],
    'http_req_duration{route:supplier_inventory}': ['p(95)<1000'],
    'http_reqs{route:asset_detail}': ['count>0'],
    'http_req_duration{route:asset_detail}': ['p(95)<500'],
    'http_reqs{route:conference_detail}': ['count>0'],
    'http_req_duration{route:conference_detail}': ['p(95)<1000'],
    'http_reqs{route:conferences_all}': ['count>0'],
    'http_req_duration{route:conferences_all}': ['p(95)<2500'],
    'http_reqs{route:scan_index_compact}': ['count>0'],
    'http_req_duration{route:scan_index_compact}': ['p(95)<4000'],
    'http_reqs{route:inventory_all}': ['count>0'],
    'http_req_duration{route:inventory_all}': ['p(95)<4000'],
  },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
};

function params(token, route) {
  return { redirects: 0, timeout: '12s',
    headers: { 'X-TT-Perf-Nonce': nonce, ...(token ? { Authorization: 'Token ' + token } : {}),
      Accept: 'application/json' }, tags: { route, name: route } };
}

export function setup() {
  const response = http.get(base + '/__tt_perf_fixture__', params(null, 'fixture'));
  if (response.status !== 200 || response.json('nonce') !== nonce || response.json('instance') !== instance)
    fail('Private synthetic fixture identity mismatch');
}

function read(path, route, validate, token) {
  const response = http.get(base + path, params(token, route));
  check(response, { [route + ': valid authenticated response']: r => {
    if (r.status !== 200) return false;
    try { return validate(r.json()); } catch (_) { return false; }
  } });
}

export default function () {
  const token = tokens[(exec.vu.idInTest - 1) % tokens.length];
  const f = fixture;
  if (exec.scenario.iterationInTest === 0 || exec.vu.iterationInScenario === 0) {
    // Model one login/index refresh per VU per stage, staggered. Do not
    // turn the normally two-minute bulk refresh into an every-request loop.
    sleep(((exec.vu.idInTest - 1) % 10) * 0.35);
    read('/api/assets/?all=true&include_containers=true&scan_index=compact-v1', 'scan_index_compact',
      x => x.format === 'tt-scan-index-v1' && x.count === f.assets &&
           Array.isArray(x.shapes) && Array.isArray(x.rows) && x.rows.length === f.assets, token);
    read('/api/assets/?all=true&search=', 'inventory_all', x => Array.isArray(x) && x.length === f.assets, token);
    read('/api/conferences/', 'conferences_all', x => Array.isArray(x) && x.length === f.events, token);
  }
  const routes = [
    ['/api/asset-stats/', 'stats', x => x.total === f.assets],
    ['/api/assets/?page=1', 'inventory_page', x => x.count === f.own_assets && x.results.length === 50],
    ['/api/assets/?search=Projectors', 'inventory_search', x => Array.isArray(x.results) && x.results.length > 0],
    ['/api/assets/?subrental_company_id=' + f.supplier_id, 'supplier_inventory', x => Array.isArray(x.results) && x.results.length > 0],
    ['/api/assets/' + f.asset_id + '/', 'asset_detail', x => x.sku === f.asset_sku],
    ['/api/conferences/' + f.event_id + '/', 'conference_detail', x => x.id === f.event_id],
  ];
  read(...routes[(exec.vu.idInTest + exec.vu.iterationInScenario) % routes.length], token);
  sleep(0.45 + 0.15 * (exec.vu.idInTest % 3));
}
