import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import SharedReport from './components/SharedReport.jsx'
import './index.css'

// Public share links (/share/<id>) render without the app or a login.
const shared = window.location.pathname.match(/^\/share\/([0-9a-fA-F-]{36})\/?$/)

ReactDOM.createRoot(document.getElementById('root')).render(
    shared ? <SharedReport shareId={shared[1]} /> : <App />
)
