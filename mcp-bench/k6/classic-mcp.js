import { check } from 'k6';
import { Trend, Counter } from 'k6/metrics';
import { initialize, rpc, callTool, parseEvent, toolText } from './lib/mcp.js';

export const options = {
  vus: __ENV.K6_VUS || 400,
  duration: __ENV.K6_DURATION || '180s',
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)', 'count'],
};

const taskDuration = new Trend('task_duration', true);
const taskFailures = new Counter('task_failures');
const url = __ENV.MCP_URL;
const target = __ENV.TARGET_NAME || 'Alice Johnson';

export function setup() {
  if (!url) {
    throw new Error('set MCP_URL, for example http://<dataplane>/mcp-classic');
  }
  const headers = initialize(url);
  const res = rpc(url, headers, 'tools/list', {}, 'setup_tools_list');
  const tools = parseEvent(res).result.tools;
  const invoices = tools.find((t) => t.name === 'GetInvoices');
  if (!invoices) {
    throw new Error('GetInvoices is not in the tool catalog');
  }
  const argName = Object.keys(invoices.inputSchema.properties || {}).find((k) => /(^|_)customer$/.test(k));
  if (!argName) {
    throw new Error('GetInvoices has no customer argument');
  }
  console.log(`tools=${tools.length} tools_list_bytes=${res.body.length} invoices_customer_arg=${argName}`);
  return { argName };
}

let session;

export default function (data) {
  if (!session) {
    session = initialize(url);
  }
  const start = Date.now();

  const list = callTool(url, session, 'GetCustomers', {}, 'GetCustomers');
  let id;
  try {
    const rows = JSON.parse(toolText(list)).data;
    const row = rows.find((c) => c.name === target);
    id = row && row.id;
  } catch (e) {
    id = undefined;
  }
  check(list, { 'GetCustomers 200': (r) => r.status === 200, 'target found': () => !!id });
  if (!id) {
    taskFailures.add(1);
    return;
  }

  const invoices = callTool(url, session, 'GetInvoices', { [data.argName]: id }, 'GetInvoices');
  const ok = check(invoices, { 'GetInvoices 200': (r) => r.status === 200 });
  if (!ok) {
    taskFailures.add(1);
    return;
  }
  taskDuration.add(Date.now() - start);
}
