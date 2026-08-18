/**
 * Karma AI — Node.js Companion Server
 * Handles: static file serving, chat management API, file uploads
 * Proxies AI requests to Python backend (port 5000)
 * Run: node server.js (port 3000) + python app.py (port 5000)
 */
const http = require('http');
const fs = require('fs');
const path = require('path');

const PORT = process.env.PORT || 3000;
const PYTHON_BACKEND = process.env.PYTHON_BACKEND || 'http://localhost:5000';

const MIME_TYPES = {
  '.html': 'text/html',
  '.js': 'application/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.css': 'text/css',
};

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  const pathname = url.pathname;

  // CORS headers
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

  if (req.method === 'OPTIONS') {
    res.writeHead(200);
    res.end();
    return;
  }

  // Health check
  if (pathname === '/api/health') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ status: 'ok', service: 'karma-node' }));
    return;
  }

  // Proxy /api/* to Python backend
  if (pathname.startsWith('/api/')) {
    try {
      const body = await readBody(req);
      const headers = { 'Content-Type': 'application/json' };

      const proxyResp = await fetch(`${PYTHON_BACKEND}${pathname}`, {
        method: req.method,
        headers,
        body: req.method === 'POST' ? body : undefined,
      });

      const data = await proxyResp.text();
      res.writeHead(proxyResp.status, { 'Content-Type': 'application/json' });
      res.end(data);
    } catch (err) {
      // If Python backend is down, return graceful error
      res.writeHead(502, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'AI backend unavailable. Make sure Python app.py is running.' }));
    }
    return;
  }

  // Serve static files
  let filePath = pathname === '/' ? '/index.html' : pathname;
  const fullPath = path.join(__dirname, 'static', filePath);

  fs.readFile(fullPath, (err, data) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain' });
      res.end('Not found');
      return;
    }
    const ext = path.extname(fullPath);
    res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'text/plain' });
    res.end(data);
  });
});

function readBody(req) {
  return new Promise((resolve) => {
    let body = '';
    req.on('data', chunk => body += chunk);
    req.on('end', () => resolve(body));
  });
}

server.listen(PORT, () => {
  console.log(`Karma AI Node.js server running on http://localhost:${PORT}`);
  console.log(`Python backend proxy: ${PYTHON_BACKEND}`);
});
