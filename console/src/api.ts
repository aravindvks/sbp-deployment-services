// The control plane's API (docs/control-plane.md). The console holds no rules: it shows what the control plane
// decides and asks it to act.

export type Role = 'sbp-ds-viewer' | 'sbp-ds-releaser' | 'sbp-ds-approver';

export interface Me { name: string; roles: Role[] }
export interface Bank { id: string; repository: string; branch: string; argocd: boolean }
export interface ArgoStatus { sync: string; health: string; revision: string | null; error: string | null }
export interface EnvironmentState {
  name: string; cloud: string; planned: boolean; release: string | null; commit: string | null;
  approvers: string[]; changeWindows: string[]; argocd: ArgoStatus | null;
}
export interface HistoryEntry { release: string; commit: string | null; gitCommit: string; message: string; author: string; at: string }
export interface Approval { approver: string; comment: string | null; at: string }
export interface PullView {
  number: number; title: string; url: string; environment: string; release: string; commit: string | null;
  requester: string | null; requestedThroughSbpDs: boolean; approvals: Approval[]; mergeable: boolean;
  waitingForWindow: boolean; windowOpens: string | null; reasons: string[]; merged: boolean;
}
export interface Requested { id: string; kind: string; environment: string; release: string | null; commit: string | null; fromEnvironment: string | null }
export interface AuditEvent {
  id: number; at: string; actor: string; action: string; bank: string; environment: string | null;
  pull: number | null; release: string | null; detail: string | null;
}
export type ReleaseBody = { release: string; commit: string } | { fromEnvironment: string } | { rollbackTo: string };

/** A refusal from the control plane: its problem+json detail, which says what to do. */
export class Refused extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export interface Api {
  me(): Promise<Me>;
  banks(): Promise<Bank[]>;
  environments(bank: string): Promise<EnvironmentState[]>;
  history(bank: string, env: string): Promise<HistoryEntry[]>;
  release(bank: string, env: string, body: ReleaseBody): Promise<Requested>;
  pulls(bank: string): Promise<PullView[]>;
  approve(bank: string, pr: number, comment: string): Promise<PullView>;
  reject(bank: string, pr: number, reason: string): Promise<PullView>;
  merge(bank: string, pr: number): Promise<PullView>;
  audit(bank: string): Promise<AuditEvent[]>;
}

export function httpApi(token: () => Promise<string>, base = ''): Api {
  async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await fetch(base + path, {
      method,
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${await token()}`,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const p = await res.json();
        if (p && typeof p.detail === 'string') detail = p.detail;
      } catch { /* not problem+json */ }
      throw new Refused(res.status, res.status === 401 ? 'Your sign-in has expired. Reload the page.' : detail);
    }
    return (res.status === 204 ? undefined : await res.json()) as T;
  }
  const b = (bank: string) => `/api/banks/${encodeURIComponent(bank)}`;
  return {
    me: () => call('GET', '/api/me'),
    banks: () => call('GET', '/api/banks'),
    environments: (bank) => call('GET', `${b(bank)}/environments`),
    history: (bank, env) => call('GET', `${b(bank)}/environments/${encodeURIComponent(env)}/history`),
    release: (bank, env, body) => call('POST', `${b(bank)}/environments/${encodeURIComponent(env)}/releases`, body),
    pulls: (bank) => call('GET', `${b(bank)}/pulls`),
    approve: (bank, pr, comment) => call('POST', `${b(bank)}/pulls/${pr}/approve`, { comment }),
    reject: (bank, pr, reason) => call('POST', `${b(bank)}/pulls/${pr}/reject`, { reason }),
    merge: (bank, pr) => call('POST', `${b(bank)}/pulls/${pr}/merge`, {}),
    audit: (bank) => call('GET', `${b(bank)}/audit?limit=200`),
  };
}

export const RELEASE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
export const COMMIT = /^[0-9a-f]{7,40}$/;
export const short = (sha: string | null | undefined) => (sha ? sha.slice(0, 12) : '—');
export const when = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : '—';
