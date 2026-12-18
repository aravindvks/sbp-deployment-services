import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { UserManager, WebStorageStateStore } from 'oidc-client-ts';
import { App } from './App';
import { httpApi } from './api';
// Fonts are bundled (no third-party font requests), as in the hub's web app.
import '@fontsource-variable/instrument-sans';
import '@fontsource/ibm-plex-mono/400.css';
import './styles.css';

// Sign-in: the bank's identity provider (Keycloak or Entra ID), authorization code with PKCE, as a public client
// (sbp-ds-console). The control plane says which provider and client (GET /console/config).
interface ConsoleConfig { issuer: string; clientId: string; scope: string }

async function start() {
  const root = createRoot(document.getElementById('root')!);
  const cfg = (await fetch('/console/config').then((r) => r.json())) as ConsoleConfig;
  const users = new UserManager({
    authority: cfg.issuer,
    client_id: cfg.clientId,
    redirect_uri: `${window.location.origin}/`,
    post_logout_redirect_uri: `${window.location.origin}/`,
    response_type: 'code',
    scope: cfg.scope,
    automaticSilentRenew: true,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  if (new URLSearchParams(window.location.search).has('code')) {
    await users.signinRedirectCallback();
    window.history.replaceState({}, '', '/');
  }
  const user = await users.getUser();
  if (!user || user.expired) {
    await users.signinRedirect();
    return;
  }
  const token = async () => {
    let u = await users.getUser();
    if (!u || u.expired) {
      try {
        u = await users.signinSilent();
      } catch {
        await users.signinRedirect();
      }
    }
    return u?.access_token ?? '';
  };
  root.render(
    <StrictMode>
      <App api={httpApi(token)} onSignOut={() => users.signoutRedirect()} />
    </StrictMode>,
  );
}

start().catch((e: Error) => {
  document.getElementById('root')!.textContent = `SBP Deployment Services could not start: ${e.message}`;
});
