export default function Header({ online, running, onResetProfile }) {
  const label = online === null ? 'Checking…' : online ? 'Backend online' : 'Backend offline';
  const cls = online === null ? 'checking' : online ? 'on' : 'off';

  const handleReset = () => {
    if (
      window.confirm(
        'Reset NaviAgent’s isolated Chrome profile? This clears saved site cookies and sessions for NaviAgent only—your personal browser is never touched.'
      )
    ) {
      onResetProfile();
    }
  };

  return (
    <header className="header">
      <div className="brand">
        <span className="logo">◈</span> NaviAgent
      </div>
      <div className="header-right">
        <button
          type="button"
          className="btn small"
          disabled={!online || running}
          onClick={handleReset}
          title="Clear NaviAgent's isolated Chrome profile cookies/storage"
        >
          ↺ Reset Profile
        </button>
        <div className="status" title={label}>
          <span className={`dot ${cls}`} /> {label}
        </div>
      </div>
    </header>
  );
}