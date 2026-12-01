import http from 'k6/http';
import { check } from 'k6';
import { Trend } from 'k6/metrics';

export const options = {
  vus: __ENV.K6_VUS || 400,
  duration: __ENV.K6_DURATION || '180s',
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)', 'count'],
};

const taskDuration = new Trend('task_duration', true);
const target = __ENV.TARGET_NAME || 'Alice Johnson';

export default function () {
  const base = __ENV.MOCK_URL;
  const start = Date.now();

  const list = http.get(`${base}/v1/customers`, { tags: { op: 'customers' } });
  let id;
  try {
    const row = list.json('data').find((c) => c.name === target);
    id = row && row.id;
  } catch (e) {
    id = undefined;
  }
  check(list, { 'customers 200': (r) => r.status === 200, 'target found': () => !!id });
  if (!id) {
    return;
  }

  const invoices = http.get(`${base}/v1/invoices?customer=${id}`, { tags: { op: 'invoices' } });
  check(invoices, { 'invoices 200': (r) => r.status === 200 });
  taskDuration.add(Date.now() - start);
}
