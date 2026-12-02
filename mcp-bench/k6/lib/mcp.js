import http from 'k6/http';
import { check } from 'k6';

const baseHeaders = {
  'Content-Type': 'application/json',
  Accept: 'application/json, text/event-stream',
};

export function parseEvent(res) {
  const line = res.body.split('\n').find((l) => l.startsWith('data: '));
  return line ? JSON.parse(line.slice(6)) : JSON.parse(res.body);
}

export function initialize(url) {
  const init = http.post(
    url,
    JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'initialize',
      params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'k6', version: '1' } },
    }),
    { headers: baseHeaders, tags: { op: 'initialize' } },
  );
  const sessionId = init.headers['Mcp-Session-Id'];
  check(init, { 'initialize 200': (r) => r.status === 200 });
  const headers = sessionId ? { ...baseHeaders, 'Mcp-Session-Id': sessionId } : baseHeaders;
  http.post(url, JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }), {
    headers,
    tags: { op: 'initialized' },
  });
  return headers;
}

export function rpc(url, headers, method, params, op) {
  return http.post(url, JSON.stringify({ jsonrpc: '2.0', id: 2, method, params }), {
    headers,
    tags: { op },
  });
}

export function callTool(url, headers, name, args, op) {
  return rpc(url, headers, 'tools/call', { name, arguments: args }, op);
}

export function toolText(res) {
  const result = parseEvent(res).result;
  if (result.structuredContent) {
    return JSON.stringify(result.structuredContent);
  }
  return (result.content || []).map((part) => part.text || '').join('');
}
