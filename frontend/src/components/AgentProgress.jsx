/**
 * AgentProgress.jsx — Agent Pipeline Visualization
 * ==================================================
 * WHY THIS COMPONENT:
 * This is the STAR of the UI. While agents work, users see a real-time
 * visualization of the pipeline:
 *
 *   🧠 Planner ──── ✅ Done
 *       │
 *   🔍 Search ──── ⏳ Active (pulsing glow)
 *       │
 *   📊 Analyzer ── ⏸ Waiting
 *       │
 *   ✍️  Writer ──── ⏸ Waiting
 *
 * WHY a pipeline (not a progress bar):
 * A progress bar shows "40% done" — meaningless. The pipeline shows:
 * - WHICH agent is working right now
 * - WHAT each agent does (via role descriptions)
 * - HOW MANY steps are left
 * This makes the wait educational and engaging rather than frustrating.
 *
 * States for each agent:
 * - 'waiting': greyed out, hasn't started yet
 * - 'active': purple glow, pulsing animation, showing status text
 * - 'done': green, checkmark, completed
 *
 * WHY real-time updates:
 * These come from SSE events. The parent App component updates the
 * agentStates object, and React re-renders only the changed agents.
 */

import { useEffect, useState } from 'react'

const AGENTS = [
    {
        key: 'planner',
        icon: '🧠',
        name: 'Planner Agent',
        role: 'Breaks down your question into focused research sub-tasks',
    },
    {
        key: 'search',
        icon: '🔍',
        name: 'Search Agent',
        role: 'Searches the web for relevant sources and articles',
    },
    {
        key: 'analyzer',
        icon: '📊',
        name: 'Analyzer Agent',
        role: 'Extracts insights and identifies patterns across sources',
    },
    {
        key: 'writer',
        icon: '✍️',
        name: 'Writer Agent',
        role: 'Compiles everything into a polished research report',
    },
    {
        key: 'critic',
        icon: '🧐',
        name: 'Critic Agent',
        role: 'Flags unsupported claims, re-researches them and revises the draft',
    },
]

/**
 * Editable copy of the planner's output. Titles and queries can be changed,
 * sub-tasks removed; Approve sends the result back and the paused run resumes.
 */
function PlanReview({ plan, onApprove }) {
    const [draft, setDraft] = useState(plan)
    useEffect(() => setDraft(plan), [plan])

    const update = (i, changes) => setDraft(d => ({
        ...d,
        sub_tasks: d.sub_tasks.map((t, j) => (j === i ? { ...t, ...changes } : t)),
    }))
    const remove = (i) => setDraft(d => ({ ...d, sub_tasks: d.sub_tasks.filter((_, j) => j !== i) }))
    const valid = draft.sub_tasks.length > 0 &&
        draft.sub_tasks.every(t => t.title.trim() && t.search_queries.some(q => q.trim()))

    return (
        <div className="plan-review">
            <h3>Review the research plan</h3>
            <p className="plan-review-hint">Edit titles or search queries (one per line), or remove a sub-task, then approve.</p>
            {draft.sub_tasks.map((t, i) => (
                <div className="plan-task" key={i}>
                    <div className="plan-task-head">
                        <input
                            value={t.title}
                            onChange={(e) => update(i, { title: e.target.value })}
                            aria-label={`Sub-task ${i + 1} title`}
                        />
                        {draft.sub_tasks.length > 1 && (
                            <button type="button" onClick={() => remove(i)} aria-label={`Remove sub-task ${i + 1}`}>✕</button>
                        )}
                    </div>
                    <textarea
                        rows={Math.max(2, t.search_queries.length)}
                        value={t.search_queries.join('\n')}
                        onChange={(e) => update(i, { search_queries: e.target.value.split('\n').slice(0, 3) })}
                        aria-label={`Sub-task ${i + 1} search queries`}
                    />
                </div>
            ))}
            <button
                type="button"
                className="new-research-btn"
                disabled={!valid}
                onClick={() => onApprove({
                    ...draft,
                    sub_tasks: draft.sub_tasks.map(t => ({
                        ...t, search_queries: t.search_queries.map(q => q.trim()).filter(Boolean),
                    })),
                })}
            >
                Approve plan and start searching
            </button>
        </div>
    )
}

function AgentProgress({ query, agentStates, onCancel, planReview = null, onApprovePlan }) {
    return (
        <div className="progress-container">
            <h2 className="progress-title">Agents at Work</h2>
            <p className="progress-subtitle">
                Researching: <strong>"{query}"</strong>
            </p>

            <div className="pipeline">
                {AGENTS.map((agent) => {
                    const state = agentStates[agent.key] || { status: 'waiting', message: '' }

                    return (
                        <div
                            key={agent.key}
                            className={`pipeline-agent ${state.status}`}
                            id={`agent-${agent.key}`}
                        >
                            {/* Agent Icon Node */}
                            <div className="agent-node">
                                {state.status === 'done' ? '✅' : agent.icon}
                            </div>

                            {/* Agent Info */}
                            <div className="agent-info">
                                <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '4px' }}>
                                    <div className="agent-name">{agent.name}</div>
                                    <span className="agent-status-badge">
                                        {state.status === 'active' && (
                                            <span className="spinner" />
                                        )}
                                        {state.status === 'waiting' && 'Waiting'}
                                        {state.status === 'active' && 'Running'}
                                        {state.status === 'done' && 'Complete'}
                                        {state.status === 'review' && 'Needs your review'}
                                    </span>
                                </div>

                                <div className="agent-role">{agent.role}</div>

                                {/* Status message — only shown for active and done agents */}
                                {['active', 'done', 'review'].includes(state.status) && state.message && (
                                    <div className="agent-status-text">
                                        {state.message.length > 200
                                            ? state.message.substring(0, 200) + '...'
                                            : state.message
                                        }
                                    </div>
                                )}
                            </div>
                        </div>
                    )
                })}
            </div>
            {planReview && onApprovePlan && <PlanReview plan={planReview} onApprove={onApprovePlan} />}
            {onCancel && (
                <button type="button" className="new-research-btn cancel-btn" onClick={onCancel}>
                    Cancel research
                </button>
            )}
        </div>
    )
}

export default AgentProgress
