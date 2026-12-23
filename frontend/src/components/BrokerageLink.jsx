import { useState, useEffect, useCallback } from 'react'
import { usePlaidLink } from 'react-plaid-link'
import { fmtDollar } from '../utils/format'

const BROKERS = { ira: 'Fidelity', brokerage: 'E*TRADE' }

// Opens Plaid's sign-in window as soon as it is mounted with a token. Mounted per
// attempt, so a cancelled sign-in can be started again.
function PlaidWindow({ token, onSuccess, onExit }) {
  const { open, ready } = usePlaidLink({ token, onSuccess, onExit })
  useEffect(() => { if (ready) open() }, [ready, open])
  return null
}

const KIND_LABEL = { buy: 'Buy', sell: 'Sell', deposit: 'Deposit', income: 'Income' }

// Connects one Cirrus account to its brokerage and lists what the brokerage has
// that Cirrus doesn't. Nothing is saved until the ticked rows are imported.
export default function BrokerageLink({ account, onImported }) {
  const broker = BROKERS[account]
  const [connected, setConnected] = useState(null)   // null until status is known
  const [link,      setLink]      = useState(null)   // { link_token, update }
  const [data,      setData]      = useState(null)   // { items, holdings, recorded, lots }
  const [ticked,    setTicked]    = useState(new Set())
  const [orders,    setOrders]    = useState({})     // sale key -> 'fifo' | 'lifo' | lot id
  const [showIgnored, setShowIgnored] = useState(false)
  const [saving,    setSaving]    = useState(false)
  const [notice,    setNotice]    = useState('')
  const [loading,   setLoading]   = useState(false)
  const [error,     setError]     = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const d = await (await fetch(`/plaid/sync?account=${account}`)).json()
      if (d.error) setError(d.error)
      else {
        setData(d)
        setTicked(new Set(d.items.filter(g => g.selected).map(g => g.key)))
        setOrders({})
      }
    } catch {
      setError('Could not reach Cirrus.')
    }
    setLoading(false)
  }, [account])

  useEffect(() => {
    fetch('/plaid/status')
      .then(r => r.json())
      .then(d => {
        const on = !!d.accounts?.[account]
        setConnected(on)
        if (on) load()
      })
      .catch(() => setError('Could not reach Cirrus.'))
  }, [account, load])

  const startLink = async () => {
    setError('')
    try {
      const d = await (await fetch('/plaid/link-token', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ account }),
      })).json()
      if (d.error) setError(d.error)
      else setLink(d)
    } catch {
      setError('Could not reach Cirrus.')
    }
  }

  const handleSuccess = async public_token => {
    const { update } = link
    setLink(null)
    if (!update) {
      const d = await (await fetch('/plaid/exchange', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ public_token, account }),
      })).json()
      if (d.error) { setError(d.error); return }
      setConnected(true)
    }
    load()
  }

  const handleExit = err => {
    setLink(null)
    if (err) setError(err.display_message || err.error_message || 'Sign-in did not finish.')
  }

  const post = async (url, body) => {
    const res = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ account, ...body }),
    })
    return res.json()
  }

  const toggle = key => setTicked(prev => {
    const next = new Set(prev)
    next.has(key) ? next.delete(key) : next.add(key)
    return next
  })

  const handleIgnore = async g => {
    setNotice('')
    try {
      const d = await post('/plaid/sync/ignore', { key: g.key, ignored: !g.ignored })
      if (d.error) { setError(d.error); return }
      await load()
    } catch {
      setError('Could not reach Cirrus.')
    }
  }

  const handleImport = async () => {
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const d = await post('/plaid/sync', { items: [...ticked].map(key => ({ key, order: orders[key] ?? 'fifo' })) })
      if (d.error) setError(d.error)
      else {
        await Promise.all([load(), onImported?.()])
        setNotice(`✓ Imported ${d.imported}`)
      }
    } catch {
      setError('Could not reach Cirrus.')
    }
    setSaving(false)
  }

  const items   = data?.items.filter(g => showIgnored || !g.ignored) ?? []
  const ignored = data?.items.filter(g => g.ignored).length ?? 0
  const busy    = loading || saving

  return (
    <div style={{ padding: '14px 0 20px' }}>
      {link && <PlaidWindow token={link.link_token} onSuccess={handleSuccess} onExit={handleExit} />}

      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, color: 'var(--t2)' }}>
        {connected === false && (
          <button className="btn btn-primary" onClick={startLink} disabled={!!link}>Connect {broker}</button>
        )}
        {connected && (
          <>
            <span style={{ color: 'var(--green)' }}>● {broker} connected</span>
            <button className="btn btn-ghost" onClick={load} disabled={busy}>{loading ? 'Loading…' : '↻ Refresh'}</button>
            <button className="btn btn-ghost" onClick={startLink} disabled={!!link}>Reconnect</button>
          </>
        )}
        {data && <span>{data.recorded} already in Cirrus · {data.items.length - ignored} to review</span>}
        {ignored > 0 && (
          <button className="btn btn-ghost" onClick={() => setShowIgnored(v => !v)}>
            {showIgnored ? 'Hide' : 'Show'} {ignored} ignored
          </button>
        )}
        {notice && <span style={{ color: 'var(--green)' }}>{notice}</span>}
        {error && <span className="form-error">{error}</span>}
      </div>

      {data?.holdings.length > 0 && (
        <div style={{ marginTop: 12, fontSize: 12, color: 'var(--amber, #e0a030)', lineHeight: 1.6 }}>
          These share counts won't match {broker} after importing, so a transaction is missing or wrong.
          Their trades start unticked.
          {data.holdings.map(h => (
            <div key={h.symbol}>
              <strong>{h.symbol}</strong>: Cirrus would have {h.cirrus}, {broker} reports {h.broker}
            </div>
          ))}
        </div>
      )}

      {items.length > 0 && (
        <>
          <div className="table-wrap" style={{ margin: '12px 0', maxHeight: 420, overflowY: 'auto' }}>
            <table>
              <thead>
                <tr>
                  <th style={{ width: 32 }} /><th>Date</th><th>Type</th><th>Symbol</th>
                  <th className="r">Shares</th><th className="r">Amount</th><th>Details</th><th />
                </tr>
              </thead>
              <tbody>
                {items.map(g => {
                  const off  = !!g.blocked || g.ignored
                  const lots = g.kind === 'sell' && !off
                    ? data.lots.filter(l => l.symbol === g.symbol && l.open_date <= g.date) : []
                  return (
                    <tr key={g.key} style={{ opacity: ticked.has(g.key) ? 1 : 0.6 }}>
                      <td>
                        <input type="checkbox" aria-label={`Import ${KIND_LABEL[g.kind]} ${g.symbol} ${g.date}`}
                          checked={ticked.has(g.key)} disabled={off || busy} onChange={() => toggle(g.key)} />
                      </td>
                      <td className="cell-date">{g.date}</td>
                      <td>{KIND_LABEL[g.kind]}</td>
                      <td className="cell-sym">{g.symbol || '—'}</td>
                      <td className="cell-r">{g.shares || '—'}</td>
                      <td className="cell-r">{fmtDollar(g.amount)}</td>
                      <td style={{ fontSize: 11, color: 'var(--t2)' }}>
                        {g.blocked || (g.kind === 'sell' ? (
                          <select className="form-input" style={{ fontSize: 11 }} disabled={off || busy}
                            aria-label={`Lots to sell for ${g.symbol} ${g.date}`}
                            value={orders[g.key] ?? 'fifo'}
                            onChange={e => setOrders(o => ({ ...o, [g.key]: e.target.value }))}>
                            <option value="fifo">Oldest lots first</option>
                            <option value="lifo">Newest lots first</option>
                            {lots.map(l => (
                              <option key={l.id} value={l.id}>Start with #{l.id} · {l.open_date} · {l.shares} sh</option>
                            ))}
                          </select>
                        ) : g.name)}
                      </td>
                      <td>
                        <button className="btn-del" disabled={busy} onClick={() => handleIgnore(g)}>
                          {g.ignored ? 'Restore' : 'Ignore'}
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <button className="btn btn-primary" disabled={!ticked.size || busy} onClick={handleImport}>
            {saving ? 'Importing…' : `Import ${ticked.size} selected`}
          </button>
        </>
      )}
    </div>
  )
}
