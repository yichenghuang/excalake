import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import crypto from 'crypto'

const workspaceToken = process.env.WORKSPACE_TOKEN || crypto.randomUUID();
console.log(`\n======================================================`);
console.log(`✦ DUCKFLAKE ACTIVE WORKSPACE ACCESS TOKEN: ✦`);
console.log(`  ${workspaceToken}`);
console.log(`\n✦ QUICK CONNECT LINK (CLICK TO AUTO-UNLOCK WORKSPACE): ✦`);
console.log(`  http://localhost:3000/?token=${workspaceToken}`);
console.log(`======================================================\n`);

// In-memory catalog caching registry with a 2-hour Time-To-Live
const catalogCache = new Map<string, { data: any; timestamp: number }>();
const CACHE_TTL_MS = 2 * 60 * 60 * 1000; // 2-hour Time-To-Live (7,200,000 ms)

export default defineConfig({
  plugins: [
    react(),
    {
      name: 'workspace-auth-middleware',
      configureServer(server) {
        server.middlewares.use((req, res, next) => {
          const url = req.url || '';
          
          // 1. Intercept Web Workspace Login Endpoint
          if (url === '/api/v1/auth/login' && req.method === 'POST') {
            let body = '';
            req.on('data', chunk => { body += chunk; });
            req.on('end', () => {
              try {
                const { token } = JSON.parse(body);
                if (token === workspaceToken) {
                  res.writeHead(200, { 'Content-Type': 'application/json' });
                  res.end(JSON.stringify({ success: true, token: workspaceToken }));
                } else {
                  res.writeHead(401, { 'Content-Type': 'application/json' });
                  res.end(JSON.stringify({ success: false, error: 'Invalid workspace token' }));
                }
              } catch (e) {
                res.writeHead(400, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: 'Bad Request' }));
              }
            });
            return;
          }

          // 1.5. Intercept Catalog Cache-Clearing/Refresh Endpoint
          if (url === '/api/v1/catalog/refresh' && req.method === 'POST') {
            catalogCache.clear();
            console.log('[VITE CACHE] Catalog in-memory cache cleared successfully on manual refresh.');
            res.writeHead(200, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: true, message: 'Catalog cache cleared.' }));
            return;
          }

          // 2. Intercept Data Discovery Catalog Endpoints with a 2-hour TTL Cache
          if (url.startsWith('/api/v1/catalog') && req.method === 'GET' && !url.includes('nocache=true')) {
            const now = Date.now();
            const cachedEntry = catalogCache.get(url);

            if (cachedEntry && (now - cachedEntry.timestamp < CACHE_TTL_MS)) {
              console.log(`[VITE CACHE HIT] Serving catalog path: ${url}`);
              res.writeHead(200, {
                'Content-Type': 'application/json',
                'X-Cache-Status': 'HIT'
              });
              res.end(JSON.stringify(cachedEntry.data));
              return;
            }

            console.log(`[VITE CACHE MISS] Forwarding catalog path: ${url} to PyIceberg backend...`);
            const backendUrl = `http://localhost:8000${url}`;
            
            fetch(backendUrl, {
              headers: {
                'X-Session-Token': req.headers['x-session-token'] as string || ''
              }
            })
            .then(async response => {
              if (response.ok) {
                const data = await response.json();
                catalogCache.set(url, { data, timestamp: now });
                res.writeHead(200, {
                  'Content-Type': 'application/json',
                  'X-Cache-Status': 'MISS'
                });
                res.end(JSON.stringify(data));
              } else {
                res.writeHead(response.status, { 'Content-Type': 'application/json' });
                const errText = await response.text();
                res.end(errText);
              }
            })
            .catch(err => {
              res.writeHead(500, { 'Content-Type': 'application/json' });
              res.end(JSON.stringify({ success: false, error: String(err) }));
            });
            return;
          }

          next();
        });
      }
    }
  ],
  server: {
    port: 3000,
    proxy: {
      '/v1': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      '/app/v1': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      // Proxy all other /api/v1 non-catalog calls directly to the Python backend
      '/api/v1': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      }
    }
  },
  build: {
    outDir: '../compute/src/dist',
    emptyOutDir: true,
  }
})
