export default function PauseBanner({ paused, onResume, onStop }) {
  if (!paused) return null;

  const isPending = paused.status === 'pending';
  const isBlocked = paused.autoBlocked;

  return (
    <section
      className={`banner pause-banner ${isBlocked ? 'shield' : 'takeover'}`}
      role="status"
      aria-live="polite"
    >
      <div className="pause-body">
        <h3>
          {isPending
            ? '⏳ Pausing Safely Before Next Action…'
            : isBlocked
              ? '🛡 Circuit Breaker Paused — Complete Verification in Chrome'
              : '⏸ Agent Paused — Manual Browser Takeover'}
        </h3>
        <p>{paused.reason}</p>
        {!isPending && (
          <p className="pause-hint">
            {isBlocked
              ? 'Zero retries were sent so your IP and normal browser stay safe. Solve the check in the open NaviAgent Chrome window, then click Resume Agent.'
              : 'You can scroll, log in, or navigate inside the open NaviAgent Chrome window. Click Resume Agent when ready—it will capture a fresh screenshot before acting.'}
          </p>
        )}
      </div>
      <div className="pause-actions">
        {paused.canSkip && !isPending && (
          <button type="button" className="btn" onClick={() => onResume('skip_site')}>
            ⏭ Skip Blocked Site
          </button>
        )}
        <button
          type="button"
          className="btn ok"
          disabled={isPending}
          onClick={() => onResume('resume')}
        >
          ▶ Resume Agent
        </button>
        <button type="button" className="btn danger" onClick={onStop}>
          ■ Stop
        </button>
      </div>
    </section>
  );
}