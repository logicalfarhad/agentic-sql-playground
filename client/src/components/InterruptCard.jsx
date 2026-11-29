import React, { useState } from 'react';

// Human-in-the-loop: the agent paused (LangGraph interrupt()) and waits for the user.
// `interrupt` comes from the backend: { id, type, ... }. `onAnswer(value)` resumes the graph.
const InterruptCard = ({ interrupt, onAnswer, busy }) => {
  const [sql, setSql] = useState(interrupt.sql || '');
  const [text, setText] = useState('');

  if (interrupt.type === 'clarify') {
    return (
      <div className="hitl-card">
        <div className="hitl-title">The agent needs a clarification</div>
        <p>{interrupt.question}</p>
        <div className="hitl-actions">
          {(interrupt.options || []).map((option) => (
            <button key={option} type="button" disabled={busy} onClick={() => onAnswer(option)}>
              {option}
            </button>
          ))}
        </div>
        <form
          className="hitl-row"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) onAnswer(text.trim());
          }}
        >
          <input
            id={`hitl-text-${interrupt.id}`}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Or type your own answer"
            disabled={busy}
          />
          <button type="submit" disabled={busy || !text.trim()}>Send</button>
        </form>
      </div>
    );
  }

  if (interrupt.type === 'sql_approval') {
    const edited = sql.trim() !== (interrupt.sql || '').trim();
    return (
      <div className="hitl-card">
        <div className="hitl-title">Approve this query?</div>
        <p>{interrupt.reason}</p>
        <textarea
          id={`hitl-sql-${interrupt.id}`}
          className="agent-sql"
          rows={Math.min(10, sql.split('\n').length + 2)}
          value={sql}
          onChange={(e) => setSql(e.target.value)}
          disabled={busy}
        />
        <div className="hitl-actions">
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => onAnswer(edited ? { action: 'edit', sql } : { action: 'approve' })}
          >
            {edited ? 'Run my edited query' : 'Run query'}
          </button>
          <button type="button" disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>
            Don't run
          </button>
        </div>
      </div>
    );
  }

  if (interrupt.type === 'profile_approval') {
    return (
      <div className="hitl-card">
        <div className="hitl-title">Profile the whole table?</div>
        <p>{interrupt.reason}</p>
        <div className="hitl-actions">
          <button type="button" className="primary" disabled={busy} onClick={() => onAnswer({ action: 'approve' })}>
            Profile {interrupt.table}
          </button>
          <button type="button" disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>
            Cancel
          </button>
        </div>
      </div>
    );
  }

  return <pre>{JSON.stringify(interrupt, null, 2)}</pre>;
};

export default InterruptCard;
