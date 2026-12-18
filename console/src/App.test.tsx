import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from './App';
import { Refused, type Api, type EnvironmentState, type PullView } from './api';

const envs: EnvironmentState[] = [
  { name: 'demo', cloud: 'oci', planned: false, release: '2026.12.1', commit: '79c4b190843406c3', approvers: [], changeWindows: [], argocd: null },
  { name: 'dev', cloud: 'oci', planned: false, release: '2026.12.2', commit: 'abcdef1234567890', approvers: [], changeWindows: [],
    argocd: { sync: 'Synced', health: 'Healthy', revision: 'r1', error: null } },
  { name: 'prod', cloud: 'oci', planned: true, release: null, commit: null, approvers: ['a', 'b'], changeWindows: ['Tue 22:00-02:00'], argocd: null },
];

const pull = (over: Partial<PullView> = {}): PullView => ({
  number: 12, kind: 'release', title: 'Release 2026.12.3 to demo', url: 'https://github.com/o/r/pull/12', environment: 'demo',
  cluster: null, release: '2026.12.3', commit: 'abcdef123456', destroys: 0, protectedDestroys: 0, requester: 'asha', requestedThroughSbpDs: true, approvals: [], mergeable: false, waitingForWindow: false,
  windowOpens: null, reasons: ['needs an approval from someone other than the requester'], merged: false, ...over,
});

function fakeApi(roles: string[], pulls: PullView[] = []): Api {
  return {
    me: vi.fn().mockResolvedValue({ name: 'ravi', roles }),
    banks: vi.fn().mockResolvedValue([{ id: 'sample-bank-uk', repository: 'o/sbp-env-sample-bank-uk', branch: 'main', argocd: true }]),
    environments: vi.fn().mockResolvedValue(envs),
    history: vi.fn().mockResolvedValue([
      { release: '2026.12.2', commit: 'abcdef1234567890', gitCommit: 'g2', message: 'm', author: 'x', at: '2026-12-10T10:00:00Z' },
      { release: '2026.11.4', commit: '1111111aaaaa', gitCommit: 'g1', message: 'm', author: 'x', at: '2026-11-20T10:00:00Z' },
    ]),
    release: vi.fn().mockResolvedValue({ id: '0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a', kind: 'release', environment: 'dev', release: '2026.12.3', commit: 'abcdef1', fromEnvironment: null }),
    pulls: vi.fn().mockResolvedValue(pulls),
    clusters: vi.fn().mockResolvedValue([
      { name: 'nonprod', cloud: 'oci', environments: ['dev', 'demo'], infrastructure: true,
        approvedPlan: { counts: { add: 3, change: 1, destroy: 0, replace: 0 }, fingerprint: 'abc', protected: [] } },
      { name: 'prod', cloud: 'oci', environments: ['prod'], infrastructure: false, approvedPlan: null },
    ]),
    planInfra: vi.fn().mockResolvedValue({ id: '0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a', kind: 'infra-plan', environment: null,
      release: null, commit: null, fromEnvironment: null, cluster: 'nonprod' }),
    approve: vi.fn().mockResolvedValue(pull({ approvals: [{ approver: 'ravi', comment: null, at: '2026-12-15T23:00:00Z' }], merged: true, mergeable: true, reasons: [] })),
    reject: vi.fn().mockResolvedValue(pull()),
    merge: vi.fn().mockResolvedValue(pull({ merged: true })),
    audit: vi.fn().mockResolvedValue([
      { id: 2, at: '2026-12-15T23:01:00Z', actor: 'sbp-ds', action: 'MERGED', bank: 'sample-bank-uk', environment: 'demo', pull: 12, release: '2026.12.3', detail: 'approval by ravi' },
      { id: 1, at: '2026-12-15T23:00:00Z', actor: 'asha', action: 'REQUESTED', bank: 'sample-bank-uk', environment: 'demo', pull: null, release: '2026.12.3', detail: 'release' },
    ]),
  };
}

beforeEach(() => sessionStorage.clear());
afterEach(cleanup);

