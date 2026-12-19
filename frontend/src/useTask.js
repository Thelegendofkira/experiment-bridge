import { useEffect, useReducer, useRef } from 'react';
import * as api from './api';

const initial = {
  taskId: null,
  running: false,
  stopped: false,
  paused: null,       // null | { status: 'pending' | 'paused', step, reason, autoBlocked, canSkip, url }
  steps: [],          // [{id, step, action, detail, status}]
  screenshots: {},    // { [step]: base64 }
  latestShot: null,   // step number of newest screenshot
  confirm: null,      // { id, message }
  results: [],
  summary: null,
  error: null,
  notice: null,
};

function reducer(state, a) {
  switch (a.type) {
    case 'reset':
      return { ...initial, running: true };
    case 'started':
      return { ...state, taskId: a.taskId };
    case 'fail':
      return { ...state, running: false, paused: null, confirm: null, error: a.message };
    case 'notice':
      return { ...state, notice: a.message, error: null };
    case 'connection_lost':
      if (!state.running) return state;
      return {
        ...state,
        running: false,
        paused: null,
        confirm: null,
        error: 'Lost connection to the backend while the task was running.',
      };
    case 'stopped':
      return { ...state, running: false, stopped: true, paused: null, confirm: null };
    case 'confirm_sent':
      return { ...state, confirm: null };
    case 'event': {
      const ev = a.ev;
      switch (ev.type) {
        case 'step': {
          const entry = { ...ev, id: `${ev.step}-${state.steps.length}` };
          return { ...state, steps: [...state.steps, entry] };
        }
        case 'screenshot':
          return {
            ...state,
            screenshots: { ...state.screenshots, [ev.step]: ev.image },
            latestShot: ev.step,
          };
        case 'pause_pending':
          return {
            ...state,
            paused: {
              status: 'pending',
              reason: ev.reason || 'Pausing safely before the next browser action…',
              autoBlocked: false,
              canSkip: false,
              url: '',
            },
          };
        case 'paused':
          return {
            ...state,
            paused: {
              status: 'paused',
              step: ev.step,
              reason: ev.reason || 'Paused for human takeover.',
              autoBlocked: Boolean(ev.auto_blocked),
              canSkip: Boolean(ev.can_skip),
              url: ev.url || '',
            },
          };
        case 'resumed':
          return { ...state, paused: null };
        case 'confirm_required':
          return { ...state, confirm: { id: ev.confirm_id, message: ev.message } };
        case 'result':
          return { ...state, results: [...state.results, ev.data] };
        case 'done':
          return { ...state, running: false, paused: null, confirm: null, summary: ev.summary ?? '' };
        case 'error':
          return {
            ...state,
            running: false,
            paused: null,
            confirm: null,
            error: ev.message || 'The task failed.',
          };
        default:
          return state;
      }
    }
    default:
      return state;
  }
}

export function useTask() {
  const [state, dispatch] = useReducer(reducer, initial);
  const esRef = useRef(null);

  const closeStream = () => {
    esRef.current?.close();
    esRef.current = null;
  };

  useEffect(() => closeStream, []);

  const start = async (task) => {
    closeStream();
    dispatch({ type: 'reset' });
    try {
      const { task_id } = await api.createTask(task);
      dispatch({ type: 'started', taskId: task_id });

      const es = new EventSource(api.eventsUrl(task_id));
      esRef.current = es;
      es.onmessage = (e) => {
        let ev;
        try { ev = JSON.parse(e.data); } catch { return; }
        dispatch({ type: 'event', ev });
        if (ev.type === 'done' || ev.type === 'error') closeStream();
      };
      es.onerror = () => {
        closeStream();
        dispatch({ type: 'connection_lost' });
      };
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  const pause = async () => {
    if (!state.taskId || !state.running) return;
    try {
      await api.pauseTask(state.taskId);
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  const resume = async (action = 'resume') => {
    if (!state.taskId || !state.running) return;
    try {
      await api.resumeTask(state.taskId, action);
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  const stop = async () => {
    if (!state.taskId) return;
    try {
      await api.stopTask(state.taskId);
      closeStream();
      dispatch({ type: 'stopped' });
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  const answer = async (approved) => {
    const c = state.confirm;
    if (!c) return;
    dispatch({ type: 'confirm_sent' });
    try {
      await api.confirmAction(state.taskId, c.id, approved);
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  const clearProfile = async () => {
    try {
      const res = await api.resetProfile();
      dispatch({
        type: 'notice',
        message: `Isolated browser profile reset cleanly (${res.profile_dir}). Your personal Chrome was not touched.`,
      });
    } catch (err) {
      dispatch({ type: 'fail', message: err.message });
    }
  };

  return { ...state, start, pause, resume, stop, answer, clearProfile };
}