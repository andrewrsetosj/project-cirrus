import { useState } from 'react'
import TradesTable from './TradesTable'
import AddTradeForm from './AddTradeForm'
import BrokerageLink from './BrokerageLink'

// ── Trades page ───────────────────────────────────────────────────────────────

export default function Trades({ account, trades, onAdd, onDelete, onUpdate, onImported }) {
  const [formOpen,  setFormOpen]  = useState(false)
  const [syncOpen,  setSyncOpen]  = useState(false)

  return (
    <div>
      <div className="trades-panel-header">
        <div className="trades-title">
          Trade Log
          <span className="trades-count">({trades.length})</span>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          {account !== 'all' && (
            <button
              className="btn btn-ghost"
              onClick={() => { setSyncOpen(o => !o); setFormOpen(false) }}
            >
              {syncOpen ? '✕  Close' : '↓ Sync Brokerage'}
            </button>
          )}
          {onAdd ? (
            <button
              className={`btn ${formOpen ? 'btn-ghost' : 'btn-primary'}`}
              onClick={() => { setFormOpen(o => !o); setSyncOpen(false) }}
            >
              {formOpen ? '✕  Cancel' : '+ Add Trade'}
            </button>
          ) : (
            <span className="acct-hint">switch to IRA or Brokerage to add</span>
          )}
        </div>
      </div>

      {syncOpen && account !== 'all' && <BrokerageLink key={account} account={account} onImported={onImported} />}

      <AddTradeForm
        open={formOpen}
        onAdd={onAdd}
        onClose={() => setFormOpen(false)}
      />

      <TradesTable trades={trades} onDelete={onDelete} onUpdate={onUpdate} />
    </div>
  )
}
