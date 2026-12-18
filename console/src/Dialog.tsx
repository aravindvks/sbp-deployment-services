import { useEffect, useRef, type ReactNode } from 'react';

/** A modal form: Escape or Cancel closes it; the first field takes focus. */
export function Dialog({ title, children, onClose, onSubmit, submit, busy, error }: {
  title: string; children: ReactNode; onClose: () => void; onSubmit: () => void; submit: string; busy: boolean;
  error: string | null;
}) {
  const ref = useRef<HTMLFormElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('input, select, textarea')?.focus();
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [onClose]);
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form ref={ref} className="dialog panel stack" role="dialog" aria-modal="true" aria-label={title}
        onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
        <h2>{title}</h2>
        {children}
        {error && <p className="bad-text" role="alert">{error}</p>}
        <div className="row end">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? 'Working…' : submit}</button>
        </div>
      </form>
    </div>
  );
}
