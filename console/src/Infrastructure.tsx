import { useEffect, useState } from 'react';
import type { Api, ClusterState } from './api';
import type { Notice } from './App';

/** Clusters and their hub Terraform. A plan opens a pull request; approving and merging it applies exactly that plan. */
export function Infrastructure({ api, bank, tick, canPlan, say }: {
  api: Api; bank: string; tick: number; canPlan: boolean; say: (n: Notice) => void;
}) {
  const [clusters, setClusters] = useState<ClusterState[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api.clusters(bank).then(setClusters).catch((e: Error) => setError(e.message));
  }, [api, bank, tick]);

  const plan = async (c: ClusterState) => {
    setBusy(c.name);
    try {
      const r = await api.planInfra(bank, c.name);
      say({ kind: 'ok', text: `Requested a plan for ${c.name}. The Terraform runner opens a pull request with it; approve it under Approvals (request ${r.id.slice(0, 8)}).` });
    } catch (e) {
      say({ kind: 'bad', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  if (error) return <div className="panel"><p className="bad-text" role="alert">{error}</p></div>;
  if (!clusters) return <p className="muted">Loading clusters…</p>;
  return (
    <section className="stack">
      <div className="row between">
        <h1>Infrastructure</h1>
        <span className="small muted">The hub’s Terraform, per cluster. Applied only as an approved plan.</span>
      </div>
      <div className="grid2">
        {clusters.map((c) => {
          const counts = c.approvedPlan?.counts;
          return (
            <article key={c.name} className="panel stack" aria-label={`Cluster ${c.name}`}>
              <div className="row between">
                <h2>{c.name}</h2>
                <span className="tag">{c.cloud}</span>
              </div>
              <dl className="facts">
                <dt>Environments</dt><dd>{c.environments.join(', ')}</dd>
                <dt>Terraform</dt><dd>{c.infrastructure ? <span className="mono">infra/{c.name}/</span> : <span className="muted">not described yet</span>}</dd>
                <dt>Last approved plan</dt>
                <dd>{counts ? `${counts.add} add, ${counts.change} change, ${counts.replace} replace, ${counts.destroy} destroy` : <span className="muted">none</span>}</dd>
              </dl>
              {canPlan && c.infrastructure && (
                <div className="row">
                  <button className="btn primary" disabled={busy === c.name} onClick={() => plan(c)}>{busy === c.name ? 'Requesting…' : 'Plan'}</button>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
