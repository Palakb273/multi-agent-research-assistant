import { useState, useEffect, useCallback, useRef } from 'react'
import HeroSection from './components/HeroSection'
import ResearchInput from './components/ResearchInput'
import AgentProgress from './components/AgentProgress'
import ReportViewer from './components/ReportViewer'
import HistorySidebar from './components/HistorySidebar'
import AuthModal from './components/AuthModal'
import { supabase } from './lib/supabase'


const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000'

const freshAgentStates = () => ({
    planner: { status: 'waiting', message: '' },
    search: { status: 'waiting', message: '' },
    analyzer: { status: 'waiting', message: '' },
    writer: { status: 'waiting', message: '' },
    critic: { status: 'waiting', message: '' },
})

function App() {
    // ─── Auth State ───────────────────────────────────────
    const [session, setSession] = useState(null)
    const [authLoading, setAuthLoading] = useState(true)

    // ─── Application State ────────────────────────────────
    const [screen, setScreen] = useState('input')
    const [query, setQuery] = useState('')
    const [report, setReport] = useState('')
    const [chartData, setChartData] = useState(null)
    const [history, setHistory] = useState([])
    const [selectedTaskId, setSelectedTaskId] = useState(null)
    const [error, setError] = useState(null)
    const [copyToast, setCopyToast] = useState(false)

    const [runs, setRuns] = useState({})
    const [viewRunKey, setViewRunKey] = useState(null)
    const socketsRef = useRef({})
    // Socket callbacks outlive renders, so they read the viewed run through a ref.
    const viewRunKeyRef = useRef(null)
    viewRunKeyRef.current = screen === 'run' ? viewRunKey : null

    const activeRunCount = Object.values(runs).filter(r => r.status === 'running').length

    const AGENT_LABELS = { planner: 'Planner', search: 'Search', analyzer: 'Analyzer', writer: 'Writer', critic: 'Critic' }
    const liveRuns = Object.entries(runs)
        .filter(([, r]) => r.status === 'running')
        .map(([key, r]) => {
            const active = Object.entries(r.agentStates).find(([, a]) => a.status === 'active')
            return { key, query: r.query, stage: active ? `${AGENT_LABELS[active[0]]} working…` : 'Starting…' }
        })

    // Leaving the page closes the sockets, which cancels the runs on the server.
    useEffect(() => {
        if (activeRunCount === 0) return
        const warn = (e) => { e.preventDefault(); e.returnValue = '' }
        window.addEventListener('beforeunload', warn)
        return () => window.removeEventListener('beforeunload', warn)
    }, [activeRunCount])

    useEffect(() => () => Object.values(socketsRef.current).forEach(ws => ws.close()), [])

    // ─── Auth Initialization ──────────────────────────────
    useEffect(() => {
        // Get initial session
        supabase.auth.getSession().then(({ data: { session } }) => {
            setSession(session)
            setAuthLoading(false)
        })

        // Listen for auth changes (login, logout)
        const {
            data: { subscription },
        } = supabase.auth.onAuthStateChange((_event, session) => {
            setSession(session)
            // If user logs out, clear their data from screen
            if (!session) {
                Object.values(socketsRef.current).forEach(ws => ws.close())
                socketsRef.current = {}
                setRuns({})
                setHistory([])
                setScreen('input')
                setReport('')
                setSelectedTaskId(null)
            }
        })

        return () => subscription.unsubscribe()
    }, [])

    // ─── Fetch History ────────────────────────────────────
    const fetchHistory = useCallback(async () => {
        // Don't fetch if not logged in
        if (!session) return;

        try {
            const res = await fetch(`${API_BASE}/api/history`, {
                headers: {
                    'Authorization': `Bearer ${session.access_token}`
                }
            })
            if (res.ok) {
                const data = await res.json()
                setHistory(data.history || [])
            }
        } catch (e) {
            console.log('History fetch failed:', e)
        }
    }, [session])

    // Fetch history whenever the session changes (e.g. user logs in)
    useEffect(() => {
        if (session) {
            fetchHistory()
        }
    }, [session, fetchHistory])

    // ─── Live Runs ────────────────────────────────────────
    // Several research runs can be active at once. Each has its own WebSocket
    // and state, keyed by a client-side id; `viewRunKey` is the one on screen.
    const updateRun = (key, changes) =>
        setRuns(prev => (prev[key] ? { ...prev, [key]: { ...prev[key], ...changes } } : prev))

    const removeRun = (key) => {
        delete socketsRef.current[key]
        setRuns(prev => {
            const next = { ...prev }
            delete next[key]
            return next
        })
    }

    const startResearch = async (researchQuery, { reviewPlan = false, documentIds = [], template = 'general' } = {}) => {
        if (!session) return;

        const key = crypto.randomUUID()
        setRuns(prev => ({
            ...prev,
            [key]: {
                query: researchQuery,
                status: 'running',
                taskId: null,
                agentStates: freshAgentStates(),
                report: '',
                chartData: null,
                planReview: null,
            },
        }))
        setError(null)
        setViewRunKey(key)
        setSelectedTaskId(null)
        setScreen('run')

        // http://host -> ws://host, https://host -> wss://host
        const ws = new WebSocket(`${API_BASE.replace(/^http/, 'ws')}/ws/research`)
        socketsRef.current[key] = ws
        let finished = false

        ws.onopen = () => {
            // Browsers can't send headers on a WebSocket, so the token goes in the first message.
            ws.send(JSON.stringify({
                type: 'start', token: session.access_token, query: researchQuery, review_plan: reviewPlan,
                document_ids: documentIds, template,
            }))
        }

        ws.onmessage = (msg) => {
            let event
            try { event = JSON.parse(msg.data) } catch { return }
            if (event.agent === 'complete' || event.agent === 'error' || event.status === 'cancelled') {
                finished = true
            }
            handleEvent(key, event)
        }

        ws.onclose = (e) => {
            delete socketsRef.current[key]
            if (!finished) failRun(key, e.reason || 'Connection to the server was lost')
        }
    }

    // Send the (possibly edited) plan back so the paused run continues.
    const approvePlan = (key, plan) => {
        const ws = socketsRef.current[key]
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'plan', plan }))
        }
        updateRun(key, { planReview: null })
    }

    const cancelResearch = (key) => {
        const ws = socketsRef.current[key]
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'cancel' }))
        }
    }

    // A failed or cancelled run leaves the live list; if it was on screen,
    // go back to the input with the message.
    const failRun = (key, message) => {
        removeRun(key)
        fetchHistory()
        if (viewRunKeyRef.current === key) {
            setError(message)
            setScreen('input')
        }
    }

    const handleEvent = (key, event) => {
        const { agent, status, data, report: eventReport, chart_data: eventChartData, task_id } = event

        if (agent === 'run' && status === 'started') {
            updateRun(key, { taskId: task_id })
            fetchHistory() // show the in-progress row in the sidebar
            return
        }

        if (agent === 'planner' && status === 'review') {
            setRuns(prev => prev[key] ? {
                ...prev,
                [key]: {
                    ...prev[key],
                    planReview: event.plan,
                    agentStates: { ...prev[key].agentStates, planner: { status: 'review', message: 'Waiting for you to review the plan' } },
                },
            } : prev)
            return
        }

        if (status === 'cancelled') {
            failRun(key, 'Research cancelled')
            return
        }

        if (agent === 'error') {
            failRun(key, data || 'An unknown error occurred')
            return
        }

        if (agent === 'complete' && status === 'done') {
            updateRun(key, {
                status: 'done',
                report: eventReport || '',
                chartData: eventChartData || null,
                taskId: task_id,
                cached: Boolean(event.cached),
                safety: event.safety || null,
                trace: event.trace || null,
                tokenUsage: event.token_usage || null,
            })
            fetchHistory()
            return
        }

        setRuns(prev => {
            const run = prev[key]
            if (!run) return prev
            return {
                ...prev,
                [key]: { ...run, agentStates: { ...run.agentStates, [agent]: { status, message: data || '' } } },
            }
        })
    }

    const loadHistoryItem = async (taskId) => {
        if (!session) return;

        // A run started in this tab: show its live view instead of the saved row.
        const liveKey = Object.keys(runs).find(k => runs[k].taskId === taskId)
        if (liveKey) {
            setViewRunKey(liveKey)
            setSelectedTaskId(taskId)
            setScreen('run')
            return
        }

        try {
            const res = await fetch(`${API_BASE}/api/research/${taskId}`, {
                headers: {
                    'Authorization': `Bearer ${session.access_token}`
                }
            })
            if (res.ok) {
                const data = await res.json()
                setQuery(data.query || '')
                const stillRunning = !data.report && ['pending', 'in_progress'].includes(data.status)
                setReport(data.report || (stillRunning
                    ? '_This research is still running in the background. Open it again in a minute to see the report._'
                    : ''))

                // Extract chartData from analysis text if it exists
                let extractedChartData = null;
                if (data.analysis) {
                    const match = data.analysis.match(/```json\s+([\s\S]*?)\s+```/);
                    if (match) {
                        try {
                            const parsed = JSON.parse(match[1]);
                            if (Array.isArray(parsed) && parsed.length > 0) {
                                extractedChartData = parsed;
                            }
                        } catch (err) {
                            console.log("Failed to parse chart data from history", err);
                        }
                    }
                }
                setChartData(extractedChartData);

                setSelectedTaskId(taskId)
                setScreen('report')
            }
        } catch (e) {
            console.error('Failed to load history item:', e)
        }
    }

    const startNew = () => {
        setScreen('input')
        setQuery('')
        setReport('')
        setChartData(null)
        setError(null)
        setSelectedTaskId(null)
    }

    const viewedRun = screen === 'run' ? runs[viewRunKey] : null

    const copyReport = () => copyText(report)

    const copyText = (text) => {
        navigator.clipboard.writeText(text)
        setCopyToast(true)
        setTimeout(() => setCopyToast(false), 2000)
    }

    // Create a public link for a saved report and copy it.
    const shareReport = async (taskId) => {
        const res = await fetch(`${API_BASE}/api/research/${taskId}/share`, {
            method: 'POST',
            headers: { Authorization: `Bearer ${session?.access_token}` },
        })
        if (!res.ok) throw new Error('Could not create a share link')
        const { share_id } = await res.json()
        const link = `${window.location.origin}/share/${share_id}`
        navigator.clipboard.writeText(link)
        return link
    }

    const archiveReport = async (taskId, archived) => {
        const res = await fetch(`${API_BASE}/api/research/${taskId}/archive`, {
            method: 'POST',
            headers: { Authorization: `Bearer ${session?.access_token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ archived }),
        })
        if (!res.ok) {
            const body = await res.json().catch(() => ({}))
            alert(body.detail || 'Could not archive the report')
            return
        }
        setHistory((h) => h.map((item) => item.id === taskId ? { ...item, archived } : item))
    }

    const deleteReport = async (taskId) => {
        if (!window.confirm('Delete this report? This cannot be undone.')) return
        const res = await fetch(`${API_BASE}/api/research/${taskId}`, {
            method: 'DELETE',
            headers: { Authorization: `Bearer ${session?.access_token}` },
        })
        if (!res.ok) {
            const body = await res.json().catch(() => ({}))
            alert(body.detail || 'Could not delete the report')
            return
        }
        setHistory((h) => h.filter((item) => item.id !== taskId))
        if (selectedTaskId === taskId) startNew()
    }

    const handleLogout = async () => {
        await supabase.auth.signOut()
    }

    // ─── Render ───────────────────────────────────────────
    if (authLoading) {
        return <div className="app-container"><div className="spinner" style={{ margin: 'auto', width: '40px', height: '40px' }}></div></div>
    }

    // If not logged in, show Auth modal over a minimal background
    if (!session) {
        return (
            <div className="app-container">
                <div className="app-bg">
                    <div className="orb orb-1" />
                    <div className="orb orb-2" />
                    <div className="orb orb-3" />
                </div>
                <AuthModal />
            </div>
        )
    }

    return (
        <div className="app-container">
            <div className="app-bg">
                <div className="orb orb-1" />
                <div className="orb orb-2" />
                <div className="orb orb-3" />
            </div>

            <HistorySidebar
                liveRuns={liveRuns}
                activeLiveKey={screen === 'run' ? viewRunKey : null}
                onSelectLive={(key) => { setViewRunKey(key); setSelectedTaskId(runs[key]?.taskId || null); setScreen('run') }}
                history={history}
                activeId={selectedTaskId}
                onSelect={loadHistoryItem}
                onNewResearch={startNew}
                userEmail={session.user?.email}
                onLogout={handleLogout}
                onArchive={archiveReport}
                onDelete={deleteReport}
            />

            <main className="main-content">
                {screen === 'input' && (
                    <>
                        <HeroSection />
                        <ResearchInput
                            onSubmit={startResearch}
                            error={error}
                            apiBase={API_BASE}
                            token={session?.access_token}
                        />
                    </>
                )}

                {screen === 'run' && viewedRun && viewedRun.status === 'running' && (
                    <AgentProgress
                        query={viewedRun.query}
                        agentStates={viewedRun.agentStates}
                        onCancel={() => cancelResearch(viewRunKey)}
                        planReview={viewedRun.planReview}
                        onApprovePlan={(plan) => approvePlan(viewRunKey, plan)}
                    />
                )}

                {screen === 'run' && viewedRun && viewedRun.status === 'done' && (
                    <ReportViewer
                        report={viewedRun.report}
                        query={viewedRun.query}
                        chartData={viewedRun.chartData}
                        cached={viewedRun.cached}
                        safety={viewedRun.safety}
                        trace={viewedRun.trace}
                        tokenUsage={viewedRun.tokenUsage}
                        onNewResearch={startNew}
                        onCopy={() => copyText(viewedRun.report)}
                        onShare={viewedRun.taskId ? () => shareReport(viewedRun.taskId) : null}
                    />
                )}

                {screen === 'report' && (
                    <ReportViewer
                        report={report}
                        query={query}
                        chartData={chartData}
                        onNewResearch={startNew}
                        onCopy={copyReport}
                        onShare={selectedTaskId && report && !report.startsWith('_This research is still running')
                            ? () => shareReport(selectedTaskId) : null}
                    />
                )}
            </main>

            {copyToast && (
                <div className="copy-toast">✓ Report copied to clipboard!</div>
            )}
        </div>
    )
}

export default App

