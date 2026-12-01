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
const query = __ENV.SEARCH_QUERY || 'customers invoices';
const skipDiscovery = __ENV.SKIP_DISCOVERY === '1';

function findTool(tools, pattern) {
  const tool = tools.find((t) => pattern.test(t.name));
  return tool;
}

function schemaArg(tool) {
  if (__ENV.GET_SCHEMA_ARG) {
    return { name: __ENV.GET_SCHEMA_ARG, array: true };
  }
  const props = (tool.inputSchema && tool.inputSchema.properties) || {};
  for (const [name, def] of Object.entries(props)) {
    if (def.type === 'array') {
      return { name, array: true };
    }
  }
  const first = Object.keys(props)[0];
  return { name: first, array: false };
}

function operations(text) {
  const customers = text.match(/^- (\S+_get_customers):/m);
  const invoices = text.match(/^- (\S+_get_invoices):/m);
  return customers && invoices ? { customers: customers[1], invoices: invoices[1] } : null;
}

function snippet(ops) {
  return [
    `r = await call_tool("${ops.customers}", {})`,
    'rows = r["data"] if "data" in r else r["results"]',
    'uid = None',
    'for c in rows:',
    `    if c["name"] == "${target}":`,
    '        uid = c["id"]',
    '        break',
    'if uid is None:',
    '    return "target not found"',
    `return await call_tool("${ops.invoices}", {"customer": uid})`,
  ].join('\n');
}

export function setup() {
  if (!url) {
    throw new Error('set MCP_URL, for example http://<dataplane>/mcp/<server name>');
  }
  const headers = initialize(url);
  const res = rpc(url, headers, 'tools/list', {}, 'setup_tools_list');
  const tools = parseEvent(res).result.tools;

  const search = findTool(tools, /(^|_)search$/);
  const schema = findTool(tools, /schema/);
  const execute = findTool(tools, /(^|_)execute$/);
  if (!search || !schema || !execute) {
    throw new Error(`missing meta-tools, found: ${tools.map((t) => t.name).join(', ')}`);
  }
  const queryArg = Object.keys((search.inputSchema && search.inputSchema.properties) || {})[0] || 'query';
  const codeArg = Object.keys((execute.inputSchema && execute.inputSchema.properties) || {})[0] || 'code';

  const found = operations(toolText(callTool(url, headers, search.name, { [queryArg]: query }, 'setup_search')));
  if (!found) {
    throw new Error('search did not return the customers and invoices operations');
  }
  console.log(
    `tools=${tools.length} tools_list_bytes=${res.body.length} search=${search.name} schema=${schema.name} execute=${execute.name}`,
  );
  return {
    search: search.name, queryArg,
    schema: schema.name, schemaArg: schemaArg(schema),
    execute: execute.name, codeArg,
    ops: found,
  };
}

let session;

export default function (data) {
  if (!session) {
    session = initialize(url);
  }
  const start = Date.now();
  let ops = data.ops;

  if (!skipDiscovery) {
    const found = callTool(url, session, data.search, { [data.queryArg]: query }, 'search');
    ops = operations(toolText(found));
    if (!check(found, { 'search 200': (r) => r.status === 200 }) || !ops) {
      taskFailures.add(1);
      return;
    }
    const names = [ops.customers, ops.invoices];
    const arg = data.schemaArg.array ? names : names.join(',');
    const schema = callTool(url, session, data.schema, { [data.schemaArg.name]: arg }, 'get_schema');
    if (!check(schema, { 'get_schema 200': (r) => r.status === 200 })) {
      taskFailures.add(1);
      return;
    }
  }

  const run = callTool(url, session, data.execute, { [data.codeArg]: snippet(ops) }, 'execute');
  let body = '';
  try {
    body = toolText(run);
  } catch (e) {
    body = '';
  }
  const ok = check(run, {
    'execute 200': (r) => r.status === 200,
    'execute has target invoices': () => body.includes('in_AliceInvoice001'),
  });
  if (!ok) {
    taskFailures.add(1);
    return;
  }
  taskDuration.add(Date.now() - start);
}
