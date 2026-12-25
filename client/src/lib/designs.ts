import type { Mode } from './api';

// The agent designs of the backend, in the words of someone choosing between them.
export const DESIGNS: Record<Mode, { name: string; short: string; how: string; best: string }> = {
  supervisor: {
    name: 'Supervisor',
    short: 'A lead agent sends work to specialists',
    how: 'A lead agent passes your question to the SQL agent, then calls the analyst or the chart agent if the question needs them.',
    best: 'Most questions. This is the default.',
  },
  swarm: {
    name: 'Swarm',
    short: 'Specialists hand over to each other',
    how: 'There is no lead. Each specialist decides for itself when to hand the conversation to another one.',
    best: 'Comparing how agents behave without a central router.',
  },
  planner: {
    name: 'Plan and execute',
    short: 'Splits the question, runs the parts together',
    how: 'The question is split into independent parts first. All parts run at the same time, and one answer combines them.',
    best: 'Questions that ask for two or more separate facts.',
  },
  deep: {
    name: 'Deep agent',
    short: 'Keeps a to-do list, slowest and most thorough',
    how: 'The agent writes a to-do list, delegates single tasks, saves results to files and changes its plan as it learns.',
    best: 'Open questions that need several steps.',
  },
};
export const MODES = Object.keys(DESIGNS) as Mode[];
