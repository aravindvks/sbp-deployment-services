import { useCallback, useEffect, useState } from 'react';
import type { Api, Bank, Me, PullView } from './api';
import { Environments } from './Environments';
import { Releases } from './Releases';
import { Audit } from './Audit';
import { Infrastructure } from './Infrastructure';

type Tab = 'environments' | 'releases' | 'infrastructure' | 'audit';

export interface Notice { kind: 'ok' | 'bad'; text: string }

export function App({ api, onSignOut }: { api: Api; onSignOut?: () => void }) {
  const [me, setMe] = useState<Me | null>(null);
  const [banks, setBanks] = useState<Bank[] | null>(null);
  const [bank, setBank] = useState<string>('');
  const [tab, setTab] = useState<Tab>('environments');
  const [pulls, setPulls] = useState<PullView[]>([]);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    Promise.all([api.me(), api.banks()])
      .then(([m, b]) => {
        setMe(m);
        setBanks(b);
        const saved = sessionStorage.getItem('sbp-ds.bank');
        setBank(b.find((x) => x.id === saved)?.id ?? b[0]?.id ?? '');
      })
      .catch((e: Error) => setError(e.message));
  }, [api]);

  useEffect(() => {
    if (!bank) return;
    sessionStorage.setItem('sbp-ds.bank', bank);
    api.pulls(bank).then(setPulls).catch(() => setPulls([]));
  }, [api, bank, tick]);

  const refresh = useCallback(() => setTick((t) => t + 1), []);
  const say = useCallback((n: Notice) => {
    setNotice(n);
    refresh();
  }, [refresh]);

  const can = (role: string) => !!me?.roles.includes(role as Me['roles'][number]);

  if (error) {
    return (
      <div className="shell narrow">
        <div className="panel stack">
          <h1>SBP Deployment Services</h1>
          <p className="bad-text" role="alert">{error}</p>
        </div>
      </div>
    );
  }
  if (!me || !banks) {
    return <div className="shell narrow"><p className="muted">Loading…</p></div>;
  }

  const waiting = pulls.filter((p) => !p.merged).length;

  return (
    <>
      <header className="hero">
        <div className="hero-inner">
          <div className="hero-top">
            <span className="wordmark">SBP Deployment Services</span>
            <span className="tag">Internal</span>
            <span className="spacer" />
            {banks.length > 1 ? (
              <label className="row tight">
                <span className="small muted">Bank</span>
                <select value={bank} onChange={(e) => setBank(e.target.value)} aria-label="Bank">
                  {banks.map((b) => <option key={b.id} value={b.id}>{b.id}</option>)}
                </select>
              </label>
            ) : (
              <span className="hero-who">{bank}</span>
            )}
            <span className="hero-who" title={me.roles.join(', ')}>{me.name}</span>
            {onSignOut && <button className="hero-link" onClick={onSignOut}>Sign out</button>}
          </div>
          <nav className="tabs" aria-label="Sections">
            <button className={tab === 'environments' ? 'tab on' : 'tab'} onClick={() => setTab('environments')}>Environments</button>
            <button className={tab === 'releases' ? 'tab on' : 'tab'} onClick={() => setTab('releases')}>
              Approvals{waiting > 0 && <span className="count" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </button>
            <button className={tab === 'infrastructure' ? 'tab on' : 'tab'} onClick={() => setTab('infrastructure')}>Infrastructure</button>
            <button className={tab === 'audit' ? 'tab on' : 'tab'} onClick={() => setTab('audit')}>Audit trail</button>
          </nav>
        </div>
      </header>
      <main className="shell wide">
        {notice && (
          <div className={notice.kind === 'ok' ? 'notice ok' : 'notice bad'} role="status">
            <span>{notice.text}</span>
            <button className="link" onClick={() => setNotice(null)} aria-label="Dismiss">Dismiss</button>
          </div>
        )}
        {!bank ? (
          <div className="panel"><p className="muted">No bank is configured in this control plane.</p></div>
        ) : tab === 'environments' ? (
          <Environments api={api} bank={bank} tick={tick} canRelease={can('sbp-ds-releaser')} say={say} />
        ) : tab === 'releases' ? (
          <Releases api={api} bank={bank} pulls={pulls} canApprove={can('sbp-ds-approver')} me={me.name} say={say} refresh={refresh} />
        ) : tab === 'infrastructure' ? (
          <Infrastructure api={api} bank={bank} tick={tick} canPlan={can('sbp-ds-releaser')} say={say} />
        ) : (
          <Audit api={api} bank={bank} tick={tick} />
        )}
      </main>
    </>
  );
}
