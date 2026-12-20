/**
 * DocumentsPanel.jsx — the user's uploaded PDFs
 * ==============================================
 * Upload a PDF, tick the ones to include, delete ones you no longer need.
 * Ticked documents are searched alongside the web (hybrid retrieval on the
 * backend) and cited in the report like any other source.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

function DocumentsPanel({ apiBase, token, selected, onChange }) {
    const [documents, setDocuments] = useState([])
    const [uploading, setUploading] = useState(false)
    const [error, setError] = useState(null)
    const fileInput = useRef(null)

    const authHeaders = { Authorization: `Bearer ${token}` }

    const load = useCallback(async () => {
        try {
            const res = await fetch(`${apiBase}/api/documents`, { headers: { Authorization: `Bearer ${token}` } })
            if (res.ok) setDocuments(await res.json())
        } catch {
            /* the panel is optional; research works without it */
        }
    }, [apiBase, token])

    useEffect(() => { if (token) load() }, [token, load])

    const upload = async (file) => {
        if (!file) return
        setError(null)
        setUploading(true)
        try {
            const form = new FormData()
            form.append('file', file)
            const res = await fetch(`${apiBase}/api/documents`, { method: 'POST', headers: authHeaders, body: form })
            const body = await res.json().catch(() => ({}))
            if (!res.ok) throw new Error(body.detail || 'Upload failed')
            await load()
            onChange([...selected, body.id])        // newly uploaded = included
        } catch (e) {
            // fetch only throws when no response arrived: the server was asleep,
            // restarted or dropped the connection.
            setError(e instanceof TypeError
                ? 'Could not reach the server. It may be waking up; try again in a minute.'
                : e.message)
        } finally {
            setUploading(false)
            if (fileInput.current) fileInput.current.value = ''
        }
    }

    const remove = async (id) => {
        const res = await fetch(`${apiBase}/api/documents/${id}`, { method: 'DELETE', headers: authHeaders })
        if (res.ok) {
            onChange(selected.filter(x => x !== id))
            setDocuments(docs => docs.filter(d => d.id !== id))
        }
    }

    const toggle = (id) => onChange(selected.includes(id) ? selected.filter(x => x !== id) : [...selected, id])

    return (
        <div className="documents-panel">
            <div className="documents-head">
                <span>Your documents {documents.length > 0 && `(${selected.length} included)`}</span>
                <button type="button" className="documents-upload" disabled={uploading}
                    onClick={() => fileInput.current?.click()}>
                    {uploading ? 'Uploading…' : '+ Upload PDF'}
                </button>
                <input ref={fileInput} type="file" accept="application/pdf" hidden
                    onChange={(e) => upload(e.target.files?.[0])} />
            </div>
            {error && <p className="documents-error">{error}</p>}
            {documents.map(d => (
                <label key={d.id} className="documents-item">
                    <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />
                    <span className="documents-name">{d.name}</span>
                    <span className="documents-meta">{d.pages} pages</span>
                    <button type="button" aria-label={`Delete ${d.name}`}
                        onClick={(e) => { e.preventDefault(); remove(d.id) }}>✕</button>
                </label>
            ))}
        </div>
    )
}

export default DocumentsPanel
