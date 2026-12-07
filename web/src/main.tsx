import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';

document.title = 'Sloth Smart Talk · MCP Agent 工作台';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
