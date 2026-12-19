import { useState } from 'react';

export default function TaskForm({ running, paused, disabled, onRun, onPause, onResume, onStop }) {
  const [text, setText] = useState('');

  const submit = (e) => {
    e.preventDefault();
    if (text.trim() && !running) onRun(text.trim());
  };

  const isPaused = paused?.status === 'paused';
  const isPausePending = paused?.status === 'pending';

  return (
    <form className="card task-form" onSubmit={submit}>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="e.g. search flights from Hyderabad to Delhi tomorrow"
        disabled={running}
        aria-label="Task"
      />
      {running ? (
        <div className="form-actions">
          {isPaused ? (
            <button type="button" className="btn ok" onClick={() => onResume('resume')}>
              ▶ Resume
            </button>
          ) : (
            <button
              type="button"
              className="btn warn"
              disabled={isPausePending}
              onClick={onPause}
            >
              {isPausePending ? '⏳ Pausing…' : '⏸ Pause / Take Over'}
            </button>
          )}
          <button type="button" className="btn danger" onClick={onStop}>
            ■ Stop
          </button>
        </div>
      ) : (
        <button className="btn primary" disabled={disabled || !text.trim()}>
          ▶ Run
        </button>
      )}
    </form>
  );
}