import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import '@fontsource-variable/inter'
import './index.css'
import App from './App'
import { LiveProvider } from './live'
import { ThemeProvider } from './theme'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ThemeProvider><LiveProvider><BrowserRouter><App /></BrowserRouter></LiveProvider></ThemeProvider>
  </React.StrictMode>,
)
