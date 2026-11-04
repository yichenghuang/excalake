import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.tsx'
import { DatabaseSessionProvider } from './context/DatabaseSessionContext.tsx'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import './i18n'

const queryClient = new QueryClient()

// Global variables for the Fetch interceptor
declare global {
  interface Window {
    __sessionToken: string | null;
    __onSessionExpired: (() => void) | null;
  }
}

window.__sessionToken = null;
window.__onSessionExpired = null;

const originalFetch = window.fetch;
window.fetch = async (input, init) => {
  const token = window.__sessionToken;
  const workspaceToken = localStorage.getItem('workspace_auth_token');
  
  // Clone or initialize init and headers safely
  const newInit: RequestInit = init ? { ...init } : {};
  const headers = new Headers(newInit.headers);
  
  if (token) {
    headers.set('X-Session-Token', token);
  }
  
  if (workspaceToken) {
    headers.set('Authorization', `Bearer ${workspaceToken}`);
  }
  
  newInit.headers = headers;

  const response = await originalFetch(input, newInit);

  if (response.status === 401 || response.status === 419) {
    if (window.__onSessionExpired) {
      window.__onSessionExpired();
    }
  }

  return response;
};

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <DatabaseSessionProvider>
        <App />
      </DatabaseSessionProvider>
    </QueryClientProvider>
  </React.StrictMode>,
)
