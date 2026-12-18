import { useEffect, useState } from 'react'
import ReportViewer from './ReportViewer'

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000'

/** Public, read-only view of a shared report: /share/<id>. No login needed. */
function SharedReport({ shareId }) {
    const [data, setData] = useState(null)
    const [error, setError] = useState('')

    useEffect(() => {
        fetch(`${API_BASE}/api/shared/${encodeURIComponent(shareId)}`)
            .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
            .then(setData)
            .catch(status => setError(status === 404
                ? 'This shared report does not exist, or its owner turned the link off.'
                : 'Could not load the report. Please try again later.'))
    }, [shareId])

    if (error) return <div className="shared-message">{error} <a href="/">Go to the app</a></div>
    if (!data) return <div className="shared-message">Loading report…</div>

    return (
        <div className="shared-page">
            <p className="shared-banner">
                A shared research report · <a href="/">Make your own</a>
            </p>
            <ReportViewer
                report={data.report}
                query={data.query}
                chartData={data.chart_data}
                onCopy={() => navigator.clipboard.writeText(data.report)}
                onNewResearch={() => { window.location.href = '/' }}
            />
        </div>
    )
}

export default SharedReport