describe('console', () => {
  it('shows each environment, Argo CD status and planned production', async () => {
    render(<App api={fakeApi(['sbp-ds-viewer'])} />);
    const dev = await screen.findByRole('article', { name: 'dev' });
    expect(within(dev).getByText('2026.12.2')).toBeTruthy();
    expect(within(dev).getByText('abcdef123456')).toBeTruthy();
    expect(within(dev).getByText('Synced · Healthy')).toBeTruthy();
    expect(within(screen.getByRole('article', { name: 'prod' })).getByText(/Planned/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Release' }), 'a viewer cannot release').toBeNull();
  });

  it('a releaser requests a release, checked before it is sent', async () => {
    const api = fakeApi(['sbp-ds-releaser']);
    render(<App api={api} />);
    const dev = await screen.findByRole('article', { name: 'dev' });
    fireEvent.click(within(dev).getByRole('button', { name: 'Release' }));
    const dialog = screen.getByRole('dialog', { name: 'Release to dev' });
    fireEvent.change(within(dialog).getByLabelText(/Release \(hub chart version\)/), { target: { value: '2026.12.03' } });
    fireEvent.change(within(dialog).getByLabelText(/Hub commit/), { target: { value: 'abcdef1' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Request' }));
    expect(await within(dialog).findByRole('alert')).toBeTruthy();
    expect(api.release).not.toHaveBeenCalled();
    fireEvent.change(within(dialog).getByLabelText(/Release \(hub chart version\)/), { target: { value: '2026.12.3' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Request' }));
    await waitFor(() => expect(api.release).toHaveBeenCalledWith('sample-bank-uk', 'dev', { release: '2026.12.3', commit: 'abcdef1' }));
    expect(await screen.findByRole('status')).toHaveProperty('textContent', expect.stringContaining('Requested release to dev'));
  });

  it('rolls back to an earlier release from history', async () => {
    const api = fakeApi(['sbp-ds-releaser']);
    render(<App api={api} />);
    const dev = await screen.findByRole('article', { name: 'dev' });
    fireEvent.click(within(dev).getByRole('button', { name: 'Roll back' }));
    const dialog = screen.getByRole('dialog', { name: 'Roll back dev' });
    await within(dialog).findByLabelText(/Roll back to/);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Request' }));
    await waitFor(() => expect(api.release).toHaveBeenCalledWith('sample-bank-uk', 'dev', { rollbackTo: '2026.11.4' }));
  });

  it('an approver approves; approving merges when the gates allow', async () => {
    const api = fakeApi(['sbp-ds-approver'], [pull()]);
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approvals/ }));
    const card = await screen.findByRole('article', { name: 'Pull request 12' });
    expect(within(card).getByText(/needs an approval/)).toBeTruthy();
    fireEvent.click(within(card).getByRole('button', { name: 'Approve' }));
    const dialog = screen.getByRole('dialog', { name: 'Approve #12' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(api.approve).toHaveBeenCalledWith('sample-bank-uk', 12, ''));
    expect(await screen.findByRole('status')).toHaveProperty('textContent', expect.stringContaining('Approved and merged #12'));
  });

  it('shows the control plane refusal', async () => {
    const api = fakeApi(['sbp-ds-approver'], [pull()]);
    (api.approve as ReturnType<typeof vi.fn>).mockRejectedValue(new Refused(403, 'the requester cannot approve their own release to demo (four eyes)'));
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approvals/ }));
    fireEvent.click(within(await screen.findByRole('article', { name: 'Pull request 12' })).getByRole('button', { name: 'Approve' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve' }));
    expect((await within(screen.getByRole('dialog')).findByRole('alert')).textContent).toContain('four eyes');
  });

  it('a release not requested through SBP-DS cannot be approved here', async () => {
    render(<App api={fakeApi(['sbp-ds-approver'], [pull({ requestedThroughSbpDs: false, requester: 'someone' })])} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approvals/ }));
    const card = await screen.findByRole('article', { name: 'Pull request 12' });
    expect(within(card).getByText('not through SBP-DS')).toBeTruthy();
    expect((within(card).getByRole('button', { name: 'Approve' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('a reject needs a reason', async () => {
    const api = fakeApi(['sbp-ds-approver'], [pull()]);
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approvals/ }));
    fireEvent.click(within(await screen.findByRole('article', { name: 'Pull request 12' })).getByRole('button', { name: 'Reject' }));
    const dialog = screen.getByRole('dialog', { name: 'Reject #12' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reject' }));
    expect(await within(dialog).findByRole('alert')).toBeTruthy();
    expect(api.reject).not.toHaveBeenCalled();
  });

  it('a releaser plans a cluster with Terraform', async () => {
    const api = fakeApi(['sbp-ds-releaser']);
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Infrastructure' }));
    const nonprod = await screen.findByRole('article', { name: 'Cluster nonprod' });
    expect(within(nonprod).getByText('3 add, 1 change, 0 replace, 0 destroy')).toBeTruthy();
    expect(within(screen.getByRole('article', { name: 'Cluster prod' })).queryByRole('button', { name: 'Plan' }), 'no Terraform described').toBeNull();
    fireEvent.click(within(nonprod).getByRole('button', { name: 'Plan' }));
    await waitFor(() => expect(api.planInfra).toHaveBeenCalledWith('sample-bank-uk', 'nonprod'));
    expect(await screen.findByRole('status')).toHaveProperty('textContent', expect.stringContaining('Requested a plan for nonprod'));
  });

  it('warns when an infrastructure plan deletes or replaces data or platform resources', async () => {
    const infraPull = pull({ number: 13, kind: 'infra', title: 'Infrastructure plan for nonprod', environment: null, cluster: 'nonprod',
      release: null, commit: null, destroys: 2, protectedDestroys: 1, reasons: ['needs 2 more approvals other than the requester'] });
    render(<App api={fakeApi(['sbp-ds-approver'], [infraPull])} />);
    fireEvent.click(await screen.findByRole('button', { name: /Approvals/ }));
    const card = await screen.findByRole('article', { name: 'Pull request 13' });
    expect(within(card).getByRole('note').textContent).toContain('two approvers');
    expect(within(card).getByText('infrastructure')).toBeTruthy();
  });

  it('shows the audit trail', async () => {
    render(<App api={fakeApi(['sbp-ds-viewer'])} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Audit trail' }));
    expect(await screen.findByText('Merged')).toBeTruthy();
    expect(screen.getByText('Requested')).toBeTruthy();
  });
});
