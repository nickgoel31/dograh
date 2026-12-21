import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './index.css'
import { captureAttribution } from './lib/attribution'

captureAttribution() // remember the utm tags of the first page, before anything redirects

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>)
