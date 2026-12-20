/**
 * HistorySidebar.jsx — Research History Sidebar
 * ===============================================
 * WHY THIS COMPONENT:
 * Users want to revisit past research. The sidebar shows a chronological
 * list of all research sessions stored in Supabase.
 */

import { useEffect, useState } from 'react'

function HistorySidebar({ liveRuns = [], activeLiveKey, onSelectLive, history, activeId, onSelect, onNewResearch, userEmail, onLogout, onArchive, onDelete }) {
    const [menuFor, setMenuFor] = useState(null)       // id of the item whose menu is open
    const [showArchived, setShowArchived] = useState(false)

    // Close the menu on any click outside it.
    useEffect(() => {
        if (!menuFor) return
        const close = () => setMenuFor(null)
        document.addEventListener('click', close)
        return () => document.removeEventListener('click', close)
    }, [menuFor])

    const active = history.filter((h) => !h.archived)
    const archived = history.filter((h) => h.archived)

    const formatDate = (dateStr) => {
        try {
            const date = new Date(dateStr)
            const now = new Date()
            const diffMs = now - date
            const diffMins = Math.floor(diffMs / 60000)
            const diffHours = Math.floor(diffMs / 3600000)
            const diffDays = Math.floor(diffMs / 86400000)

            if (diffMins < 1) return 'Just now'
            if (diffMins < 60) return `${diffMins}m ago`
            if (diffHours < 24) return `${diffHours}h ago`
            if (diffDays < 7) return `${diffDays}d ago`
            return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
        } catch {
            return ''
        }
    }

    function renderItem(item) {
        return (
            <div
                key={item.id}
                className={`history-item ${item.id === activeId ? 'active' : ''} ${menuFor === item.id ? 'menu-open' : ''}`}
                onClick={() => onSelect(item.id)}
            >
                <span className="history-icon">📄</span>
                <div className="history-text">
                    <div className="history-query">{item.query}</div>
                    <div className="history-date">{formatDate(item.created_at)}</div>
                </div>
                <span className={`history-status ${item.status || 'completed'}`} />
                <button
                    className="history-menu-btn"
                    title="More options"
                    aria-label="More options"
                    onClick={(e) => { e.stopPropagation(); setMenuFor(menuFor === item.id ? null : item.id) }}
                >
                    ⋯
                </button>
                {menuFor === item.id && (
                    <div className="history-menu" onClick={(e) => e.stopPropagation()}>
                        <button onClick={() => { setMenuFor(null); onArchive(item.id, !item.archived) }}>
                            {item.archived ? 'Unarchive' : 'Archive'}
                        </button>
                        <button className="danger" onClick={() => { setMenuFor(null); onDelete(item.id) }}>
                            Delete
                        </button>
                    </div>
                )}
            </div>
        )
    }

    return (
        <aside className="sidebar" id="history-sidebar">
            {/* Sidebar Header */}
            <div className="sidebar-header">
                <div className="sidebar-logo">
                    <span className="logo-icon">🔬</span>
                    <h2>ResearchAI</h2>
                </div>
            </div>

            {/* Sidebar Content */}
            <div className="sidebar-content">
                {/* New Research Button */}
                <button
                    className="new-research-btn"
                    onClick={onNewResearch}
                    id="sidebar-new-research"
                >
                    <span>+</span>
                    <span>New Research</span>
                </button>

                {/* History Section */}
                {liveRuns.length > 0 && (
                    <>
                        <div className="sidebar-section-title">Running now</div>
                        {liveRuns.map((run) => (
                            <div
                                key={run.key}
                                className={`history-item live-run ${run.key === activeLiveKey ? 'active' : ''}`}
                                onClick={() => onSelectLive(run.key)}
                            >
                                <span className="spinner live-spinner" />
                                <div className="history-text">
                                    <div className="history-query">{run.query}</div>
                                    <div className="history-date">{run.stage}</div>
                                </div>
                            </div>
                        ))}
                    </>
                )}

                <div className="sidebar-section-title">Recent Research</div>

                {active.length === 0 ? (
                    <div className="empty-history">
                        <div className="empty-icon">📚</div>
                        <p>No research history yet.<br />Start your first research!</p>
                    </div>
                ) : (
                    active.map(renderItem)
                )}

                {archived.length > 0 && (
                    <>
                        <button
                            className="sidebar-section-title archived-toggle"
                            onClick={() => setShowArchived((v) => !v)}
                        >
                            {showArchived ? '▾' : '▸'} Archived ({archived.length})
                        </button>
                        {showArchived && archived.map(renderItem)}
                    </>
                )}
            </div>

            {/* User Profile Section */}
            {userEmail && (
                <div className="sidebar-user">
                    <div className="user-email" title={userEmail}>
                        {userEmail}
                    </div>
                    <button className="logout-btn" onClick={onLogout} title="Log out">
                        Logout
                    </button>
                </div>
            )}
        </aside>
    )
}

export default HistorySidebar
