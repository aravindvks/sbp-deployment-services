import { useEffect, useState } from 'react';
import { when, type Api, type AuditEvent } from './api';

const LABEL: Record<string, string> = {
  REQUESTED: 'Requested', APPROVED: 'Approved', APPROVAL_REFUSED: 'Approval refused', REJECTED: 'Rejected',
  MERGED: 'Merged', MERGE_FAILED: 'Merge failed',
};

export function Audit({ api, bank, tick }: { api: Api; bank: string; tick: number }) {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.audit(bank).then(setEvents).catch((e: Error) => setError(e.message));
  }, [api, bank, tick]);

  if (error) return <div className="panel"><p className="bad-text" role="alert">{error}</p></div>;
  if (!events) return <p className="muted">Loading the audit trail…</p>;
  return (
    <section className="stack">
      <div className="row between">
        <h1>Audit trail</h1>
        <span className="small muted">Every request, approval, refusal and merge. Nothing here is ever changed.</span>
      </div>
      <div className="panel flush">
        <table className="table">
          <thead>
            <tr><th>When</th><th>Who</th><th>What</th><th>Where</th><th>Release</th><th>Pull request</th><th>Detail</th></tr>
          </thead>
          <tbody>
            {events.length === 0 && <tr><td colSpan={7} className="muted">Nothing yet.</td></tr>}
            {events.map((e) => (
              <tr key={e.id}>
                <td className="nowrap">{when(e.at)}</td>
                <td>{e.actor}</td>
                <td><span className={e.action === 'MERGED' ? 'badge ok' : e.action.includes('REFUSED') || e.action.includes('FAILED') || e.action === 'REJECTED' ? 'badge bad' : 'badge'}>{LABEL[e.action] ?? e.action}</span></td>
                <td>{e.environment ?? (e.cluster ? `cluster ${e.cluster}` : '—')}</td>
                <td className="num">{e.release ?? '—'}</td>
                <td>{e.pull ? `#${e.pull}` : '—'}</td>
                <td className="detail">{e.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
