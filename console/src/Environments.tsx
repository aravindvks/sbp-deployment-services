import { useEffect, useState } from 'react';
import { COMMIT, RELEASE, short, when, type Api, type EnvironmentState, type HistoryEntry, type ReleaseBody } from './api';
import type { Notice } from './App';
import { Dialog } from './Dialog';

type Action = { kind: 'release' | 'promote' | 'rollback'; env: EnvironmentState };

export function Environments({ api, bank, tick, canRelease, say }: {
  api: Api; bank: string; tick: number; canRelease: boolean; say: (n: Notice) => void;
}) {
  const [envs, setEnvs] = useState<EnvironmentState[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [action, setAction] = useState<Action | null>(null);

  useEffect(() => {
    setError(null);
    api.environments(bank).then(setEnvs).catch((e: Error) => setError(e.message));
  }, [api, bank, tick]);

  if (error) return <div className="panel"><p className="bad-text" role="alert">{error}</p></div>;
  if (!envs) return <p className="muted">Loading environments…</p>;

  const live = envs.filter((e) => !e.planned);
  return (
    <section className="stack">
      <div className="row between">
        <h1>Environments</h1>
        <span className="small muted">What Git says each environment runs; Argo CD deploys it from Git.</span>
      </div>
      <div className="grid2">
        {envs.map((e) => (
          <article key={e.name} className={e.planned ? 'panel stack env planned' : 'panel stack env'} aria-label={e.name}>
            <div className="row between">
              <h2>{e.name}</h2>
              <span className="tag">{e.cloud}</span>
            </div>
            {e.planned ? (
              <p className="muted">Planned. Nothing is released here until SBP-IH's live partner connectors exist.</p>
            ) : (
              <>
                <dl className="facts">
                  <dt>Release</dt><dd className="num">{e.release ?? '—'}</dd>
                  <dt>Hub commit</dt><dd className="mono">{short(e.commit)}</dd>
                  <dt>Argo CD</dt>
                  <dd>{e.argocd ? <ArgoBadge s={e.argocd} /> : <span className="muted">not connected</span>}</dd>
                </dl>
                <Gates e={e} />
                {canRelease && (
                  <div className="row">
                    <button className="btn primary" onClick={() => setAction({ kind: 'release', env: e })}>Release</button>
                    {live.length > 1 && <button className="btn" onClick={() => setAction({ kind: 'promote', env: e })}>Promote here</button>}
                    <button className="btn" onClick={() => setAction({ kind: 'rollback', env: e })}>Roll back</button>
                  </div>
                )}
              </>
            )}
          </article>
        ))}
      </div>
      {action && (
        <ReleaseDialog api={api} bank={bank} action={action} others={live.filter((x) => x.name !== action.env.name)}
          onClose={() => setAction(null)}
          onDone={(text) => { setAction(null); say({ kind: 'ok', text }); }} />
      )}
    </section>
  );
}

function ArgoBadge({ s }: { s: NonNullable<EnvironmentState['argocd']> }) {
  const good = s.sync === 'Synced' && s.health === 'Healthy';
  const cls = s.error ? 'badge warn' : good ? 'badge ok' : s.health === 'Degraded' ? 'badge bad' : 'badge warn';
  return <span className={cls} title={s.error ?? s.revision ?? ''}>{s.error ? 'unreachable' : `${s.sync} · ${s.health}`}</span>;
}

function Gates({ e }: { e: EnvironmentState }) {
  const rule = e.name === 'dev' ? 'One approval (the requester may approve).'
    : e.name === 'demo' ? 'One approval by someone other than the requester.'
      : 'One approval by a named approver who is not the requester.';
  return (
    <div className="gates small">
      <p><strong>To deploy:</strong> {rule}</p>
      {e.approvers.length > 0 && <p>Approvers: {e.approvers.join(', ')}</p>}
      {e.changeWindows.length > 0 && <p>Change windows: {e.changeWindows.join('; ')}</p>}
    </div>
  );
}

function ReleaseDialog({ api, bank, action, others, onClose, onDone }: {
  api: Api; bank: string; action: Action; others: EnvironmentState[]; onClose: () => void; onDone: (text: string) => void;
}) {
  const env = action.env.name;
  const [release, setRelease] = useState('');
  const [commit, setCommit] = useState('');
  const [from, setFrom] = useState(others[0]?.name ?? '');
  const [history, setHistory] = useState<HistoryEntry[] | null>(null);
  const [to, setTo] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (action.kind !== 'rollback') return;
    api.history(bank, env)
      .then((h) => {
        const earlier = h.filter((x) => x.release !== action.env.release);
        setHistory(earlier);
        setTo(earlier[0]?.release ?? '');
      })
      .catch((e: Error) => setError(e.message));
  }, [api, bank, env, action]);

  const submit = async () => {
    let body: ReleaseBody;
    if (action.kind === 'release') {
      if (!RELEASE.test(release)) return setError('Release must be a version like 2026.12.2 (no leading zeros).');
      if (!COMMIT.test(commit)) return setError('Commit must be the hub’s git SHA (7 to 40 lower-case hex characters).');
      body = { release, commit };
    } else if (action.kind === 'promote') {
      if (!from) return setError('Choose the environment to promote from.');
      body = { fromEnvironment: from };
    } else {
      if (!to) return setError('There is no earlier release to roll back to.');
      body = { rollbackTo: to };
    }
    setBusy(true);
    setError(null);
    try {
      const r = await api.release(bank, env, body);
      onDone(`Requested ${r.kind} to ${env}. The release workflow builds what is missing and opens a pull request for approval (request ${r.id.slice(0, 8)}).`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const title = action.kind === 'release' ? `Release to ${env}` : action.kind === 'promote' ? `Promote to ${env}` : `Roll back ${env}`;
  return (
    <Dialog title={title} onClose={onClose} onSubmit={submit} submit="Request" busy={busy} error={error}>
      {action.kind === 'release' && (
        <>
          <label className="field">Release (hub chart version)
            <input value={release} onChange={(e) => setRelease(e.target.value.trim())} placeholder="2026.12.2" inputMode="decimal" />
          </label>
          <label className="field">Hub commit
            <input className="mono" value={commit} onChange={(e) => setCommit(e.target.value.trim().toLowerCase())} placeholder="1a2b3c4d5e6f" />
          </label>
        </>
      )}
      {action.kind === 'promote' && (
        <label className="field">Promote the release that runs in
          <select value={from} onChange={(e) => setFrom(e.target.value)}>
            {others.map((o) => <option key={o.name} value={o.name}>{o.name} — {o.release ?? 'nothing yet'}</option>)}
          </select>
        </label>
      )}
      {action.kind === 'rollback' && (
        history === null ? <p className="muted">Loading history…</p>
          : history.length === 0 ? <p className="muted">{env} has no earlier release.</p>
            : (
              <label className="field">Roll back to
                <select value={to} onChange={(e) => setTo(e.target.value)}>
                  {history.map((h) => <option key={h.gitCommit} value={h.release}>{h.release} — {short(h.commit)}, {when(h.at)}</option>)}
                </select>
              </label>
            )
      )}
      <p className="small muted">Nothing changes in {env} until the release pull request is approved and merged.</p>
    </Dialog>
  );
}
