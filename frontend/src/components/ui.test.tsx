import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import {
  EmptyState,
  ErrorState,
  OutcomeBadge,
  Pagination,
  PillTabs,
  StatusBadge,
  Toggle,
} from './ui'

describe('badges', () => {
  it('renders a status with its tone and a title-cased label', () => {
    render(<StatusBadge status="booked" />)
    const badge = screen.getByText('Booked')
    expect(badge).toHaveClass('badge', 'badge-green')
  })

  it('shows an explicit label and handles an empty outcome', () => {
    render(<StatusBadge status="held" label="Needs review" />)
    expect(screen.getByText('Needs review')).toBeInTheDocument()
    render(<OutcomeBadge outcome="" />)
    expect(screen.getByText('No outcome')).toBeInTheDocument()
  })
})

describe('Pagination', () => {
  it('renders nothing for an empty list', () => {
    const { container } = render(<Pagination total={0} limit={10} offset={0} onChange={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows a simple count when everything fits on one page', () => {
    render(<Pagination total={2} limit={10} offset={0} onChange={() => {}} />)
    expect(screen.getByText('Showing 2 items')).toBeInTheDocument()
  })

  it('pages through a larger result set', async () => {
    const onChange = vi.fn()
    render(<Pagination total={25} limit={10} offset={10} onChange={onChange} />)
    expect(screen.getByText('Showing 11–20 of 25')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(onChange).toHaveBeenCalledWith(20)
    await userEvent.click(screen.getByRole('button', { name: /previous/i }))
    expect(onChange).toHaveBeenCalledWith(0)
  })
})

describe('Toggle', () => {
  it('exposes switch semantics and reports changes', async () => {
    const onChange = vi.fn()
    render(<Toggle checked={false} onChange={onChange} label="Kill switch" />)
    const toggle = screen.getByRole('switch', { name: 'Kill switch' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    await userEvent.click(toggle)
    expect(onChange).toHaveBeenCalledWith(true)
  })

  it('is disabled when asked', () => {
    render(<Toggle checked onChange={() => {}} disabled />)
    expect(screen.getByRole('switch')).toBeDisabled()
  })
})

describe('PillTabs', () => {
  it('marks the active tab and reports selection', async () => {
    const onChange = vi.fn()
    render(
      <PillTabs
        value="pending"
        onChange={onChange}
        options={[
          { value: 'pending', label: 'Pending', count: 3 },
          { value: 'approved', label: 'Approved' },
        ]}
      />,
    )
    expect(screen.getByRole('tab', { name: /pending/i })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('3')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: /approved/i }))
    expect(onChange).toHaveBeenCalledWith('approved')
  })
})

describe('states', () => {
  it('renders an empty state with a description', () => {
    render(<EmptyState title="Nothing here" description="No runs yet." />)
    expect(screen.getByText('Nothing here')).toBeInTheDocument()
    expect(screen.getByText('No runs yet.')).toBeInTheDocument()
  })

  it('renders an error state and retries', async () => {
    const onRetry = vi.fn()
    render(<ErrorState message="Network down" onRetry={onRetry} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Network down')
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(onRetry).toHaveBeenCalled()
  })
})
