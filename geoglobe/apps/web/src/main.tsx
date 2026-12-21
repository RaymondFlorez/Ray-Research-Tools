import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { initAuth } from './data/auth';
import './index.css';

const rootEl = document.getElementById('root');
if (!rootEl) {
  throw new Error('Root element #root not found');
}

// Finishes an OIDC redirect (if this load is one) and reads the API's sign-in settings.
// The app renders immediately; the header shows sign-in state once this settles.
void initAuth();

createRoot(rootEl).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
