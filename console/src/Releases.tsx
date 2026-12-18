import { useState } from 'react';
import { short, when, type Api, type PullView } from './api';
import type { Notice } from './App';
import { Dialog } from './Dialog';

type Act = { kind: 'approve' | 'reject'; pull: PullView };

export function Releases({ api, bank, pulls, canApprove, me, say, refresh }: {
  api: Api; bank: string; pulls: PullView[]; canApprove: boolean; me: string; say: (n: Notice) => void; refresh: () => void;
}) {
  const [act, setAct] = useState<Act | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  const merge = async (p: PullView) => {
    setBusy(p.number);
    try {
      const r = await api.merge(bank, p.number);
      say(r.merged ? { kind: 'ok', text: `#${p.number} merged: ${p.kind === 'infra' ? `the Terraform runner applies it to ${p.cluster}` : `Argo CD deploys it to ${p.environment}`}.` }
        : { kind: 'bad', text: `#${p.number} not merged: ${r.reasons.join('; ')}` });
    } catch (e) {
      say({ kind: 'bad', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="stack">
      <div className="row between">
        <h1>Waiting for approval</h1>
        <button className="btn" onClick={refresh}>Refresh</button>
      </div>
      {pulls.length === 0 && <div className="panel"><p className="muted">Nothing is waiting for approval.</p></div>}
      {pulls.map((p) => (
        <article key={p.number} className="panel stack" aria-label={`Pull request ${p.number}`}>
          <div className="row between">
            <h2>{p.title}</h2>
            <State p={p} />
          </div>
          {p.kind === 'infra' && p.protectedDestroys > 0 && (
            <p className="notice bad" role="note">This plan deletes or replaces data or platform resources: two approvers are needed. Read the plan on GitHub first.</p>
          )}
          <dl className="facts">
            {p.kind === 'infra' ? (
              <><dt>Cluster</dt><dd>{p.cluster} <span className="badge">infrastructure</span></dd>
                <dt>Deletes or replaces</dt><dd className="num">{p.destroys}</dd></>
            ) : (
              <><dt>Environment</dt><dd>{p.environment}</dd>
                <dt>Hub commit</dt><dd className="mono">{short(p.commit)}</dd></>
            )}
            <dt>Requested by</dt>
            <dd>{p.requester ?? 'unknown'}{!p.requestedThroughSbpDs && <span className="badge bad">not through SBP-DS</span>}</dd>
            <dt>Approved by</dt>
            <dd>{p.approvals.length === 0 ? <span className="muted">nobody yet</span>
              : p.approvals.map((a) => `${a.approver} (${when(a.at)})`).join(', ')}</dd>
            <dt>Pull request</dt><dd><a href={p.url} target="_blank" rel="noreferrer">#{p.number} on GitHub</a></dd>
          </dl>
          {p.reasons.length > 0 && (
            <ul className="reasons small">{p.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          )}
          {canApprove && !p.merged && (
            <div className="row">
              <button className="btn primary" onClick={() => setAct({ kind: 'approve', pull: p })}
                disabled={!p.requestedThroughSbpDs || p.approvals.some((a) => a.approver.toLowerCase() === me.toLowerCase())}>
                Approve
              </button>
              {p.mergeable && <button className="btn" disabled={busy === p.number} onClick={() => merge(p)}>Merge now</button>}
              <button className="btn danger" onClick={() => setAct({ kind: 'reject', pull: p })}>Reject</button>
            </div>
          )}
        </article>
      ))}
      {act && <Decide api={api} bank={bank} act={act} onClose={() => setAct(null)}
        onDone={(n) => { setAct(null); say(n); }} />}
    </section>
  );
}

function State({ p }: { p: PullView }) {
  if (p.merged) return <span className="badge ok">Merged</span>;
  if (p.mergeable) return <span className="badge ok">Ready to merge</span>;
  if (p.waitingForWindow) return <span className="badge warn">Approved · window opens {when(p.windowOpens)}</span>;
  return <span className="badge">Waiting for approval</span>;
}

function Decide({ api, bank, act, onClose, onDone }: {
  api: Api; bank: string; act: Act; onClose: () => void; onDone: (n: Notice) => void;
}) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const p = act.pull;

  const submit = async () => {
    if (act.kind === 'reject' && !text.trim()) return setError('Say why, so the requester knows what to fix.');
    setBusy(true);
    setError(null);
    try {
      if (act.kind === 'approve') {
        const r = await api.approve(bank, p.number, text.trim());
        onDone(r.merged
          ? { kind: 'ok', text: p.kind === 'infra'
            ? `Approved and merged #${p.number}: the Terraform runner applies exactly this plan to ${p.cluster}.`
            : `Approved and merged #${p.number}: Argo CD deploys ${p.release} to ${p.environment}.` }
          : { kind: 'ok', text: `Approved #${p.number}. ${r.waitingForWindow ? `It merges when the change window opens (${when(r.windowOpens)}).` : r.reasons.join('; ')}` });
      } else {
        await api.reject(bank, p.number, text.trim());
        onDone({ kind: 'ok', text: `Rejected #${p.number}; the pull request is closed.` });
      }
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Dialog title={act.kind === 'approve' ? `Approve #${p.number}` : `Reject #${p.number}`} onClose={onClose}
      onSubmit={submit} submit={act.kind === 'approve' ? 'Approve' : 'Reject'} busy={busy} error={error}>
      <p>{p.title}{p.kind === 'release' && <> (hub <span className="mono">{short(p.commit)}</span>)</>}, requested by {p.requester}.</p>
      <label className="field">{act.kind === 'approve' ? 'Comment (optional)' : 'Reason'}
        <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {act.kind === 'approve' && <p className="small muted">If the gates allow, approving merges the pull request: {p.kind === 'infra' ? 'the Terraform runner applies the plan' : 'Argo CD deploys it'}.</p>}
    </Dialog>
  );
}
